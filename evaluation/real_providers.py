# ============================================================
# evaluation/real_providers.py — real upload and read on Filebase and Kubo
#
#   python -m evaluation.real_providers                 full run
#   python -m evaluation.real_providers --quick         one small and one 1 MB file
#   python -m evaluation.real_providers --cleanup       also delete this run's shards
#
# Parts A-H run on emulated endpoints only (evaluation/common.py
# switches real providers off). This runner does the opposite: it
# turns real providers ON and FORCES shards onto them, because LAJTS
# would normally prefer the faster local emulated endpoints and the
# real providers would rarely receive a shard.
#
# Real endpoints used: "filebase" (needs FILEBASE_* in .env), the local
# Kubo node "kubo-local" (needs ipfs / tools/kubo/ipfs.exe) and any
# Kubo nodes listed in KUBO_ENDPOINTS.
#
# Three measurements:
#
#   1 provider  direct put + get of one shard-sized object on each real
#               endpoint, per file size: what each provider costs alone
#   2 e2e       the full pipeline (encrypt, code, lock, upload, record,
#               read back, decrypt) with a forced placement:
#                 real   every shard on a real provider
#                 mixed  every real provider plus two emulated ones
#                 required  k = n on the real providers: no spare
#                        shard, so every read must wait for Filebase.
#                        No redundancy — a measurement setting only.
#               The read uses the normal pipeline (k+1 fastest, hedged).
#               In "real" and "mixed" the local Kubo node and em1
#               usually answer first, so Filebase's shard is cancelled;
#               "required" is the one where Filebase decides the read.
#   3 shards    every stored shard fetched directly from its endpoint
#               and checked against its CID, so each real provider is
#               read even when the pipeline would not have asked it
#
# Results go to evaluation/results/real_providers_*.csv/json. Report
# them separately from Parts A-H: they depend on your network, the
# time of day and the provider. The local Kubo node runs on this
# machine, so it is NOT an independent failure domain; only Filebase
# (and Kubo nodes on other machines) are off this machine.
#
# Stop any testbed you started with `python -m testbed.launch` first:
# this runner starts its own on the same ports.
# ============================================================

import os

RUN_DIR = os.environ.get("REAL_RUN_DIR", os.path.join("evaluation", "run_real"))
RESULTS_DIR = os.path.join("evaluation", "results")

# Isolated deployment, like evaluation/common.py, but with real providers ON.
os.environ["TESTBED_DIR"] = os.path.join(RUN_DIR, "testbed")
os.environ["NODE_DATA_DIR"] = os.path.join(RUN_DIR, "node")
os.environ["CLIENT_DATA_DIR"] = os.path.join(RUN_DIR, "clients")
os.environ["NODE_DB"] = os.path.join(RUN_DIR, "node.db")
os.environ["REAL_PROVIDERS"] = "auto"
os.environ["TELEMETRY_REFRESH_S"] = "0"
os.environ.setdefault("BATCH_MAX_WAIT_S", "2")
os.environ.setdefault("BATCH_MAX_RECORDS", "50")
os.environ.setdefault("FLASK_PORT", "5000")

import argparse  # noqa: E402
import csv  # noqa: E402
import json  # noqa: E402
import statistics  # noqa: E402
import time  # noqa: E402

import requests  # noqa: E402

from client.pipeline import Client, ClientError, PipelineOptions  # noqa: E402
from config import Config, filebase_configured, kubo_endpoints  # noqa: E402
from storage import reed_solomon as rs  # noqa: E402
from storage.cid import compute_cid  # noqa: E402
from testbed import setup as tb_setup  # noqa: E402
from testbed.launch import Testbed  # noqa: E402

POLICY_ATTRS = {"role": "member", "project": "real-providers"}
SIZES = [41_100, 1_000_000, 6_700_000]          # the three sizes of Chapter 4
QUICK_SIZES = [41_100, 1_000_000]


# ── helpers ─────────────────────────────────────────────────
def pct(values, q):
    if not values:
        return None
    s = sorted(values)
    return s[min(len(s) - 1, max(0, round(q * (len(s) - 1))))]


def med(values):
    return statistics.median(values) if values else None


def fmt(v):
    return "-" if v is None else f"{v:.1f}"


def write_csv(name, rows):
    path = os.path.join(RESULTS_DIR, name)
    if not rows:
        return path
    cols = []
    for r in rows:
        for c in r:
            if c not in cols:
                cols.append(c)
    with open(path, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=cols)
        w.writeheader()
        w.writerows(rows)
    return path


def make_parties():
    code = tb_setup.read_secret(Config.TESTBED_DIR, "enrol_code.txt")
    owner = Client(os.path.join(Config.CLIENT_DATA_DIR, "owner"), options=PipelineOptions())
    reader = Client(os.path.join(Config.CLIENT_DATA_DIR, "reader"), options=PipelineOptions())
    policy_id = owner.create_policy(POLICY_ATTRS, "real-provider test policy")
    for party, who in ((owner, "owner"), (reader, "reader")):
        if not party.find_credential(owner.policies()[policy_id]):
            party.request_credential({**POLICY_ATTRS, "name": who}, code)
    return owner, reader, policy_id


def real_endpoint_ids(client):
    return sorted(ep.id for ep in client.pool.all() if not ep.emulated)


def emulated_endpoint_ids(client):
    return sorted((ep.id for ep in client.pool.all() if ep.emulated),
                  key=lambda i: int(i[2:]) if i[2:].isdigit() else i)


def placements(real, emulated, wanted):
    """name -> (k, n, endpoint ids). Endpoint order: real providers first."""
    out = {}
    if "real" in wanted and len(real) >= 2:
        # Every shard on a real provider; any n-1 of them rebuild the file.
        out["real"] = (len(real) - 1, len(real), list(real))
    if "real" in wanted and len(real) == 1:
        print(f"[REAL] only one real endpoint ({real[0]}): skipping the all-real placement, "
              "which needs at least two")
    if "mixed" in wanted and real and len(emulated) >= 2:
        eps = list(real) + emulated[:2]
        out["mixed"] = (len(real), len(eps), eps)
    if "required" in wanted and real:
        # k = n: no spare shard, so every read must wait for EVERY real
        # provider, Filebase included. A measurement setting only: it
        # has no redundancy and would never be chosen by LAJTS.
        out["required"] = (len(real), len(real), list(real))
    return out


# ── 1 provider: direct put + get per real endpoint ──────────
def provider_bench(client, real, sizes, k_for_size, runs, stored):
    rows = []
    for size in sizes:
        shard_bytes = rs.shard_size(size, k_for_size)
        for ep_id in real:
            ep = client.pool[ep_id]
            for run in range(runs):
                blob = os.urandom(shard_bytes)
                cid = compute_cid(blob)
                row = {"endpoint": ep_id, "file_bytes": size, "shard_bytes": shard_bytes,
                       "run": run}
                try:
                    t = time.perf_counter()
                    ep.put(cid, blob)
                    row["put_ms"] = round((time.perf_counter() - t) * 1000, 2)
                    stored.append((ep_id, cid))
                    timing = {}
                    t = time.perf_counter()
                    data = ep.get(cid, timing=timing)
                    row["get_ms"] = round((time.perf_counter() - t) * 1000, 2)
                    row["ttfb_ms"] = round(timing.get("ttfb_s", 0) * 1000, 2) if timing else None
                    row["ok"] = data == blob
                except Exception as exc:   # one failed request must not stop the run
                    row["ok"] = False
                    row["error"] = str(exc)[:160]
                rows.append(row)
                print(f"  [provider] {ep_id:<11} {shard_bytes:>9} B  put {fmt(row.get('put_ms')):>8} ms"
                      f"  get {fmt(row.get('get_ms')):>8} ms  {'ok' if row['ok'] else 'FAILED'}")
    return rows


# ── 2 e2e and 3 shards ──────────────────────────────────────
def e2e(owner, reader, policy_id, plans, sizes, uploads, reads, profile, stored):
    e2e_rows, shard_rows = [], []
    for plan_name, (k, n, eps) in plans.items():
        for size in sizes:
            for u in range(uploads):
                data = os.urandom(size)
                predicted = owner.predict(k, n, profile, size, endpoints=eps)
                decision = {"k": k, "n": n, "profile": profile, "endpoints": eps,
                            "predicted_s": predicted, "strategy": f"forced_{plan_name}"}
                base = {"placement": plan_name, "k": k, "n": n, "profile": profile,
                        "file_bytes": size, "upload": u, "requested": "|".join(eps)}
                try:
                    res = owner.upload(data, f"real_{plan_name}_{size}_{u}.bin", policy_id,
                                       decision=decision)
                except ClientError as exc:
                    e2e_rows.append({**base, "op": "upload", "ok": False, "error": str(exc)[:160]})
                    print(f"  [e2e] {plan_name} {size} B upload FAILED: {exc}")
                    continue
                placed = res["endpoints"]
                replaced = [a for a, b in zip(eps, placed) if a != b]
                e2e_rows.append({**base, "op": "upload", "ok": True, "file_id": res["file_id"],
                                 "placed": "|".join(placed), "replaced": "|".join(replaced),
                                 "upload_ms": res["timings"]["upload_ms"],
                                 "total_ms": res["timings"]["total_ms"]})
                print(f"  [e2e] {plan_name} ({k},{n}) {size:>9} B upload "
                      f"{res['timings']['total_ms']:.0f} ms (shards {res['timings']['upload_ms']:.0f} ms)"
                      + (f"  WARNING: {', '.join(replaced)} replaced by a spare" if replaced else ""))

                for r in range(reads):
                    row = {**base, "op": "read", "read": r, "file_id": res["file_id"]}
                    try:
                        _name, got, stats = reader.retrieve(res["file_id"])
                        tm = stats["timings"]
                        used = stats["storage"]["shards_used"]
                        row.update({
                            "ok": got == data, "total_ms": tm["total_ms"],
                            "t_shards_ms": tm["t_shards_ms"], "t_auth_ms": tm["t_auth_ms"],
                            "served_by": "|".join(placed[i] for i in used),
                            "hedges": stats["storage"]["hedges"],
                            "failures": "; ".join(stats["storage"]["failures"])[:200],
                        })
                    except ClientError as exc:
                        row.update({"ok": False, "error": str(exc)[:160]})
                    e2e_rows.append(row)
                print(f"  [e2e] {plan_name} ({k},{n}) {size:>9} B read  median "
                      f"{fmt(med([x['total_ms'] for x in e2e_rows if x.get('op') == 'read' and x.get('file_id') == res['file_id'] and x.get('ok')]))} ms"
                      f" over {reads} reads")

                # 3 — every shard straight from its endpoint, CID-checked.
                shards = _record_shards(reader, res["file_id"])
                for i, sh in enumerate(shards):
                    stored.append((sh["e"], sh["cid"]))
                    ep = reader.pool[sh["e"]]
                    srow = {"placement": plan_name, "file_bytes": size, "upload": u,
                            "shard": i, "endpoint": sh["e"], "emulated": ep.emulated}
                    try:
                        timing = {}
                        t = time.perf_counter()
                        blob = ep.get(sh["cid"], timing=timing)
                        srow["get_ms"] = round((time.perf_counter() - t) * 1000, 2)
                        srow["ttfb_ms"] = round(timing.get("ttfb_s", 0) * 1000, 2) if timing else None
                        srow["cid_ok"] = compute_cid(blob) == sh["cid"]
                    except Exception as exc:
                        srow["cid_ok"] = False
                        srow["error"] = str(exc)[:160]
                    shard_rows.append(srow)
    return e2e_rows, shard_rows


def _record_shards(client, file_id):
    record, _policy, _info = client._get_verified_record(file_id)
    return record["shards"]


# ── cleanup ─────────────────────────────────────────────────
def cleanup(client, stored):
    """Delete the objects this run stored on real providers (not the batches the node wrote)."""
    removed, failed = 0, 0
    for ep_id, cid in sorted(set(stored)):
        ep = client.pool[ep_id] if ep_id in client.pool else None
        if ep is None or ep.emulated:
            continue
        try:
            if ep.kind == "filebase":
                ep._s3().delete_object(Bucket=ep.bucket, Key=cid)
            elif ep.kind == "kubo":
                requests.post(f"{ep.api}/api/v0/pin/rm", params={"arg": cid}, timeout=15)
            removed += 1
        except Exception:
            failed += 1
    print(f"[REAL] cleanup: removed {removed} objects from real providers"
          + (f", {failed} could not be removed" if failed else ""))


# ── summary ─────────────────────────────────────────────────
def summarise(bench, e2e_rows, shard_rows):
    print("\n=== 1. Each real provider alone (median / p95, ms) ===")
    print(f"{'endpoint':<12}{'shard bytes':>12}{'put p50':>10}{'put p95':>10}{'get p50':>10}{'get p95':>10}{'ok':>7}")
    for key in sorted({(r['endpoint'], r['shard_bytes']) for r in bench}):
        rows = [r for r in bench if (r['endpoint'], r['shard_bytes']) == key]
        good = [r for r in rows if r.get('ok')]
        puts, gets = [r['put_ms'] for r in good], [r['get_ms'] for r in good]
        print(f"{key[0]:<12}{key[1]:>12}{fmt(med(puts)):>10}{fmt(pct(puts, .95)):>10}"
              f"{fmt(med(gets)):>10}{fmt(pct(gets, .95)):>10}{len(good):>4}/{len(rows)}")

    print("\n=== 2. Full pipeline with forced placement (ms) ===")
    print(f"{'placement':<10}{'file bytes':>11}{'upload p50':>12}{'read p50':>10}{'read p95':>10}{'reads ok':>10}  served by")
    for key in sorted({(r['placement'], r['file_bytes']) for r in e2e_rows}):
        ups = [r['total_ms'] for r in e2e_rows if (r['placement'], r['file_bytes']) == key
               and r['op'] == 'upload' and r.get('ok')]
        rd = [r for r in e2e_rows if (r['placement'], r['file_bytes']) == key and r['op'] == 'read']
        good = [r['total_ms'] for r in rd if r.get('ok')]
        served = {}
        for r in rd:
            for e in (r.get('served_by') or '').split('|'):
                if e:
                    served[e] = served.get(e, 0) + 1
        print(f"{key[0]:<10}{key[1]:>11}{fmt(med(ups)):>12}{fmt(med(good)):>10}{fmt(pct(good, .95)):>10}"
              f"{len(good):>6}/{len(rd):<4}  "
              + ", ".join(f"{e}×{c}" for e, c in sorted(served.items())))

    print("\n=== 3. Every stored shard read straight from its endpoint ===")
    for ep in sorted({r['endpoint'] for r in shard_rows}):
        rows = [r for r in shard_rows if r['endpoint'] == ep]
        ok = [r for r in rows if r.get('cid_ok')]
        print(f"{ep:<12} {len(ok)}/{len(rows)} shards CID-verified, median get "
              f"{fmt(med([r['get_ms'] for r in ok]))} ms")


# ── main ────────────────────────────────────────────────────
def main():
    ap = argparse.ArgumentParser(description="Real upload and read on Filebase and Kubo")
    ap.add_argument("--uploads", type=int, default=2, help="uploads per placement and file size")
    ap.add_argument("--reads", type=int, default=10, help="reads per uploaded file")
    ap.add_argument("--bench-runs", type=int, default=5, help="direct put+get per provider and size")
    ap.add_argument("--placements", default="real,mixed,required",
                    help="comma list of: real, mixed, required")
    ap.add_argument("--profile", default="2of3", help="authority profile: 2of3, 3of5 or 4of7")
    ap.add_argument("--sizes", default="", help="comma list of file sizes in bytes")
    ap.add_argument("--quick", action="store_true", help="two sizes, 1 upload, 3 reads")
    ap.add_argument("--cleanup", action="store_true",
                    help="delete the shards and test objects this run put on real providers")
    args = ap.parse_args()

    sizes = [int(x) for x in args.sizes.split(",")] if args.sizes else (
        QUICK_SIZES if args.quick else SIZES)
    if args.quick:
        args.uploads, args.reads, args.bench_runs = 1, 3, 2

    if not filebase_configured():
        print("[REAL] Filebase is NOT configured (FILEBASE_ACCESS_KEY / SECRET_KEY / BUCKET, "
              "or the *_A names, in .env) — it will be missing from this run.")
    os.makedirs(RUN_DIR, exist_ok=True)
    os.makedirs(RESULTS_DIR, exist_ok=True)

    tb = Testbed(Config.TESTBED_DIR, with_node=True, quiet=True, with_kubo=True)
    started = time.time()
    print(f"[REAL] starting an isolated testbed in {RUN_DIR} ...")
    tb.start()
    print(f"[REAL] local Kubo: {tb.kubo_status}")
    stored = []
    try:
        owner, reader, policy_id = make_parties()
        real = real_endpoint_ids(owner)
        emulated = emulated_endpoint_ids(owner)
        configured_kubo = [name for name, _url in kubo_endpoints()]
        print(f"[REAL] real endpoints in the pool: {', '.join(real) or 'none'}"
              f" (Kubo configured: {', '.join(configured_kubo) or 'none'})")
        if not real:
            print("[REAL] no real provider is reachable — nothing to test. Check .env and "
                  "that ipfs is installed (tools/kubo/ipfs.exe).")
            return

        live = []
        for ep_id in real:
            try:
                rtt = owner.pool[ep_id].ping()
                live.append(ep_id)
                print(f"  [ping] {ep_id:<11} {rtt * 1000:.0f} ms")
            except Exception as exc:
                print(f"  [ping] {ep_id:<11} FAILED: {exc} — left out of this run")
        real = live
        if not real:
            print("[REAL] no real provider answered a ping — nothing to test.")
            return

        print("[REAL] probing every endpoint once so read predictions use real telemetry ...")
        owner.refresh_telemetry(rounds=2)
        reader.refresh_telemetry(rounds=1)
        # What each party's telemetry said at the start of this run: the
        # reader's values decide which shards a read asks for first.
        telemetry_snapshot = {
            who: {ep: {"rtt_ms": round(e["rtt_s"] * 1000, 1) if e.get("rtt_s") else None,
                       "bw_MBps": round(e["bw_bps"] / 1e6, 2) if e.get("bw_bps") else None,
                       "probes": len(e.get("history", []))}
                  for ep, e in party.telemetry.data["storage"].items()}
            for who, party in (("owner", owner), ("reader", reader))}

        plans = placements(real, emulated, set(args.placements.split(",")))
        if not plans:
            print("[REAL] no placement is possible with these endpoints.")
            return
        for name, (k, n, eps) in plans.items():
            print(f"[REAL] placement {name}: (k,n)=({k},{n}) on {', '.join(eps)}")

        k_bench = next(iter(plans.values()))[0]
        print(f"\n[REAL] 1/3 provider put+get, shard size for k={k_bench}")
        bench = provider_bench(owner, real, sizes, k_bench, args.bench_runs, stored)
        print("\n[REAL] 2/3 and 3/3 full pipeline and per-shard reads")
        e2e_rows, shard_rows = e2e(owner, reader, policy_id, plans, sizes, args.uploads,
                                   args.reads, args.profile, stored)

        stamp = time.strftime("%Y-%m-%d %H:%M:%S %z", time.localtime(started))
        meta = {"run_at": stamp, "finished_at": time.strftime("%Y-%m-%d %H:%M:%S %z"),
                "telemetry": telemetry_snapshot,
                "real_endpoints": real, "emulated_endpoints": emulated,
                "placements": {k: {"k": v[0], "n": v[1], "endpoints": v[2]} for k, v in plans.items()},
                "profile": args.profile, "sizes": sizes, "uploads": args.uploads,
                "reads": args.reads, "bench_runs": args.bench_runs,
                "kubo_offline": Config.KUBO_OFFLINE,
                "note": "Real-provider validation. kubo-local runs on this machine and is not an "
                        "independent failure domain. Report separately from Parts A-H."}
        # Every run keeps its own files (real_providers_<date>_<time>_*); the
        # un-dated real_providers_* files are a copy of the latest run.
        tag = time.strftime("%Y%m%d_%H%M%S", time.localtime(started))
        paths = []
        for prefix in (f"real_providers_{tag}", "real_providers"):
            with open(os.path.join(RESULTS_DIR, f"{prefix}.json"), "w", encoding="utf-8") as fh:
                json.dump({"meta": meta, "provider": bench, "e2e": e2e_rows, "shards": shard_rows},
                          fh, indent=1)
            files = [write_csv(f"{prefix}_provider.csv", bench),
                     write_csv(f"{prefix}_e2e.csv", e2e_rows),
                     write_csv(f"{prefix}_shards.csv", shard_rows)]
            if prefix != "real_providers":
                paths = [os.path.join(RESULTS_DIR, f"{prefix}.json")] + files
        summarise(bench, e2e_rows, shard_rows)
        print(f"\n[REAL] run at {stamp}; results: " + ", ".join(paths))
        if args.cleanup:
            cleanup(owner, stored)
        else:
            print("[REAL] this run's shards are still on the providers "
                  "(add --cleanup to a run to delete them at the end)")
    finally:
        tb.stop()


if __name__ == "__main__":
    main()
