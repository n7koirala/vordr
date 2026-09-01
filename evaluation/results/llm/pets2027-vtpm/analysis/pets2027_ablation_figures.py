#!/usr/bin/env python3
"""
PETS 2027 ablation figures.

Produces four PDF figures under ./figures/, matching the paper's §7 (ablation):

  fig8_delta_n_distribution.pdf   per-round IMA growth (delta_n) with vs without updates
  fig9_ima_growth.pdf             ima_total_count trajectory over rounds — warm vs cold
  fig10_throughput_2x2.pdf        output_throughput across (log_size × interleave) for each condition
  fig11_round_wall_ms_by_combo.pdf median tdx-vordr per-round wall_ms by (log_size, interleave)

Reads the CSVs emitted by pets2027_ablation_aggregate.py; palette + font are
identical to pets2027_figures.py so the ablation figures blend with the main
report figures.
"""
from __future__ import annotations

import csv
import statistics
from collections import defaultdict
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
from matplotlib.patches import Patch

HERE = Path(__file__).resolve().parent
OUT = HERE / "figures"
OUT.mkdir(parents=True, exist_ok=True)

MODEL_LABEL = {"phi3-mini": "Phi-3 Mini", "llama31-8b": "Llama 3.1 8B AWQ"}
CONDITIONS = ["native", "tdx-only", "tdx-vordr"]
COMBO_ORDER = [("cold", "no-updates"), ("cold", "with-updates"),
               ("warm", "no-updates"), ("warm", "with-updates")]
COMBO_LABEL = {
    ("cold", "no-updates"):   "cold\nno-upd",
    ("cold", "with-updates"): "cold\nw/upd",
    ("warm", "no-updates"):   "warm\nno-upd",
    ("warm", "with-updates"): "warm\nw/upd",
}

# ---------------------------------------------------------------- palette --- #
C_BLUE    = "#2a78d6"   # SGX / TDX-vordr
C_ORANGE  = "#eb6834"   # Python / Warm
C_AQUA    = "#1baf7a"   # TDX-only / Cold
C_YELLOW  = "#eda100"   # accent
C_MAGENTA = "#e87ba4"
C_GREEN   = "#008300"
C_VIOLET  = "#4a3aa7"
C_RED     = "#e34948"

INK_PRIMARY   = "#0b0b0b"
INK_SECONDARY = "#52514e"
INK_MUTED     = "#898781"
GRID          = "#e1e0d9"
AXIS          = "#c3c2b7"
SURFACE       = "#fcfcfb"

plt.rcParams.update({
    "font.family": "serif",
    "font.serif": ["Times New Roman", "DejaVu Serif", "serif"],
    "font.size": 10,
    "axes.titlesize": 11,
    "axes.labelsize": 10,
    "axes.labelcolor": INK_SECONDARY,
    "xtick.labelsize": 9,
    "ytick.labelsize": 9,
    "xtick.color": INK_SECONDARY,
    "ytick.color": INK_SECONDARY,
    "legend.fontsize": 9,
    "figure.dpi": 300,
    "savefig.dpi": 300,
    "savefig.bbox": "tight",
    "savefig.pad_inches": 0.05,
    "axes.edgecolor": AXIS,
    "axes.linewidth": 0.8,
    "axes.grid": True,
    "axes.axisbelow": True,
    "grid.color": GRID,
    "grid.linewidth": 0.5,
    "grid.alpha": 1.0,
    "axes.facecolor": SURFACE,
    "figure.facecolor": SURFACE,
})


def fnum(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


def load_rows(csv_path: Path):
    with csv_path.open() as fh:
        return list(csv.DictReader(fh))


def condition_color(cond: str) -> str:
    return {"native": C_GREEN, "tdx-only": C_AQUA, "tdx-vordr": C_BLUE}[cond]


# =========================================================================== #
# fig8 — delta_n distribution (per-round IMA growth) with vs without updates
# =========================================================================== #
def fig8_delta_n_distribution(round_rows):
    """One panel per model. For each (log_size, interleave) show a boxplot of
    per-round ima_agent_delta_entries. tdx-vordr only (that's the only condition
    where per-round IMA growth is measured)."""
    fig, axes = plt.subplots(1, 2, figsize=(11.0, 4.2), sharey=True)
    models = ["phi3-mini", "llama31-8b"]

    per_combo_lists: dict = {}
    for row in round_rows:
        if row["condition"] != "tdx-vordr":
            continue
        if row["phase"] != "measurement":
            continue
        v = fnum(row["ima_agent_delta_entries"])
        if v is None:
            continue
        key = (row["model"], row["log_size"], row["interleave"])
        per_combo_lists.setdefault(key, []).append(v)

    csv_out = HERE / "figures" / "fig8_delta_n_distribution_values.csv"
    with csv_out.open("w", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["model", "log_size", "interleave", "n_rounds",
                    "median", "p95", "max", "mean"])
        for k in sorted(per_combo_lists):
            xs = per_combo_lists[k]
            w.writerow([k[0], k[1], k[2], len(xs),
                        round(statistics.median(xs), 2),
                        round(np.percentile(xs, 95), 2),
                        round(max(xs), 2),
                        round(statistics.mean(xs), 2)])

    for ax, model in zip(axes, models):
        data, labels, colors = [], [], []
        for (ls, iv) in COMBO_ORDER:
            xs = per_combo_lists.get((model, ls, iv), [])
            data.append(xs if xs else [0])
            labels.append(COMBO_LABEL[(ls, iv)])
            colors.append(C_ORANGE if iv == "with-updates" else C_AQUA)

        positions = np.arange(len(data))
        bp = ax.boxplot(
            data, positions=positions,
            widths=0.55, patch_artist=True,
            medianprops=dict(color=INK_PRIMARY, linewidth=1.4),
            whiskerprops=dict(color=INK_SECONDARY, linewidth=1.0),
            capprops=dict(color=INK_SECONDARY, linewidth=1.0),
            boxprops=dict(linewidth=1.0),
            flierprops=dict(marker="o", markersize=3,
                            markerfacecolor=INK_MUTED,
                            markeredgecolor="none", alpha=0.5),
        )
        for patch, c in zip(bp["boxes"], colors):
            patch.set_facecolor(c)
            patch.set_alpha(0.55)
            patch.set_edgecolor(INK_SECONDARY)

        ax.set_xticks(positions)
        ax.set_xticklabels(labels)
        ax.set_title(MODEL_LABEL[model], color=INK_PRIMARY)
        ax.set_ylabel("Per-round Δn (IMA entries)" if ax is axes[0] else "")
        ax.set_yscale("log")

    legend = [
        Patch(facecolor=C_AQUA, alpha=0.55, edgecolor=INK_SECONDARY, label="no-updates"),
        Patch(facecolor=C_ORANGE, alpha=0.55, edgecolor=INK_SECONDARY, label="with-updates"),
    ]
    fig.legend(handles=legend, loc="upper center",
               bbox_to_anchor=(0.5, 1.02), ncol=2, frameon=False)
    fig.suptitle("Per-round IMA growth (Δn) across ablation combos — tdx-vordr, T=30 s SGX",
                 color=INK_PRIMARY, y=1.06)
    fig.tight_layout()
    out = OUT / "fig8_delta_n_distribution.pdf"
    fig.savefig(out)
    plt.close(fig)
    print(f"wrote {out}")


# =========================================================================== #
# fig9 — ima_total_count trajectory over rounds
# =========================================================================== #
def fig9_ima_growth(round_rows):
    """Line plot: ima_total_count vs round_idx, one line per (log_size, interleave).
    One subplot per model. Only warm cells will show the ~100k step at round 0."""
    fig, axes = plt.subplots(1, 2, figsize=(11.0, 4.2), sharey=False)
    models = ["phi3-mini", "llama31-8b"]

    per_series: dict = {}
    for row in round_rows:
        if row["condition"] != "tdx-vordr":
            continue
        if row["phase"] != "measurement":
            continue
        rid = fnum(row["round_idx"])
        tot = fnum(row["ima_total_count"])
        if rid is None or tot is None:
            continue
        key = (row["model"], row["log_size"], row["interleave"])
        per_series.setdefault(key, []).append((int(rid), tot, int(row["repeat"])))

    csv_out = HERE / "figures" / "fig9_ima_growth_values.csv"
    with csv_out.open("w", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["model", "log_size", "interleave", "round_idx",
                    "n_repeats", "median_ima_total"])

        for ax, model in zip(axes, models):
            for (ls, iv) in COMBO_ORDER:
                pts = per_series.get((model, ls, iv), [])
                if not pts:
                    continue
                by_round: dict = defaultdict(list)
                for rid, tot, rep in pts:
                    by_round[rid].append(tot)
                rounds = sorted(by_round)
                med = [statistics.median(by_round[r]) for r in rounds]
                for r_i, m_i in zip(rounds, med):
                    w.writerow([model, ls, iv, r_i, len(by_round[r_i]), int(m_i)])
                style = "-" if iv == "no-updates" else "--"
                color = C_AQUA if ls == "cold" else C_ORANGE
                ax.plot(rounds, med, style, color=color, linewidth=1.6,
                        label=f"{ls}, {iv}")

            ax.set_title(MODEL_LABEL[model], color=INK_PRIMARY)
            ax.set_xlabel("Round index (measurement)")
            if ax is axes[0]:
                ax.set_ylabel("IMA total count")
            ax.set_yscale("log")

    legend = [
        plt.Line2D([], [], color=C_AQUA, linewidth=1.6, linestyle="-",  label="cold, no-updates"),
        plt.Line2D([], [], color=C_AQUA, linewidth=1.6, linestyle="--", label="cold, with-updates"),
        plt.Line2D([], [], color=C_ORANGE, linewidth=1.6, linestyle="-",  label="warm, no-updates"),
        plt.Line2D([], [], color=C_ORANGE, linewidth=1.6, linestyle="--", label="warm, with-updates"),
    ]
    fig.legend(handles=legend, loc="upper center",
               bbox_to_anchor=(0.5, 1.02), ncol=4, frameon=False)
    fig.suptitle("IMA total-count trajectory over measurement rounds — tdx-vordr, T=30 s SGX",
                 color=INK_PRIMARY, y=1.06)
    fig.tight_layout()
    out = OUT / "fig9_ima_growth.pdf"
    fig.savefig(out)
    plt.close(fig)
    print(f"wrote {out}")


# =========================================================================== #
# fig10 — output throughput across the 2×2 combos for each condition
# =========================================================================== #
def fig10_throughput_2x2(all_runs):
    """Grouped bars: one group per (log_size, interleave), one bar per condition.
    Bars show mean output throughput ± std. Native only has cold combos."""
    fig, axes = plt.subplots(1, 2, figsize=(11.0, 4.4), sharey=False)
    models = ["phi3-mini", "llama31-8b"]

    per_cell: dict = {}
    for row in all_runs:
        k = (row["model"], row["condition"], row["log_size"], row["interleave"])
        v = fnum(row["vllm_output_throughput"])
        if v is None:
            continue
        per_cell.setdefault(k, []).append(v)

    csv_out = HERE / "figures" / "fig10_throughput_2x2_values.csv"
    with csv_out.open("w", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["model", "log_size", "interleave", "condition", "n",
                    "mean_output_thpt_toks", "std_output_thpt_toks"])

        for ax, model in zip(axes, models):
            width = 0.25
            x = np.arange(len(COMBO_ORDER))
            for i, cond in enumerate(CONDITIONS):
                means, stds, hatches = [], [], []
                for (ls, iv) in COMBO_ORDER:
                    xs = per_cell.get((model, cond, ls, iv), [])
                    if xs:
                        m = statistics.mean(xs)
                        s = statistics.pstdev(xs) if len(xs) > 1 else 0.0
                        w.writerow([model, ls, iv, cond, len(xs),
                                    round(m, 3), round(s, 3)])
                    else:
                        m, s = 0.0, 0.0
                    means.append(m)
                    stds.append(s)
                    hatches.append("" if xs else "///")
                pos = x + (i - 1) * width
                bars = ax.bar(pos, means, width, yerr=stds,
                              color=condition_color(cond), alpha=0.85,
                              linewidth=0.5, edgecolor="white",
                              capsize=2,
                              error_kw=dict(ecolor=INK_SECONDARY, elinewidth=0.8),
                              label=cond)
                for b, h in zip(bars, hatches):
                    if h:
                        b.set_hatch(h)
                        b.set_facecolor("none")
                        b.set_edgecolor(condition_color(cond))
            ax.set_xticks(x)
            ax.set_xticklabels([COMBO_LABEL[c] for c in COMBO_ORDER])
            ax.set_title(MODEL_LABEL[model], color=INK_PRIMARY)
            if ax is axes[0]:
                ax.set_ylabel("Output throughput (tokens/s)")

    fig.legend(loc="upper center", ncol=3, frameon=False,
               bbox_to_anchor=(0.5, 1.02))
    fig.suptitle("Output throughput across ablation combos (mean ± std). "
                 "Hatched = no data (native skips warm).",
                 color=INK_PRIMARY, y=1.08)
    fig.tight_layout()
    out = OUT / "fig10_throughput_2x2.pdf"
    fig.savefig(out)
    plt.close(fig)
    print(f"wrote {out}")


# =========================================================================== #
# fig11 — median per-round wall_ms by combo (tdx-vordr)
# =========================================================================== #
def fig11_round_wall_ms_by_combo(all_runs):
    """Bars: median measurement-round wall_ms per (log_size, interleave), per model.
    Tests whether either dimension shifts steady-state round latency."""
    fig, axes = plt.subplots(1, 2, figsize=(11.0, 4.4), sharey=False)
    models = ["phi3-mini", "llama31-8b"]

    per_cell: dict = {}
    for row in all_runs:
        if row["condition"] != "tdx-vordr":
            continue
        k = (row["model"], row["log_size"], row["interleave"])
        v = fnum(row["med_wall_ms"])
        if v is None:
            continue
        per_cell.setdefault(k, []).append(v)

    csv_out = HERE / "figures" / "fig11_round_wall_ms_by_combo_values.csv"
    with csv_out.open("w", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["model", "log_size", "interleave", "n_cells",
                    "mean_med_wall_ms", "std_med_wall_ms"])

        for ax, model in zip(axes, models):
            means, stds, colors, labels = [], [], [], []
            for (ls, iv) in COMBO_ORDER:
                xs = per_cell.get((model, ls, iv), [])
                if xs:
                    m = statistics.mean(xs)
                    s = statistics.pstdev(xs) if len(xs) > 1 else 0.0
                    w.writerow([model, ls, iv, len(xs), round(m, 2), round(s, 2)])
                else:
                    m, s = 0.0, 0.0
                means.append(m)
                stds.append(s)
                labels.append(COMBO_LABEL[(ls, iv)])
                if ls == "cold" and iv == "no-updates":
                    colors.append(C_AQUA)
                elif ls == "warm" and iv == "no-updates":
                    colors.append(C_ORANGE)
                elif ls == "cold" and iv == "with-updates":
                    colors.append(C_BLUE)
                else:
                    colors.append(C_YELLOW)

            positions = np.arange(len(labels))
            bars = ax.bar(positions, means, yerr=stds, color=colors,
                          alpha=0.85, capsize=2, linewidth=0.5, edgecolor="white",
                          error_kw=dict(ecolor=INK_SECONDARY, elinewidth=0.8))
            for pos, m in zip(positions, means):
                if m:
                    ax.text(pos, m + 5, f"{m:.0f}", ha="center", va="bottom",
                            color=INK_PRIMARY, fontsize=8)
            ax.set_xticks(positions)
            ax.set_xticklabels(labels)
            ax.set_title(MODEL_LABEL[model], color=INK_PRIMARY)
            if ax is axes[0]:
                ax.set_ylabel("Median round wall_ms (measurement)")

    fig.suptitle("tdx-vordr per-round wall time across ablation combos (T=30 s SGX)",
                 color=INK_PRIMARY, y=1.02)
    fig.tight_layout()
    out = OUT / "fig11_round_wall_ms_by_combo.pdf"
    fig.savefig(out)
    plt.close(fig)
    print(f"wrote {out}")


# =========================================================================== #
def main():
    all_runs = load_rows(HERE / "ablation_all_runs.csv")
    round_rows = load_rows(HERE / "ablation_round_stats.csv")
    fig8_delta_n_distribution(round_rows)
    fig9_ima_growth(round_rows)
    fig10_throughput_2x2(all_runs)
    fig11_round_wall_ms_by_combo(all_runs)


if __name__ == "__main__":
    main()
