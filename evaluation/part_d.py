# ============================================================
# evaluation/part_d.py — does a read survive failures?
#
#   python -m evaluation.part_d              full run (20 reads per cell)
#   python -m evaluation.part_d --quick
#
# Failure-injection sweep. For each configuration a file is uploaded
# once, then providers and authorities are switched off one by one:
#
#   storage    f = 0 .. n-k+1 shard holders down (fastest first, i.e.
#              the ones the reader would ask first: the worst case)
#   authority  f = 0 .. m-t+1 profile members down
#   combined   n-k storage AND m-t authorities down at the same time
#
# The design claims a read succeeds while f <= n-k (storage) and
# f <= m-t (authorities) and fails one step beyond. Telemetry is NOT
# refreshed after the fault, so the reader still tries the dead
# endpoints first and must recover by replacement / hedging.
#
# Reported per cell: success rate, p50/p95 latency, hedges, Reed-Solomon
# decodes (non-systematic reads) and whether the result matches theory.
#
# All endpoints here are emulated.
# ============================================================

from evaluation import common  # must be first: selects the isolated deployment

import argparse
import os
import time

from client.pipeline import ClientError
from core.util import summarize
from lajts import selector

CONFIGS = [(2, 3, "2of3"), (3, 5, "3of5"), (4, 8, "4of7")]


def reads(reader, file_id: str, runs: int, expected: bytes) -> dict:
    lat, hedges, decodes, ok, errors = [], 0, 0, 0, []
    for _ in range(runs):
        try:
            _n, data, st = reader.retrieve(file_id)
            if data != expected:
                errors.append("content mismatch")
                continue
            ok += 1
            lat.append(st["timings"]["total_ms"])
            hedges += st["storage"]["hedges"]
            decodes += 0 if st["storage"]["systematic"] else 1
        except ClientError as exc:
            errors.append(str(exc))
    s = summarize(lat)
    return {"runs": runs, "succeeded": ok, "success_rate": round(ok / runs, 3),
            "p50_ms": s["p50"] if lat else "", "p95_ms": s["p95"] if lat else "",
            "mean_ms": s["mean"] if lat else "",
            "hedges": hedges, "rs_decodes": decodes,
            "error": errors[0][:120] if errors else ""}


def main():
    ap = argparse.ArgumentParser(description="Part D: availability under injected failures")
    ap.add_argument("--runs", type=int, default=20)
    ap.add_argument("--bytes", type=int, default=600_000)
    ap.add_argument("--quick", action="store_true")
    args = ap.parse_args()
    if args.quick:
        args.runs, args.bytes = 5, 200_000

    started = time.time()
    rows = []
    tb = common.start_testbed()
    try:
        owner, reader, policy_id = common.make_parties()
        owner.refresh_telemetry(rounds=3)
        reader.refresh_telemetry(rounds=3)

        configs = []
        for k, n, prof in CONFIGS:
            d = common.find_config(owner, args.bytes, k, n, prof)
            if d is not None:
                configs.append(("fixed", d))
        storage, authorities, profiles = owner.snapshot()
        lajts_pick = selector.select("S5", storage, authorities, profiles, args.bytes,
                                     owner.limits)
        if lajts_pick is not None and lajts_pick.key() not in {d.key() for _, d in configs}:
            configs.append(("LAJTS", lajts_pick))

        data = os.urandom(args.bytes)
        uploads = []
        for source, d in configs:
            up = owner.upload(data, "failure.bin", policy_id, d.to_json())
            uploads.append((source, d, up))
        common.wait_anchored(reader, [u["file_id"] for _s, _d, u in uploads])

        for source, d, up in uploads:
            fid = up["file_id"]
            holders = up["endpoints"]
            members = [aid for aid, _i, _u in reader.directory.profile_members(d.profile)]
            k, n, t, m = d.k, d.n, d.t, d.m
            print(f"-- {d.key()} ({source})  shards on {', '.join(holders)}")

            def cell(kind, f_s, f_a, down):
                common.reset_faults(tb)
                for target in down:
                    common.set_fault(tb, target, down=True)
                res = reads(reader, fid, args.runs, data)
                theory = f_s <= n - k and f_a <= m - t
                row = {"config": d.key(), "source": source, "k": k, "n": n, "t": t, "m": m,
                       "sweep": kind, "storage_down": f_s, "authorities_down": f_a,
                       "down_ids": " ".join(down), "theory_ok": theory,
                       "A_s_model": round(d.a_s, 6), "A_a_model": round(d.a_a, 6),
                       **res}
                row["matches_theory"] = (res["success_rate"] == 1.0) == theory
                rows.append(row)
                print(f"   {kind:<9} storage down {f_s}  auth down {f_a}  "
                      f"success {res['success_rate']:.2f}  p50 {res['p50_ms'] or '-':>8} ms  "
                      f"{'OK' if row['matches_theory'] else 'DIFFERS FROM THEORY'}")

            for f in range(0, n - k + 2):
                cell("storage", f, 0, holders[:f])
            for f in range(1, m - t + 2):
                cell("authority", 0, f, members[:f])
            cell("combined", n - k, m - t, holders[:n - k] + members[:m - t])
    finally:
        common.reset_faults(tb)
        tb.stop()

    path = common.write_csv("part_d_failures.csv", rows)
    common.write_json("part_d_failures.json",
                      {"emulated": True, "runs": args.runs, "bytes": args.bytes,
                       "telemetry": "stale (not refreshed after the fault)",
                       "seconds": round(time.time() - started, 1)}, rows)
    print()
    print(common.table(rows, ["config", "sweep", "storage_down", "authorities_down",
                              "success_rate", "p50_ms", "p95_ms", "hedges", "rs_decodes",
                              "matches_theory"]))
    print(f"\nAll endpoints emulated. Results: {path}")


if __name__ == "__main__":
    main()
