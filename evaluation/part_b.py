# ============================================================
# evaluation/part_b.py — what does each engineering change contribute?
#
#   python -m evaluation.part_b            full run (30 reads each)
#   python -m evaluation.part_b --quick
#
# Features are switched on one at a time. (k, n, t, m) is the same in
# every row (the LAJTS choice), so only the pipeline changes.
#
#   B0  the Original pipeline as drawn      baseline for every metric
#   B1  B0 + self-contained record + local record lookup
#                                           effect of removing metadata fetches
#   B2  B1 + k+1 systematic-first fetch with hedging
#                                           effect of fewer bytes and hedged tails
#   B3  B2 + proof inside the authority request
#                                           effect of removing the verification round
#   B4  B3 + connection reuse + local CIDs  effect of the transport fixes
#   B5  B4 + TDH2 label checks + encrypted replies
#                                           COST of the Revision 3 security fixes
#
# B0 to B4 switch the label check and reply encryption OFF, which is
# insecure. The authorities only accept that when the testbed is
# started for this evaluation (--allow-ablation).
#
# All endpoints here are emulated.
# ============================================================

from evaluation import common  # must be first: selects the isolated deployment

import argparse
import json
import os
import time

from client.pipeline import Client, ClientError, PipelineOptions
from config import Config
from core.util import summarize
from lajts import selector

LADDER = [
    ("B0", "Original pipeline as drawn",
     PipelineOptions(mode="light", self_contained_record=False, fetch_mode="all",
                     proof_in_request=False, reuse_connections=False, local_cids=False,
                     secure_key_path=False)),
    ("B1", "+ self-contained record, local lookup",
     PipelineOptions(mode="full", self_contained_record=True, fetch_mode="all",
                     proof_in_request=False, reuse_connections=False, local_cids=False,
                     secure_key_path=False)),
    ("B2", "+ k+1 systematic-first fetch, hedging",
     PipelineOptions(mode="full", self_contained_record=True, fetch_mode="hedged",
                     proof_in_request=False, reuse_connections=False, local_cids=False,
                     secure_key_path=False)),
    ("B3", "+ proof inside the authority request",
     PipelineOptions(mode="full", self_contained_record=True, fetch_mode="hedged",
                     proof_in_request=True, reuse_connections=False, local_cids=False,
                     secure_key_path=False)),
    ("B4", "+ connection reuse, local CIDs",
     PipelineOptions(mode="full", self_contained_record=True, fetch_mode="hedged",
                     proof_in_request=True, reuse_connections=True, local_cids=True,
                     secure_key_path=False)),
    ("B5", "+ TDH2 label checks, encrypted replies",
     PipelineOptions(mode="full", self_contained_record=True, fetch_mode="hedged",
                     proof_in_request=True, reuse_connections=True, local_cids=True,
                     secure_key_path=True)),
]

FILE_BYTES = {"small": 41_100, "medium": 1_000_000, "large": 6_700_000}
QUICK_BYTES = {"small": 41_100, "medium": 600_000, "large": 2_400_000}


def main():
    ap = argparse.ArgumentParser(description="Part B: ablation B0..B5")
    ap.add_argument("--runs", type=int, default=30)
    ap.add_argument("--bw-scale", type=float, default=1.0)
    ap.add_argument("--classes", default="small,medium,large")
    ap.add_argument("--quick", action="store_true")
    args = ap.parse_args()
    if args.quick:
        args.runs = 5
    sizes_all = QUICK_BYTES if args.quick else FILE_BYTES
    sizes = {c: sizes_all[c] for c in args.classes.split(",") if c in sizes_all}

    started = time.time()
    rows = []
    tb = common.start_testbed(bw_scale=args.bw_scale, allow_ablation=True)
    try:
        owner, reader, policy_id = common.make_parties()
        owner.refresh_telemetry(rounds=3)
        reader.refresh_telemetry(rounds=3)

        for class_name, nbytes in sizes.items():
            data = os.urandom(nbytes)
            storage, authorities, profiles = owner.snapshot()
            decision = selector.select("S5", storage, authorities, profiles, nbytes,
                                       owner.limits)
            # Hedging needs a spare beyond k+1, so the ladder uses a
            # configuration with n >= k+2 when LAJTS picked a tighter one.
            if decision.n < decision.k + 2:
                wider = [c for c in selector.enumerate_configs(
                    storage, authorities, profiles, nbytes, owner.limits)
                    if c.feasible and c.n >= c.k + 2]
                if wider:
                    decision = min(wider, key=lambda c: (c.predicted_s, c.overhead))
            print(f"-- {class_name} ({nbytes} bytes), configuration {decision.key()}")

            for bid, label, options in LADDER:
                up_client = Client(owner.home, options=options)
                rd_client = Client(reader.home, options=options)
                upload_ms, file_id, error = [], None, ""
                try:
                    for _ in range(max(3, args.runs // 5)):
                        up = up_client.upload(data, "ablation.bin", policy_id, decision.to_json())
                        upload_ms.append(up["timings"]["total_ms"])
                        file_id = up["file_id"]
                        if not options.self_contained_record:
                            # The reader needs to know where the legacy objects are.
                            rd_client._catalog_put(file_id, {"legacy": up["legacy"]})
                    common.wait_anchored(rd_client, [file_id])
                except (ClientError, RuntimeError) as exc:
                    error = str(exc)

                latencies, downloaded, requested, rounds, fails = [], [], [], [], 0
                parts = {"t_record_ms": [], "t_shards_ms": [], "t_auth_ms": []}
                if file_id and not error:
                    for _ in range(args.runs):
                        try:
                            _n, _d, st = rd_client.retrieve(file_id)
                            latencies.append(st["timings"]["total_ms"])
                            downloaded.append(st["bytes_downloaded"])
                            requested.append(st["storage"]["bytes_requested"])
                            rounds.append(st["rounds"])
                            for key in parts:
                                parts[key].append(st["timings"][key])
                        except ClientError as exc:
                            fails += 1
                            error = str(exc)
                s = summarize(latencies)
                row = {"size_class": class_name, "bytes": nbytes, "config_id": bid,
                       "enabled": label, "kn_tm": decision.key(),
                       "read_p50_ms": s["p50"], "read_p95_ms": s["p95"], "read_p99_ms": s["p99"],
                       "t_record_ms": summarize(parts["t_record_ms"])["p50"],
                       "t_shards_ms": summarize(parts["t_shards_ms"])["p50"],
                       "t_auth_ms": summarize(parts["t_auth_ms"])["p50"],
                       "rounds": max(rounds) if rounds else "",
                       "bytes_downloaded": round(sum(downloaded) / len(downloaded))
                       if downloaded else 0,
                       "bytes_requested": round(sum(requested) / len(requested))
                       if requested else 0,
                       "upload_to_receipt_ms": summarize(upload_ms)["p50"],
                       "failed_reads": fails, "secure": options.secure_key_path}
                if error:
                    row["note"] = error[:120]
                rows.append(row)
                print(f"   {bid}  read p50 {s['p50']:>9.1f} ms   rounds {row['rounds']}   "
                      f"upload {row['upload_to_receipt_ms']:>8.1f} ms"
                      f"{'   ' + error[:60] if error else ''}")

            base = next((r for r in rows if r["size_class"] == class_name
                         and r["config_id"] == "B0"), None)
            prev = None
            for r in [r for r in rows if r["size_class"] == class_name]:
                if base and base["read_p50_ms"] and r["read_p50_ms"]:
                    r["vs_B0_pct"] = round((r["read_p50_ms"] - base["read_p50_ms"])
                                           / base["read_p50_ms"] * 100, 1)
                if prev and prev["read_p50_ms"] and r["read_p50_ms"]:
                    r["step_ms"] = round(r["read_p50_ms"] - prev["read_p50_ms"], 2)
                prev = r
    finally:
        tb.stop()

    path = common.write_csv("part_b_ablation.csv", rows)
    with open(os.path.join(common.RESULTS_DIR, "part_b_ablation.json"), "w",
              encoding="utf-8") as fh:
        json.dump({"meta": {"emulated": True, "runs": args.runs, "bw_scale": args.bw_scale,
                            "fresh_window_s": Config.FRESHNESS_WINDOW_S,
                            "seconds": round(time.time() - started, 1)}, "rows": rows},
                  fh, indent=1)
    print()
    print(common.table(rows, ["size_class", "config_id", "enabled", "read_p50_ms", "read_p95_ms",
                              "rounds", "bytes_requested", "upload_to_receipt_ms", "step_ms",
                              "vs_B0_pct"]))
    print(f"\nAll endpoints emulated. Results: {path}")


if __name__ == "__main__":
    main()
