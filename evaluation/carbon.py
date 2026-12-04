# ============================================================
# evaluation/carbon.py — energy and CO2 of the experiments (thesis 4.5)
#
#   python -m evaluation.carbon --quick                  run every part, quick sizes
#   python -m evaluation.carbon --parts c,a,b            run only some parts
#   python -m evaluation.carbon --watts 45 --hours 2.5   no run, formula only
#
# Each evaluation part is run as a child process while system-wide
# CPU utilisation is sampled once per second (needs psutil). Power is
# estimated with a linear model between idle and full-load power:
#
#     P(t) = P_idle + u(t) * (P_max - P_idle)          (u = CPU utilisation 0..1)
#     E (kWh) = sum P(t) * dt / 3.6e6                  (= P_avg * T / 1000, T in hours)
#     CO2 (kg) = E * 0.62                              (Bangladesh DoE emission factor)
#
# P_idle and P_max are ASSUMPTIONS unless you measured them (a plug-in
# power meter, or HWiNFO / the laptop's battery discharge rate). Pass
# your values with --p-idle / --p-max and state them in the thesis.
# Without psutil, P_max is used for the whole run (an upper bound).
# ============================================================

import argparse
import csv
import os
import subprocess
import sys
import threading
import time

EMISSION_FACTOR = 0.62        # kg CO2 per kWh, Bangladesh Department of Environment
RESULTS_DIR = os.path.join("evaluation", "results")
ALL_PARTS = ["c", "a", "b", "d", "e", "f", "g", "h"]

try:
    import psutil
except ImportError:
    psutil = None


def run_part(part: str, quick: bool, p_idle: float, p_max: float) -> dict:
    cmd = [sys.executable, "-m", f"evaluation.part_{part}"] + (
        ["--quick"] if quick and part != "c" else [])
    samples, stop = [], threading.Event()

    def sampler():
        if psutil is None:
            return
        psutil.cpu_percent(None)
        while not stop.is_set():
            samples.append(psutil.cpu_percent(interval=1.0) / 100.0)

    th = threading.Thread(target=sampler, daemon=True)
    th.start()
    t0 = time.time()
    code = subprocess.call(cmd)
    wall = time.time() - t0
    stop.set()
    th.join(timeout=2)

    util = sum(samples) / len(samples) if samples else 1.0
    p_avg = p_idle + util * (p_max - p_idle)
    return row(f"part_{part}", wall, p_avg, util if samples else None, code)


def row(name, seconds, p_avg, util, code=0) -> dict:
    hours = seconds / 3600
    kwh = p_avg * hours / 1000
    return {"part": name, "exit_code": code, "runtime_s": round(seconds, 1),
            "runtime_h": round(hours, 5),
            "avg_cpu_util": round(util, 3) if util is not None else "not measured",
            "avg_power_W": round(p_avg, 2), "energy_kWh": round(kwh, 6),
            "emission_factor_kg_per_kWh": EMISSION_FACTOR,
            "co2_kg": round(kwh * EMISSION_FACTOR, 6),
            "co2_g": round(kwh * EMISSION_FACTOR * 1000, 3)}


def main():
    ap = argparse.ArgumentParser(description="Energy and CO2 of the evaluation (thesis 4.5)")
    ap.add_argument("--parts", default=",".join(ALL_PARTS))
    ap.add_argument("--quick", action="store_true")
    ap.add_argument("--p-idle", type=float, default=15.0, help="idle power of the machine (W)")
    ap.add_argument("--p-max", type=float, default=65.0, help="full-load power (W)")
    ap.add_argument("--watts", type=float, help="formula only: average power (W)")
    ap.add_argument("--hours", type=float, help="formula only: run time (h)")
    args = ap.parse_args()

    if args.watts is not None and args.hours is not None:
        r = row("given", args.hours * 3600, args.watts, None)
        print(f"E = {args.watts} W x {args.hours} h / 1000 = {r['energy_kWh']} kWh")
        print(f"CO2 = {r['energy_kWh']} kWh x {EMISSION_FACTOR} = {r['co2_kg']} kg "
              f"({r['co2_g']} g)")
        return

    if psutil is None:
        print("psutil not installed: CPU utilisation is not measured, P_max is assumed "
              "for the whole run (upper bound).  pip install psutil")
    rows = []
    for part in [p.strip() for p in args.parts.split(",") if p.strip()]:
        print(f"\n===== part {part} =====")
        rows.append(run_part(part, args.quick, args.p_idle, args.p_max))
    total_s = sum(r["runtime_s"] for r in rows)
    total_kwh = sum(r["energy_kWh"] for r in rows)
    rows.append({"part": "TOTAL", "runtime_s": round(total_s, 1),
                 "runtime_h": round(total_s / 3600, 5),
                 "avg_power_W": round(total_kwh * 1000 / (total_s / 3600), 2) if total_s else 0,
                 "energy_kWh": round(total_kwh, 6),
                 "emission_factor_kg_per_kWh": EMISSION_FACTOR,
                 "co2_kg": round(total_kwh * EMISSION_FACTOR, 6),
                 "co2_g": round(total_kwh * EMISSION_FACTOR * 1000, 3)})

    os.makedirs(RESULTS_DIR, exist_ok=True)
    path = os.path.join(RESULTS_DIR, "part_i_carbon.csv")
    fields = list(dict.fromkeys(k for r in rows for k in r))
    with open(path, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=fields)
        w.writeheader()
        w.writerows(rows)

    print(f"\nPower model: P = {args.p_idle} + u x ({args.p_max} - {args.p_idle}) W")
    for r in rows:
        print(f"  {r['part']:<8} {r['runtime_s']:>8.1f} s  {r['avg_power_W']:>6} W  "
              f"{r['energy_kWh']:.6f} kWh  {r['co2_g']:.3f} g CO2")
    print(f"Results: {path}")


if __name__ == "__main__":
    main()
