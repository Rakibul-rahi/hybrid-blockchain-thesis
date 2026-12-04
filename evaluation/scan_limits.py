# ============================================================
# evaluation/scan_limits.py — where does JOINT selection matter?
#
#   python -m evaluation.scan_limits
#
# Offline (no testbed): uses the telemetry cached by the last evaluation
# run and compares, for a grid of limits, what independent selection
# (S3) and LAJTS (S5) would choose. Prints the limit settings under
# which they differ, so Part A can be re-run there with --tag.
# ============================================================

from evaluation import common  # must be first: selects the isolated deployment

import os

from client.pipeline import Client
from config import Config
from lajts import selector

SIZES = {"small": 41_100, "medium": 1_000_000, "large": 6_700_000}
A_MINS = [0.99, 0.994, 0.997, 0.998, 0.999, 0.9995, 0.9999]
R_MAXS = [0.01, 0.002, 0.001]
O_MAXS = [2.0, 1.5, 1.4, 1.34, 1.25, 1.2]


def main():
    owner = Client(os.path.join(Config.CLIENT_DATA_DIR, "owner"))
    storage, authorities, profiles = owner.snapshot()
    rows = []
    for a_min in A_MINS:
        for r_max in R_MAXS:
          for o_max in O_MAXS:
            limits = selector.Limits(a_min, r_max, o_max, Config.Q)
            for cls, size in SIZES.items():
                s3 = selector.select("S3", storage, authorities, profiles, size, limits)
                s5 = selector.select("S5", storage, authorities, profiles, size, limits)
                s3_ms = round(s3.predicted_s * 1000, 1) if s3 else None
                s5_ms = round(s5.predicted_s * 1000, 1) if s5 and s5.feasible else None
                differs = (s3 is None) != (s5_ms is None) or (
                    s3 and s5 and s3.key() != s5.key())
                rows.append({"A_min": a_min, "R_max": r_max, "O_max": o_max, "size": cls,
                             "S3": s3.key() if s3 else "none feasible", "S3_pred_ms": s3_ms,
                             "S5": s5.key() if s5 and s5.feasible else "none feasible",
                             "S5_pred_ms": s5_ms,
                             "gain_pct": round((s3_ms - s5_ms) / s3_ms * 100, 1)
                             if s3_ms and s5_ms else "",
                             "differs": differs})
    common.write_csv("scan_limits.csv", rows)
    print(common.table([r for r in rows if r["differs"] and (r["gain_pct"] != 0.0)],
                       ["A_min", "R_max", "O_max", "size", "S3", "S3_pred_ms", "S5", "S5_pred_ms",
                        "gain_pct"]))


if __name__ == "__main__":
    main()
