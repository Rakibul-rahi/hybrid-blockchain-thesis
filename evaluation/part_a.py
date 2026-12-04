# ============================================================
# evaluation/part_a.py — does LAJTS choose well?
#
#   python -m evaluation.part_a                  full run (30 reads each)
#   python -m evaluation.part_a --quick          a few minutes, small files
#
# Every strategy runs on the SAME pipeline. Only the way (k, n, t, m)
# is chosen differs:
#
#   S1  fixed small (2,3)+(2,3)        cost of under-provisioning
#   S2  fixed cautious (4,8)+(4,7)     cost of over-provisioning
#   S3  independent selection          does choosing JOINTLY add anything?
#   S4  LAJTS, average predictor       does the k-th fastest predictor matter?
#   S5  LAJTS as specified             the proposed method
#   S6  oracle                         every feasible configuration measured,
#                                      best one picked afterwards
#
# Conditions:
#   steady            nothing injected
#   slow_storage      one storage provider slows down   (telemetry is stale)
#   storage_down      one storage provider goes down    (telemetry is stale)
#   slow_authority    one authority slows down          (telemetry is stale)
#   refreshed         the slow provider again, AFTER telemetry refreshed
#
# Reported per strategy: read latency p50/p95/p99, bytes downloaded,
# storage overhead, predictor error (predicted vs measured p50), failed
# reads, and regret against the oracle.
#
# All endpoints here are emulated (injected delay and bandwidth).
# ============================================================

from evaluation import common  # must be first: selects the isolated deployment

import argparse
import json
import os
import time

from client.pipeline import ClientError
from config import Config
from core.util import summarize
from lajts import selector

STRATEGY_IDS = ["S1", "S2", "S3", "S4", "S5"]
FILE_BYTES = {"small": 41_100, "medium": 1_000_000, "large": 6_700_000}   # 41.1 KB .. 6.7 MB
QUICK_BYTES = {"small": 41_100, "medium": 600_000, "large": 2_400_000}


def measure_reads(reader, file_id: str, runs: int) -> dict:
    latencies, downloaded, failures, decoded, hedges = [], [], 0, 0, 0
    for _ in range(runs):
        try:
            _name, _data, stats = reader.retrieve(file_id)
            latencies.append(stats["timings"]["total_ms"])
            downloaded.append(stats["bytes_downloaded"])
            decoded += 0 if stats["storage"]["systematic"] else 1
            hedges += stats["storage"]["hedges"]
        except ClientError:
            failures += 1
    s = summarize(latencies)
    return {"runs": runs, "failed_reads": failures,
            "p50_ms": s["p50"], "p95_ms": s["p95"], "p99_ms": s["p99"], "mean_ms": s["mean"],
            "bytes_downloaded": round(sum(downloaded) / len(downloaded)) if downloaded else 0,
            "rs_decodes": decoded, "hedges": hedges}


def choose(owner, size: int, oracle_max: int) -> dict:
    """One decision per strategy, plus the oracle's candidate list, from current telemetry."""
    storage, authorities, profiles = owner.snapshot()
    picks = {}
    for sid in STRATEGY_IDS:
        d = selector.select(sid, storage, authorities, profiles, size, owner.limits)
        if d is not None:
            picks[sid] = d
    feasible = [c for c in selector.enumerate_configs(storage, authorities, profiles, size,
                                                      owner.limits) if c.feasible]
    feasible.sort(key=lambda c: (c.predicted_s, c.overhead))
    if oracle_max and len(feasible) > oracle_max:
        feasible = feasible[:oracle_max]
    return picks, feasible


def upload_configs(owner, policy_id, data: bytes, decisions: list) -> dict:
    """Upload the test file once per distinct configuration. Returns config key -> upload result."""
    uploads = {}
    for d in decisions:
        if d.key() in uploads:
            continue
        try:
            uploads[d.key()] = owner.upload(data, "evaluation.bin", policy_id, d.to_json())
        except ClientError as exc:
            uploads[d.key()] = {"error": str(exc)}
    return uploads


def record_rows(condition, class_name, nbytes, picks, candidates, uploads, reader,
                runs, oracle_runs, rows):
    measured = {}

    def reads_for(key, count):
        if key not in measured:
            up = uploads[key]
            measured[key] = (measure_reads(reader, up["file_id"], count)
                             if "file_id" in up else None)
        return measured[key]

    for sid in STRATEGY_IDS:
        d = picks.get(sid)
        if d is None:
            rows.append({"condition": condition, "size_class": class_name, "bytes": nbytes,
                         "strategy": sid, "label": selector.STRATEGIES[sid][0],
                         "config": "none", "note": "no configuration satisfies this strategy"})
            continue
        m = reads_for(d.key(), runs)
        predicted_ms = round(reader_prediction(reader, d, nbytes) * 1000, 2)
        row = {"condition": condition, "size_class": class_name, "bytes": nbytes,
               "strategy": sid, "label": selector.STRATEGIES[sid][0], "config": d.key(),
               "meets_limits": d.feasible, "A_joint": round(d.a_joint, 5),
               "R_c": round(d.r_c, 5), "overhead": round(d.overhead, 3),
               "predicted_ms": predicted_ms}
        if m is None:
            row["note"] = "upload failed: " + uploads[d.key()].get("error", "")
        else:
            row.update(m)
            if m["p50_ms"]:
                row["predictor_error_pct"] = round(
                    abs(predicted_ms - m["p50_ms"]) / m["p50_ms"] * 100, 1)
        rows.append(row)

    # S6 — the oracle: measure every feasible configuration, pick the best afterwards.
    best = None
    for c in candidates:
        m = reads_for(c.key(), oracle_runs)
        if m and m["runs"] > m["failed_reads"] and (best is None or m["p50_ms"] < best[1]["p50_ms"]):
            best = (c, m)
    if best:
        c, m = best
        rows.append({"condition": condition, "size_class": class_name, "bytes": nbytes,
                     "strategy": "S6", "label": f"Oracle (best of {len(candidates)} measured)",
                     "config": c.key(), "meets_limits": True, "A_joint": round(c.a_joint, 5),
                     "R_c": round(c.r_c, 5), "overhead": round(c.overhead, 3), **m})
        for row in rows:
            if (row["condition"], row["size_class"]) == (condition, class_name) \
                    and row.get("p50_ms") and row["strategy"] != "S6":
                row["regret_ms"] = round(row["p50_ms"] - m["p50_ms"], 2)
                row["regret_pct"] = round((row["p50_ms"] - m["p50_ms"]) / m["p50_ms"] * 100, 1)


def reader_prediction(reader, d, nbytes) -> float:
    predictor = "avg" if d.strategy == "lajts_avg" else "kth"
    value = reader.predict(d.k, d.n, d.profile, nbytes, d.endpoints, predictor)
    return value if value is not None and value != float("inf") else 0.0


def main():
    ap = argparse.ArgumentParser(description="Part A: does LAJTS choose well?")
    ap.add_argument("--runs", type=int, default=30, help="reads per strategy and size class")
    ap.add_argument("--oracle-runs", type=int, default=10)
    ap.add_argument("--oracle-max", type=int, default=0,
                    help="measure only the N best-predicted feasible configurations (0 = all)")
    ap.add_argument("--bw-scale", type=float, default=1.0)
    ap.add_argument("--classes", default="small,medium,large")
    ap.add_argument("--conditions",
                    default="steady,slow_storage,storage_down,slow_authority,refreshed")
    ap.add_argument("--quick", action="store_true", help="small files and few runs")
    ap.add_argument("--tag", default="", help="suffix for the result files, e.g. _tight")
    args = ap.parse_args()
    if args.quick:
        args.runs, args.oracle_runs, args.oracle_max = 5, 3, 6
    sizes_all = QUICK_BYTES if args.quick else FILE_BYTES
    sizes = {c: sizes_all[c] for c in args.classes.split(",") if c in sizes_all}
    conditions = args.conditions.split(",")

    started = time.time()
    rows = []
    tb = common.start_testbed(bw_scale=args.bw_scale)
    try:
        owner, reader, policy_id = common.make_parties()
        owner.refresh_telemetry(rounds=3)
        reader.refresh_telemetry(rounds=3)
        slow_ep = min(owner.snapshot()[0], key=lambda s: s.rtt_s + 1e6 / s.bw_bps).id
        print(f"Testbed up. Fault target: storage {slow_ep}, authority a1. "
              f"{args.runs} reads per cell.\n")

        # Files are uploaded in steady state. Under the three 'stale'
        # conditions the fault arrives afterwards and telemetry is NOT
        # refreshed, so every strategy reads with out-of-date knowledge.
        steady = {}
        for class_name, nbytes in sizes.items():
            data = os.urandom(nbytes)
            picks, candidates = choose(owner, nbytes, args.oracle_max)
            uploads = upload_configs(owner, policy_id, data, list(picks.values()) + candidates)
            steady[class_name] = (nbytes, picks, candidates, uploads)
        common.wait_anchored(reader, [u["file_id"] for _n, _p, _c, ups in steady.values()
                                      for u in ups.values() if "file_id" in u])

        faults = {
            "steady": None,
            "slow_storage": (slow_ep, {"bw_factor": 0.2, "extra_delay_ms": 150}),
            "storage_down": (slow_ep, {"down": True}),
            "slow_authority": ("a1", {"extra_delay_ms": 500}),
        }
        for condition in conditions:
            if condition == "refreshed":
                continue
            print(f"-- condition: {condition}")
            common.reset_faults(tb)
            if faults[condition]:
                common.set_fault(tb, faults[condition][0], **faults[condition][1])
            for class_name, (nbytes, picks, candidates, uploads) in steady.items():
                record_rows(condition, class_name, nbytes, picks, candidates, uploads, reader,
                            args.runs, args.oracle_runs, rows)

        if "refreshed" in conditions:
            # Same slow provider, but now telemetry has seen it: every
            # strategy re-decides and LAJTS can route around it.
            print("-- condition: refreshed (slow storage, telemetry refreshed)")
            common.reset_faults(tb)
            common.set_fault(tb, slow_ep, **faults["slow_storage"][1])
            owner.refresh_telemetry(rounds=3)
            reader.refresh_telemetry(rounds=3)
            fresh = {}
            for class_name, nbytes in sizes.items():
                data = os.urandom(nbytes)
                picks, candidates = choose(owner, nbytes, args.oracle_max)
                uploads = upload_configs(owner, policy_id, data,
                                         list(picks.values()) + candidates)
                fresh[class_name] = (nbytes, picks, candidates, uploads)
            common.wait_anchored(reader, [u["file_id"] for _n, _p, _c, ups in fresh.values()
                                          for u in ups.values() if "file_id" in u])
            for class_name, (nbytes, picks, candidates, uploads) in fresh.items():
                record_rows("refreshed", class_name, nbytes, picks, candidates, uploads, reader,
                            args.runs, args.oracle_runs, rows)
    finally:
        common.reset_faults(tb)
        tb.stop()

    path = common.write_csv(f"part_a_strategies{args.tag}.csv", rows)
    meta = {"emulated": True, "runs": args.runs, "oracle_runs": args.oracle_runs,
            "oracle_max": args.oracle_max, "bw_scale": args.bw_scale, "sizes": sizes,
            "limits": {"A_min": Config.A_MIN, "R_max": Config.R_MAX, "O_max": Config.O_MAX,
                       "q": Config.Q},
            "client_location": "same host as all endpoints (loopback, injected delay)",
            "seconds": round(time.time() - started, 1)}
    with open(os.path.join(common.RESULTS_DIR, f"part_a_strategies{args.tag}.json"), "w",
              encoding="utf-8") as fh:
        json.dump({"meta": meta, "rows": rows}, fh, indent=1)

    print()
    print(common.table(rows, ["condition", "size_class", "strategy", "config", "meets_limits",
                              "overhead", "predicted_ms", "p50_ms", "p95_ms", "failed_reads",
                              "regret_pct"]))
    print(f"\nAll endpoints emulated. Results: {path}  ({meta['seconds']} s)")


if __name__ == "__main__":
    main()
