# ============================================================
# evaluation/part_g.py — is the latency predictor accurate?
#
#   python -m evaluation.part_g              full run
#   python -m evaluation.part_g --quick
#
# LAJTS ranks configurations by a predicted read latency. This part
# checks that prediction against measurement over many configurations:
#
#   for each file size, take up to --configs feasible configurations
#   spread evenly over the predicted ranking (best .. worst), upload
#   the file once per configuration and read it --runs times.
#
# Reported per configuration: predicted latency with the k-th-fastest
# predictor (the one LAJTS uses) and with the average predictor (S4),
# measured p50/p95, and the error of each. Summary rows per size and
# overall: MAPE of each predictor and the Spearman rank correlation
# between predicted and measured latency (ranking is what the
# selector actually depends on).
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

SIZES = {"small": 41_100, "medium": 1_000_000, "large": 6_700_000}
QUICK_SIZES = {"small": 41_100, "medium": 600_000}


def spearman(xs, ys) -> float:
    def ranks(v):
        order = sorted(range(len(v)), key=lambda i: v[i])
        r = [0.0] * len(v)
        i = 0
        while i < len(order):
            j = i
            while j + 1 < len(order) and v[order[j + 1]] == v[order[i]]:
                j += 1
            for p in range(i, j + 1):
                r[order[p]] = (i + j) / 2
            i = j + 1
        return r
    if len(xs) < 3:
        return float("nan")
    rx, ry = ranks(xs), ranks(ys)
    mx, my = sum(rx) / len(rx), sum(ry) / len(ry)
    cov = sum((a - mx) * (b - my) for a, b in zip(rx, ry))
    sx = sum((a - mx) ** 2 for a in rx) ** 0.5
    sy = sum((b - my) ** 2 for b in ry) ** 0.5
    return round(cov / (sx * sy), 3) if sx and sy else float("nan")


def predict_ms(reader, d, nbytes, predictor):
    v = reader.predict(d.k, d.n, d.profile, nbytes, d.endpoints, predictor)
    return round(v * 1000, 2) if v not in (None, float("inf")) else None


def summary_row(scope, rows):
    rows = [r for r in rows if r.get("measured_p50_ms")]
    out = {"scope": scope, "configs": len(rows)}
    for p in ("kth", "avg"):
        errs = [r[f"err_{p}_pct"] for r in rows if r.get(f"err_{p}_pct") is not None]
        out[f"MAPE_{p}_pct"] = round(sum(errs) / len(errs), 1) if errs else ""
        pairs = [(r[f"pred_{p}_ms"], r["measured_p50_ms"]) for r in rows
                 if r.get(f"pred_{p}_ms") is not None]
        out[f"spearman_{p}"] = spearman([a for a, _ in pairs], [b for _, b in pairs])
    return out


def main():
    ap = argparse.ArgumentParser(description="Part G: predictor accuracy")
    ap.add_argument("--runs", type=int, default=15)
    ap.add_argument("--configs", type=int, default=10, help="configurations per file size")
    ap.add_argument("--quick", action="store_true")
    args = ap.parse_args()
    sizes = SIZES
    if args.quick:
        args.runs, args.configs, sizes = 5, 5, QUICK_SIZES

    started = time.time()
    rows = []
    tb = common.start_testbed()
    try:
        owner, reader, policy_id = common.make_parties()
        owner.refresh_telemetry(rounds=3)
        reader.refresh_telemetry(rounds=3)
        for class_name, nbytes in sizes.items():
            storage, authorities, profiles = owner.snapshot()
            feasible = sorted((c for c in selector.enumerate_configs(
                storage, authorities, profiles, nbytes, owner.limits) if c.feasible),
                key=lambda c: c.predicted_s)
            if len(feasible) > args.configs:
                step = (len(feasible) - 1) / (args.configs - 1)
                feasible = [feasible[round(i * step)] for i in range(args.configs)]
            data = os.urandom(nbytes)
            ups = [(c, owner.upload(data, "predictor.bin", policy_id, c.to_json()))
                   for c in feasible]
            common.wait_anchored(reader, [u["file_id"] for _c, u in ups])
            print(f"-- {class_name} ({nbytes} B): {len(ups)} configurations")
            for rank, (c, up) in enumerate(ups, start=1):
                lat = []
                for _ in range(args.runs):
                    try:
                        lat.append(reader.retrieve(up["file_id"])[2]["timings"]["total_ms"])
                    except ClientError:
                        pass
                s = summarize(lat)
                row = {"size_class": class_name, "bytes": nbytes, "config": c.key(),
                       "predicted_rank": rank, "overhead": round(c.overhead, 3),
                       "pred_kth_ms": predict_ms(reader, c, nbytes, "kth"),
                       "pred_avg_ms": predict_ms(reader, c, nbytes, "avg"),
                       "measured_p50_ms": s["p50"], "measured_p95_ms": s["p95"],
                       "reads": len(lat)}
                for p in ("kth", "avg"):
                    if row[f"pred_{p}_ms"] is not None and s["p50"]:
                        row[f"err_{p}_pct"] = round(
                            abs(row[f"pred_{p}_ms"] - s["p50"]) / s["p50"] * 100, 1)
                rows.append(row)
                print(f"   {c.key():<14} predicted {row['pred_kth_ms']:>8} ms   "
                      f"measured p50 {s['p50']:>8.1f} ms   error {row.get('err_kth_pct')} %")
    finally:
        tb.stop()

    summary = [summary_row(c, [r for r in rows if r["size_class"] == c]) for c in sizes]
    summary.append(summary_row("all", rows))
    path = common.write_csv("part_g_predictor.csv", rows)
    common.write_csv("part_g_predictor_summary.csv", summary)
    common.write_json("part_g_predictor.json",
                      {"emulated": True, "runs": args.runs, "configs": args.configs,
                       "sizes": sizes, "summary": summary,
                       "seconds": round(time.time() - started, 1)}, rows)
    print()
    print(common.table(summary, ["scope", "configs", "MAPE_kth_pct", "MAPE_avg_pct",
                                 "spearman_kth", "spearman_avg"]))
    print(f"\nAll endpoints emulated. Results: {path}")


if __name__ == "__main__":
    main()
