# ============================================================
# evaluation/plot_results.py — thesis figures from the result CSVs
#
#   python -m evaluation.plot_results
#
# Reads whatever CSVs exist in evaluation/results/ and writes PNG
# figures (300 dpi, ready for LaTeX \includegraphics) to
# evaluation/results/figures/. A missing CSV just skips its figures.
#
# Needs matplotlib:  pip install matplotlib
# ============================================================

import csv
import os

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

RESULTS = os.path.join("evaluation", "results")
FIGS = os.path.join(RESULTS, "figures")

# Categorical slots in fixed order (validated palette, light mode).
SERIES = ["#2a78d6", "#eb6834", "#1baf7a", "#eda100", "#e87ba4", "#008300", "#6250d6",
          "#e34948"]
INK, INK2, GRID = "#0b0b0b", "#52514e", "#e4e3df"

plt.rcParams.update({
    "figure.dpi": 100, "savefig.dpi": 300, "font.size": 10, "axes.titlesize": 11,
    "axes.edgecolor": INK2, "axes.labelcolor": INK, "xtick.color": INK2, "ytick.color": INK2,
    "axes.spines.top": False, "axes.spines.right": False, "axes.grid": True,
    "grid.color": GRID, "grid.linewidth": 0.8, "axes.axisbelow": True,
    "legend.frameon": False, "lines.linewidth": 2, "lines.markersize": 6,
})


def load(name):
    path = os.path.join(RESULTS, name)
    if not os.path.exists(path):
        return None
    with open(path, encoding="utf-8-sig") as fh:      # tolerate a BOM (Excel / PowerShell)
        return list(csv.DictReader(fh))


def num(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def save(fig, name):
    os.makedirs(FIGS, exist_ok=True)
    fig.tight_layout()
    path = os.path.join(FIGS, name)
    fig.savefig(path, bbox_inches="tight", facecolor="white")
    plt.close(fig)
    print("  wrote", path)


def grouped_bars(ax, groups, series, values, colors=SERIES, ylabel=""):
    """values[s][g] -> bar height; one colour per series, 2px gap between bars."""
    width = 0.8 / max(len(series), 1)
    for si, s in enumerate(series):
        xs = [gi + (si - (len(series) - 1) / 2) * width for gi in range(len(groups))]
        ys = [values[s].get(g) or 0 for g in groups]
        ax.bar(xs, ys, width * 0.92, color=colors[si % len(colors)], label=s,
               edgecolor="white", linewidth=1)
    ax.set_xticks(range(len(groups)))
    ax.set_xticklabels(groups)
    ax.set_ylabel(ylabel)
    ax.grid(axis="x", visible=False)
    lo, hi = ax.get_ylim()
    ax.set_ylim(lo, hi + (hi - lo) * 0.3)        # headroom so the legend clears the bars


# ── Part A ─────────────────────────────────────────────────
def part_a():
    rows = load("part_a_strategies.csv")
    if not rows:
        return
    strategies = []
    for r in rows:
        if r["strategy"] not in strategies:
            strategies.append(r["strategy"])
    labels = {r["strategy"]: f"{r['strategy']} {r['label'].split(' (')[0]}" for r in rows}
    conditions = list(dict.fromkeys(r["condition"] for r in rows))
    for cond in conditions:
        sub = [r for r in rows if r["condition"] == cond]
        sizes = list(dict.fromkeys(r["size_class"] for r in sub))
        for metric in ("p50_ms", "p95_ms"):
            vals = {labels[s]: {r["size_class"]: num(r.get(metric)) for r in sub
                                if r["strategy"] == s} for s in strategies}
            fig, ax = plt.subplots(figsize=(7.5, 3.8))
            grouped_bars(ax, sizes, [labels[s] for s in strategies], vals,
                         ylabel=f"read latency {metric[:3]} (ms)")
            ax.set_title(f"Part A: read latency ({metric[:3]}) by strategy, condition '{cond}'")
            ax.legend(ncol=3, fontsize=8, loc="upper left")
            save(fig, f"a_{cond}_{metric[:3]}.png")
    # Regret of S1..S5 against the oracle, per condition (medium files if present).
    sizes = list(dict.fromkeys(r["size_class"] for r in rows))
    target = "medium" if "medium" in sizes else sizes[0]
    sub = [r for r in rows if r["size_class"] == target and r["strategy"] != "S6"]
    vals = {labels[s]: {r["condition"]: num(r.get("regret_pct")) for r in sub
                        if r["strategy"] == s} for s in strategies if s != "S6"}
    fig, ax = plt.subplots(figsize=(7.5, 3.8))
    grouped_bars(ax, conditions, list(vals), vals, ylabel="regret vs oracle (%)")
    ax.axhline(0, color=INK2, linewidth=0.8)
    ax.set_title(f"Part A: regret against the oracle ({target} files)")
    ax.legend(ncol=3, fontsize=8, loc="upper left")
    save(fig, "a_regret.png")


# ── Part B ─────────────────────────────────────────────────
def part_b():
    rows = load("part_b_ablation.csv")
    if not rows:
        return
    sizes = list(dict.fromkeys(r["size_class"] for r in rows))
    ids = list(dict.fromkeys(r["config_id"] for r in rows))
    vals = {s: {r["config_id"]: num(r["read_p50_ms"]) for r in rows if r["size_class"] == s}
            for s in sizes}
    fig, ax = plt.subplots(figsize=(7.5, 3.8))
    grouped_bars(ax, ids, sizes, vals, ylabel="read latency p50 (ms)")
    ax.set_title("Part B: ablation, one pipeline change at a time (B0 → B5)")
    ax.legend(title="file size")
    save(fig, "b_ablation.png")
    vals = {s: {r["config_id"]: num(r["rounds"]) for r in rows if r["size_class"] == s}
            for s in sizes[:1]}
    fig, ax = plt.subplots(figsize=(6, 3))
    grouped_bars(ax, ids, list(vals), vals, ylabel="network rounds per read")
    ax.set_title("Part B: rounds on the read path")
    save(fig, "b_rounds.png")


# ── Part D ─────────────────────────────────────────────────
def part_d():
    rows = load("part_d_failures.csv")
    if not rows:
        return
    configs = list(dict.fromkeys(r["config"] for r in rows))
    for sweep, col, xlabel in (("storage", "storage_down", "storage providers down"),
                               ("authority", "authorities_down", "authorities down")):
        fig, (a1, a2) = plt.subplots(1, 2, figsize=(9, 3.6))
        for i, c in enumerate(configs):
            sub = [r for r in rows if r["config"] == c and
                   (r["sweep"] == sweep or (r["sweep"] == "storage" and r[col] == "0"))]
            sub.sort(key=lambda r: int(r[col]))
            xs = [int(r[col]) for r in sub]
            a1.plot(xs, [num(r["success_rate"]) for r in sub], marker="o", color=SERIES[i],
                    label=c)
            ok = [r for r in sub if num(r["success_rate"]) == 1.0]
            a2.plot([int(r[col]) for r in ok], [num(r["p50_ms"]) for r in ok], marker="o",
                    color=SERIES[i], label=c)
        a1.set_xlabel(xlabel)
        a1.set_ylabel("read success rate")
        a1.set_ylim(-0.05, 1.05)
        a1.set_title("Success rate")
        a2.set_xlabel(xlabel)
        a2.set_ylabel("read latency p50 (ms)")
        a2.set_title("Latency of successful reads")
        a1.legend(fontsize=8)
        fig.suptitle(f"Part D: reads under injected {sweep} failures (stale telemetry)")
        save(fig, f"d_{sweep}_failures.png")


# ── Part E ─────────────────────────────────────────────────
def part_e():
    rows = load("part_e_scalability.csv")
    if not rows:
        return
    size = [r for r in rows if r["experiment"] == "size"]
    if size:
        xs = [num(r["bytes"]) / 1e6 for r in size]
        fig, (a1, a2) = plt.subplots(1, 2, figsize=(9, 3.6))
        a1.plot(xs, [num(r["read_p50_ms"]) for r in size], marker="o", color=SERIES[0],
                label="read p50")
        a1.plot(xs, [num(r["read_p95_ms"]) for r in size], marker="o", color=SERIES[1],
                label="read p95")
        a1.plot(xs, [num(r["upload_p50_ms"]) for r in size], marker="o", color=SERIES[2],
                label="upload p50")
        a1.set_xscale("log")
        a1.set_xlabel("file size (MB, log scale)")
        a1.set_ylabel("latency (ms)")
        a1.set_title("Latency vs file size")
        a1.legend(fontsize=8)
        a2.plot(xs, [num(r["read_throughput_MBps"]) for r in size], marker="o",
                color=SERIES[0], label="read")
        a2.plot(xs, [num(r["upload_throughput_MBps"]) for r in size], marker="o",
                color=SERIES[2], label="upload")
        a2.set_xscale("log")
        a2.set_xlabel("file size (MB, log scale)")
        a2.set_ylabel("effective throughput (MB/s)")
        a2.set_title("Throughput vs file size")
        a2.legend(fontsize=8)
        for r, x in zip(size, xs):
            a1.annotate(r["config"], (x, num(r["read_p50_ms"])), fontsize=6, color=INK2,
                        textcoords="offset points", xytext=(0, 6), ha="center")
        fig.suptitle("Part E: scalability with file size (LAJTS choice per size)")
        save(fig, "e_size.png")
    conc = [r for r in rows if r["experiment"] == "concurrency"]
    if conc:
        xs = [int(r["readers"]) for r in conc]
        fig, (a1, a2) = plt.subplots(1, 2, figsize=(9, 3.6))
        a1.plot(xs, [num(r["reads_per_s"]) for r in conc], marker="o", color=SERIES[0])
        a1.set_xlabel("concurrent readers")
        a1.set_ylabel("reads per second")
        a1.set_title("Aggregate throughput")
        a2.plot(xs, [num(r["read_p50_ms"]) for r in conc], marker="o", color=SERIES[0],
                label="p50")
        a2.plot(xs, [num(r["read_p95_ms"]) for r in conc], marker="o", color=SERIES[1],
                label="p95")
        a2.set_xlabel("concurrent readers")
        a2.set_ylabel("read latency (ms)")
        a2.set_title("Per-read latency")
        a2.legend(fontsize=8)
        for a in (a1, a2):
            a.set_xticks(xs)
        fig.suptitle(f"Part E: concurrent readers ({conc[0]['bytes']} B file)")
        save(fig, "e_concurrency.png")


# ── Part F ─────────────────────────────────────────────────
def stacked(ax, groups, parts, values, ylabel):
    bottoms = [0.0] * len(groups)
    for i, p in enumerate(parts):
        ys = [values[g].get(p) or 0 for g in groups]
        ax.bar(range(len(groups)), ys, 0.6, bottom=bottoms, color=SERIES[i % len(SERIES)],
               label=p, edgecolor="white", linewidth=1.5)
        bottoms = [b + y for b, y in zip(bottoms, ys)]
    ax.set_xticks(range(len(groups)))
    ax.set_xticklabels(groups)
    ax.set_ylabel(ylabel)
    ax.grid(axis="x", visible=False)
    ax.set_ylim(0, max(bottoms) * 1.35 if bottoms and max(bottoms) else 1)


def part_f():
    stages = load("part_f_stages.csv")
    if stages:
        groups = [f"{int(num(r['bytes'])) / 1e6:g} MB\n{r['config']}" for r in stages]
        up_parts = ["encrypt_ms", "decision_ms", "split_lock_ms", "upload_ms", "record_ms",
                    "admit_ms"]
        vals = {g: {p.replace("_ms", ""): num(r["up_" + p]) for p in up_parts}
                for g, r in zip(groups, stages)}
        fig, (a1, a2) = plt.subplots(1, 2, figsize=(10, 4))
        stacked(a1, groups, [p.replace("_ms", "") for p in up_parts], vals, "time (ms)")
        a1.set_title("Upload: time per stage (p50)")
        a1.legend(fontsize=7)
        # The two read branches run in parallel, so the stack uses the branch
        # wall time; shards / authority times are shown beside it.
        rd_parts = [("t_record_ms", "record + proof"), ("t_branches_ms", "parallel branches"),
                    ("t_aes_ms", "AES decrypt")]
        vals = {g: {lab: num(r["rd_" + p]) for p, lab in rd_parts} for g, r in zip(groups, stages)}
        stacked(a2, groups, [lab for _p, lab in rd_parts], vals, "time (ms)")
        for i, r in enumerate(stages):
            a2.annotate(f"shards {num(r['rd_t_shards_ms']):.0f}\nauth {num(r['rd_t_auth_ms']):.0f}",
                        (i, num(r["rd_total_ms"])), fontsize=6, color=INK2, ha="center",
                        textcoords="offset points", xytext=(0, 4))
        a2.set_title("Read: time per stage (p50)")
        a2.legend(fontsize=7)
        fig.suptitle("Part F: where the time goes (emulated network)")
        save(fig, "f_stages.png")
    micro = load("part_f_micro.csv")
    if micro:
        tdh = [r for r in micro if r["component"] == "TDH2 threshold"]
        if tdh:
            ops = list(dict.fromkeys(r["operation"] for r in tdh))
            profs = list(dict.fromkeys(r["config"] for r in tdh))
            short = {o: o.split(" (")[0].replace("partial decryption + DLEQ proof",
                                                 "partial dec. + proof") for o in ops}
            vals = {p: {short[r["operation"]]: num(r["median_ms"]) for r in tdh
                        if r["config"] == p} for p in profs}
            fig, ax = plt.subplots(figsize=(8, 3.6))
            grouped_bars(ax, [short[o] for o in ops], profs, vals, ylabel="median time (ms)")
            ax.set_title("Part F: TDH2 threshold-crypto cost per operation (CPU only)")
            ax.legend(title="(t, m)")
            plt.setp(ax.get_xticklabels(), fontsize=7)
            save(fig, "f_tdh2.png")
        rs_rows = [r for r in micro if r["component"] == "Reed-Solomon / CID"]
        if rs_rows:
            biggest = max(num(r["bytes"]) for r in rs_rows)
            sub = [r for r in rs_rows if num(r["bytes"]) == biggest]
            ops = list(dict.fromkeys(r["operation"] for r in sub))
            cfgs = list(dict.fromkeys(r["config"] for r in sub))
            vals = {c: {r["operation"].replace("RS ", ""): num(r["median_ms"]) for r in sub
                        if r["config"] == c} for c in cfgs}
            fig, ax = plt.subplots(figsize=(8, 3.6))
            grouped_bars(ax, [o.replace("RS ", "") for o in ops], cfgs, vals,
                         ylabel="median time (ms)")
            ax.set_title(f"Part F: erasure coding and CID cost, {biggest / 1e6:g} MB file")
            ax.legend(title="(k, n)")
            plt.setp(ax.get_xticklabels(), fontsize=8)
            save(fig, "f_reed_solomon.png")


# ── Part G ─────────────────────────────────────────────────
def part_g():
    rows = load("part_g_predictor.csv")
    if not rows:
        return
    fig, ax = plt.subplots(figsize=(5, 4.6))
    allv = []
    for i, (p, lab) in enumerate((("kth", "k-th fastest (LAJTS)"), ("avg", "average (S4)"))):
        pts = [(num(r[f"pred_{p}_ms"]), num(r["measured_p50_ms"])) for r in rows
               if num(r.get(f"pred_{p}_ms")) and num(r.get("measured_p50_ms"))]
        allv += [v for pt in pts for v in pt]
        ax.scatter([a for a, _ in pts], [b for _, b in pts], s=36, color=SERIES[i],
                   edgecolor="white", linewidth=1.5, label=lab, zorder=3)
    if allv:
        lo, hi = min(allv) * 0.9, max(allv) * 1.1
        ax.plot([lo, hi], [lo, hi], color=INK2, linewidth=1, linestyle="--", label="y = x")
        ax.set_xscale("log")
        ax.set_yscale("log")
    ax.set_xlabel("predicted read latency (ms)")
    ax.set_ylabel("measured p50 (ms)")
    ax.set_title("Part G: predicted vs measured latency")
    ax.legend(fontsize=8)
    save(fig, "g_predictor.png")


# ── Part H ─────────────────────────────────────────────────
def part_h():
    merk = load("part_h_merkle.csv")
    if merk:
        xs = [int(r["batch_records"]) for r in merk]
        fig, (a1, a2) = plt.subplots(1, 2, figsize=(9, 3.6))
        a1.plot(xs, [num(r["proof_bytes"]) for r in merk], marker="o", color=SERIES[0])
        a1.set_xscale("log", base=2)
        a1.set_xlabel("records per batch (log2)")
        a1.set_ylabel("inclusion proof size (bytes)")
        a1.set_title("Merkle proof size")
        a2.plot(xs, [num(r["root_ms"]) for r in merk], marker="o", color=SERIES[0],
                label="build root")
        a2.plot(xs, [num(r["verify_ms"]) for r in merk], marker="o", color=SERIES[1],
                label="verify one proof")
        a2.set_xscale("log", base=2)
        a2.set_yscale("log")
        a2.set_xlabel("records per batch (log2)")
        a2.set_ylabel("time (ms, log)")
        a2.set_title("Merkle computation time")
        a2.legend(fontsize=8)
        fig.suptitle("Part H: cost of batching records under one Merkle root")
        save(fig, "h_merkle.png")
    anc = load("part_h_anchoring.csv")
    if anc:
        groups = [r["burst_records"] for r in anc]
        vals = {"p50": {g: num(r["anchor_delay_p50_s"]) for g, r in zip(groups, anc)},
                "max": {g: num(r["anchor_delay_max_s"]) for g, r in zip(groups, anc)}}
        fig, ax = plt.subplots(figsize=(6, 3.6))
        grouped_bars(ax, groups, ["p50", "max"], vals, ylabel="admission → anchored (s)")
        ax.set_xlabel("records admitted in one burst")
        ax.set_title("Part H: anchoring delay (off the read path)")
        ax.legend()
        save(fig, "h_anchoring.png")


# ── Part I ─────────────────────────────────────────────────
def part_i():
    rows = load("part_i_carbon.csv")
    if not rows:
        return
    rows = [r for r in rows if r["part"] != "TOTAL"]
    fig, ax = plt.subplots(figsize=(6.5, 3.4))
    ax.bar([r["part"] for r in rows], [num(r["co2_g"]) for r in rows], 0.6, color=SERIES[0])
    for i, r in enumerate(rows):
        ax.annotate(f"{num(r['co2_g']):.2f} g", (i, num(r["co2_g"])), ha="center", fontsize=8,
                    color=INK2, textcoords="offset points", xytext=(0, 3))
    ax.set_ylabel("CO₂ (g)")
    ax.set_title("Carbon emissions of each experiment (0.62 kg CO₂/kWh)")
    ax.grid(axis="x", visible=False)
    save(fig, "i_carbon.png")


def main():
    for fn in (part_a, part_b, part_d, part_e, part_f, part_g, part_h, part_i):
        fn()
    print("Figures in", FIGS)


if __name__ == "__main__":
    main()
