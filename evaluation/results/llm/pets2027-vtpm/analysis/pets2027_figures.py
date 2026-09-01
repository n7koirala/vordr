#!/usr/bin/env python3
"""
PETS 2027 paper figures.

Produces six PDF figures under ./figures/, each with a matching *_values.csv:

  fig1_sgx_tax_by_epoch.pdf        SGX enclave tax across epochs × models
  fig2_phase_breakdown_T30.pdf     stacked-bar phase decomposition at T=30 s
  fig3_throughput_vs_condition.pdf tdx-only vs tdx-vordr-{python,sgx} bars
  fig4_freshness_frontier.pdf      per-round wall_ms vs epoch, with tdx-only anchor
  fig5_baseline_cost.pdf           one-time baseline wall_ms across epochs × models
  fig6_ttft_ecdf.pdf               empirical CDF of TTFT (single representative cell)

Style: serif (Times New Roman), 300 DPI, validated categorical palette
(blue slot-1 + orange slot-2 from the reference palette). Chart chrome uses
muted axes and thin gridlines. All series have direct labels where feasible.
"""
from __future__ import annotations

import csv
import json
import statistics
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
from matplotlib.patches import Patch

ROOT = Path(__file__).resolve().parents[1]
OUT = Path(__file__).resolve().parent / "figures"
OUT.mkdir(parents=True, exist_ok=True)

CAMPAIGNS = {
    "phi3-mini":  ROOT / "overnight-phi3-20260731T235829Z"     / "phi3-mini",
    "llama31-8b": ROOT / "phi3-completed-llama31-20260801T212420Z" / "llama31-8b",
}
NATIVE_CAMPAIGN = ROOT / "native-20260802T175843Z"
NATIVE_BASES = {
    "phi3-mini":  NATIVE_CAMPAIGN / "phi3-mini",
    "llama31-8b": NATIVE_CAMPAIGN / "llama31-8b",
}
MODEL_LABEL = {"phi3-mini": "Phi-3 Mini", "llama31-8b": "Llama 3.1 8B AWQ"}
EPOCHS = (15, 30, 60, 300)
REPEATS = (1, 2, 3)

# Validated categorical palette (light-mode)
C_BLUE   = "#2a78d6"   # slot 1 — SGX
C_ORANGE = "#eb6834"   # slot 2 — Python
C_AQUA   = "#1baf7a"   # slot 3 — TDX-only
C_YELLOW = "#eda100"   # slot 4
C_MAGENTA = "#e87ba4"  # slot 5
C_GREEN  = "#008300"   # slot 6
C_VIOLET = "#4a3aa7"   # slot 7
C_RED    = "#e34948"   # slot 8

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


def load_att(base, mode, epoch, repeat):
    p = base / "tdx-vordr" / mode / f"T-{epoch}s" / f"repeat-{repeat}" / "attestations.csv"
    with p.open() as fh:
        return list(csv.DictReader(fh))


def load_vllm(base, condition, mode=None, epoch=None, repeat=1):
    if condition == "tdx-only":
        p = base / "tdx-only" / "T-inf" / f"repeat-{repeat}" / "vllm.json"
    elif condition == "native":
        p = base / "native" / "T-inf" / f"repeat-{repeat}" / "vllm.json"
    else:
        p = base / "tdx-vordr" / mode / f"T-{epoch}s" / f"repeat-{repeat}" / "vllm.json"
    return json.load(p.open())


def native_stat(model, key):
    """Native vLLM metric — mean/std across the 3 native repeats."""
    base = NATIVE_BASES.get(model)
    if not base or not base.exists():
        return (None, None, 0)
    xs = [load_vllm(base, "native", None, None, r).get(key) for r in REPEATS]
    xs = [x for x in xs if x is not None]
    if not xs:
        return (None, None, 0)
    return (statistics.mean(xs),
            statistics.pstdev(xs) if len(xs) > 1 else 0.0,
            len(xs))


def cell_median(rows, key, phase="measurement"):
    xs = [fnum(r[key]) for r in rows if r["phase"] == phase and fnum(r[key]) is not None]
    return statistics.median(xs) if xs else None


def stat(base, mode, epoch, key):
    xs = [cell_median(load_att(base, mode, epoch, r), key) for r in REPEATS]
    xs = [x for x in xs if x is not None]
    return (statistics.mean(xs), statistics.pstdev(xs) if len(xs) > 1 else 0.0, len(xs))


def vll_stat(base, condition, mode, epoch, key):
    xs = [load_vllm(base, condition, mode, epoch, r).get(key) for r in REPEATS]
    xs = [x for x in xs if x is not None]
    return (statistics.mean(xs), statistics.pstdev(xs) if len(xs) > 1 else 0.0, len(xs))


def write_values_csv(path: Path, header, rows):
    with path.open("w", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(header)
        w.writerows(rows)


# =========================================================================== #
# fig1 — SGX enclave tax by epoch, grouped by model
# =========================================================================== #
def fig1_sgx_tax_by_epoch():
    fig, ax = plt.subplots(figsize=(6.4, 3.4))
    x = np.arange(len(EPOCHS))
    width = 0.36
    models = list(CAMPAIGNS.keys())
    rows_csv = [("model", "epoch_sec", "runtime_verify_tax_ms",
                 "checkpoint_commit_tax_ms", "total_enclave_tax_ms", "n_repeats")]

    for i, model in enumerate(models):
        base = CAMPAIGNS[model]
        runtime = []
        seal    = []
        totals  = []
        for T in EPOCHS:
            srv_s, _, _ = stat(base, "sgx",    T, "t_wen_runtime_verify_ms")
            srv_p, _, _ = stat(base, "python", T, "t_wen_runtime_verify_ms")
            cc_s,  _, _ = stat(base, "sgx",    T, "t_wen_checkpoint_commit_ms")
            cc_p,  _, _ = stat(base, "python", T, "t_wen_checkpoint_commit_ms")
            rv_tax = srv_s - srv_p
            cc_tax = cc_s  - cc_p
            runtime.append(rv_tax)
            seal.append(cc_tax)
            totals.append(rv_tax + cc_tax)
            rows_csv.append((model, T, rv_tax, cc_tax, rv_tax + cc_tax, 3))

        offset = (i - 0.5) * width
        colors = [C_BLUE, C_ORANGE]
        base_col = colors[i]
        # Stack: runtime_verify (base) + checkpoint_commit (lighter shade on top)
        # We use a hatched top segment for checkpoint commit
        ax.bar(x + offset, runtime, width, color=base_col,
               edgecolor=SURFACE, linewidth=0.8, label=None)
        ax.bar(x + offset, seal, width, bottom=runtime,
               facecolor=base_col, alpha=0.55, edgecolor=SURFACE, linewidth=0.8,
               hatch="///", label=None)

        # Value labels above each bar
        for xi, t in zip(x + offset, totals):
            ax.annotate(f"{t:.2f}", xy=(xi, t), xytext=(0, 3),
                        textcoords="offset points", ha="center",
                        fontsize=8, color=INK_PRIMARY,
                        fontweight="bold")

    # Legend — model identity + segment identity
    model_handles = [Patch(facecolor=C_BLUE, edgecolor=SURFACE, label=MODEL_LABEL["phi3-mini"]),
                     Patch(facecolor=C_ORANGE, edgecolor=SURFACE, label=MODEL_LABEL["llama31-8b"])]
    segment_handles = [Patch(facecolor=INK_MUTED, edgecolor=SURFACE, label="WEN runtime verify"),
                       Patch(facecolor=INK_MUTED, alpha=0.55, edgecolor=SURFACE,
                             hatch="///", label="WEN checkpoint commit (SGX sealing)")]
    leg1 = ax.legend(handles=model_handles, loc="upper left", frameon=False,
                     bbox_to_anchor=(0.0, 1.0))
    ax.add_artist(leg1)
    ax.legend(handles=segment_handles, loc="upper right", frameon=False)

    ax.set_xticks(x)
    ax.set_xticklabels([f"T = {T} s" for T in EPOCHS])
    ax.set_ylabel("SGX enclave tax per round  (ms)", color=INK_SECONDARY)
    ax.set_title("Per-round SGX WEN enclave tax  (SGX − Python, n=3 mean)",
                 color=INK_PRIMARY, loc="left")
    ax.spines["top"].set_visible(False)
    ax.spines["right"].set_visible(False)
    ax.set_ylim(0, max([r[4] for r in rows_csv[1:]]) * 1.25)
    ax.set_axisbelow(True)

    out_pdf = OUT / "fig1_sgx_tax_by_epoch.pdf"
    fig.savefig(out_pdf)
    fig.savefig(OUT / "fig1_sgx_tax_by_epoch.png")
    plt.close(fig)
    write_values_csv(OUT / "fig1_sgx_tax_by_epoch_values.csv",
                     rows_csv[0], rows_csv[1:])
    print(f"wrote {out_pdf}")


# =========================================================================== #
# fig2 — phase breakdown at T=30 s (stacked bar, 4 bars: 2 modes × 2 models)
# =========================================================================== #
def fig2_phase_breakdown_T30():
    phases = [
        ("Response transfer",     "t_response_receive_ms",     C_BLUE),
        ("CVM vTPM quote",        "t_server_vtpm_quote_ms",    C_ORANGE),
        ("CVM TDX quote",         "t_server_tdx_quote_ms",     C_AQUA),
        ("CVM IMA extract",       "t_server_ima_extract_ms",   C_YELLOW),
        ("WEN runtime verify",    "t_wen_runtime_verify_ms",   C_MAGENTA),
        ("WEN checkpoint commit", "t_wen_checkpoint_commit_ms", C_VIOLET),
        ("Other",                 None,                        C_RED),
    ]

    cell_labels = []
    per_cell = []      # list of dicts phase_label -> ms
    rows_csv = [("model", "mode", "phase", "phase_key", "mean_ms", "n_repeats")]

    for model, base in CAMPAIGNS.items():
        for mode in ("sgx", "python"):
            cell_labels.append(f"{MODEL_LABEL[model]}\n{mode.upper()}")
            comp = {}
            phase_sum = 0.0
            wall_mean, _, _ = stat(base, mode, 30, "wall_ms")
            for label, key, _ in phases[:-1]:
                m, _, _ = stat(base, mode, 30, key)
                comp[label] = m
                phase_sum += m
                rows_csv.append((model, mode, label, key, m, 3))
            other = max(0.0, wall_mean - phase_sum)
            comp["Other"] = other
            rows_csv.append((model, mode, "Other", "wall_ms - components", other, 3))
            comp["_total"] = wall_mean
            per_cell.append(comp)

    fig, ax = plt.subplots(figsize=(6.6, 4.4))
    y = np.arange(len(cell_labels))
    left_offsets = np.zeros(len(cell_labels))

    for label, _, color in phases:
        vals = np.array([c[label] for c in per_cell])
        ax.barh(y, vals, left=left_offsets, color=color,
                edgecolor=SURFACE, linewidth=1.2, label=label)
        left_offsets += vals

    # Total labels at right
    for yi, comp in zip(y, per_cell):
        ax.annotate(f"{comp['_total']:.0f} ms",
                    xy=(comp["_total"], yi), xytext=(4, 0),
                    textcoords="offset points",
                    ha="left", va="center",
                    fontsize=9, color=INK_PRIMARY, fontweight="bold")

    ax.set_yticks(y)
    ax.set_yticklabels(cell_labels)
    ax.invert_yaxis()
    ax.set_xlabel("Round wall time  (ms)", color=INK_SECONDARY)
    ax.set_title("Per-round attestation phase breakdown at T = 30 s  (n=3 means)",
                 color=INK_PRIMARY, loc="left")
    ax.spines["top"].set_visible(False)
    ax.spines["right"].set_visible(False)
    ax.spines["left"].set_visible(False)
    ax.tick_params(axis="y", length=0)
    ax.grid(axis="x")
    ax.grid(axis="y", visible=False)
    # Give the axis some breathing room below for the legend
    fig.subplots_adjust(bottom=0.30)
    # Legend below the axis, well clear of the x-tick labels
    ax.legend(loc="upper center", frameon=False, ncol=4,
              bbox_to_anchor=(0.5, -0.28), fontsize=9,
              handlelength=1.5, columnspacing=1.2)

    out_pdf = OUT / "fig2_phase_breakdown_T30.pdf"
    fig.savefig(out_pdf)
    fig.savefig(OUT / "fig2_phase_breakdown_T30.png")
    plt.close(fig)
    write_values_csv(OUT / "fig2_phase_breakdown_T30_values.csv",
                     rows_csv[0], rows_csv[1:])
    print(f"wrote {out_pdf}")


# =========================================================================== #
# fig3 — vLLM output_throughput vs condition, panel per model, T on x
# =========================================================================== #
def fig3_throughput_vs_condition():
    fig, axes = plt.subplots(1, 2, figsize=(7.5, 3.4), sharey=False)
    rows_csv = [("model", "condition", "epoch_sec",
                 "output_throughput_mean", "output_throughput_std", "n_repeats")]

    for ax, (model, base) in zip(axes, CAMPAIGNS.items()):
        x = np.arange(len(EPOCHS))
        width = 0.36
        sgx_mean = []; sgx_std = []
        py_mean  = []; py_std  = []
        for T in EPOCHS:
            m, s, _ = vll_stat(base, "tdx-vordr", "sgx", T, "output_throughput")
            sgx_mean.append(m); sgx_std.append(s)
            rows_csv.append((model, "tdx-vordr-sgx", T, m, s, 3))
            m, s, _ = vll_stat(base, "tdx-vordr", "python", T, "output_throughput")
            py_mean.append(m); py_std.append(s)
            rows_csv.append((model, "tdx-vordr-python", T, m, s, 3))

        anchor_m, anchor_s, _ = vll_stat(base, "tdx-only", None, None, "output_throughput")
        rows_csv.append((model, "tdx-only", None, anchor_m, anchor_s, 3))
        native_m, native_s, native_n = native_stat(model, "output_throughput")
        if native_n:
            rows_csv.append((model, "native", None, native_m, native_s, native_n))

        ax.bar(x - width/2, sgx_mean, width, yerr=sgx_std, color=C_BLUE,
               edgecolor=SURFACE, linewidth=0.6, capsize=3,
               ecolor=INK_SECONDARY, label="Vordr (SGX WEN)")
        ax.bar(x + width/2, py_mean, width, yerr=py_std, color=C_ORANGE,
               edgecolor=SURFACE, linewidth=0.6, capsize=3,
               ecolor=INK_SECONDARY, label="Vordr (Python WEN)")

        # tdx-only anchor as a horizontal band
        ax.axhspan(anchor_m - anchor_s, anchor_m + anchor_s,
                   color=C_AQUA, alpha=0.14, lw=0)
        ax.axhline(anchor_m, color=C_AQUA, linewidth=1.6, linestyle=(0, (4, 2)),
                   label=f"TDX-only ({anchor_m:.2f} ± {anchor_s:.3f})")

        # Native anchor (green) — the "cost of confidential execution" reference
        if native_n:
            ax.axhspan(native_m - native_s, native_m + native_s,
                       color=C_GREEN, alpha=0.10, lw=0)
            ax.axhline(native_m, color=C_GREEN, linewidth=1.6, linestyle=(0, (1, 2)),
                       label=f"Native ({native_m:.2f} ± {native_s:.3f})")

        ax.set_xticks(x)
        ax.set_xticklabels([f"T={T}" for T in EPOCHS])
        ax.set_title(MODEL_LABEL[model], color=INK_PRIMARY, loc="left")
        ax.set_xlabel("Attestation epoch (s)", color=INK_SECONDARY)
        ax.spines["top"].set_visible(False)
        ax.spines["right"].set_visible(False)

        # Y range: cover BOTH anchors + all bars, plus a small margin
        all_vals = sgx_mean + py_mean + [anchor_m]
        if native_n:
            all_vals.append(native_m)
        span = (max(all_vals) - min(all_vals)) * 0.6 + max([*sgx_std, *py_std,
                                                             anchor_s,
                                                             native_s if native_n else 0]) * 3
        mid = (max(all_vals) + min(all_vals)) / 2
        half = max(span, 0.02 * mid)
        ax.set_ylim(mid - half, mid + half)

    axes[0].set_ylabel("Output throughput  (tok/s)", color=INK_SECONDARY)
    # Single legend at figure level — up to 4 entries (2 Vordr bars + 2 anchors)
    handles, labels = axes[0].get_legend_handles_labels()
    fig.legend(handles, labels, loc="upper center", frameon=False,
               ncol=4, bbox_to_anchor=(0.5, 1.05), fontsize=8.5)
    fig.suptitle("Application throughput — Vordr conditions vs Native and TDX-only baselines",
                 color=INK_PRIMARY, x=0.02, ha="left", y=1.13, fontsize=11)

    out_pdf = OUT / "fig3_throughput_vs_condition.pdf"
    fig.savefig(out_pdf)
    fig.savefig(OUT / "fig3_throughput_vs_condition.png")
    plt.close(fig)
    write_values_csv(OUT / "fig3_throughput_vs_condition_values.csv",
                     rows_csv[0], rows_csv[1:])
    print(f"wrote {out_pdf}")


# =========================================================================== #
# fig4 — freshness frontier: per-round wall_ms vs epoch, per model + mode
# =========================================================================== #
def fig4_freshness_frontier():
    fig, ax = plt.subplots(figsize=(6.4, 3.6))
    rows_csv = [("model", "mode", "epoch_sec",
                 "wall_ms_mean", "wall_ms_std", "n_repeats")]

    style_map = {
        ("phi3-mini",  "sgx"):    dict(color=C_BLUE,   marker="o", label=f"{MODEL_LABEL['phi3-mini']} · SGX WEN"),
        ("phi3-mini",  "python"): dict(color=C_BLUE,   marker="s", linestyle=(0,(4,2)),
                                        markerfacecolor=SURFACE,
                                        label=f"{MODEL_LABEL['phi3-mini']} · Python WEN"),
        ("llama31-8b", "sgx"):    dict(color=C_ORANGE, marker="o", label=f"{MODEL_LABEL['llama31-8b']} · SGX WEN"),
        ("llama31-8b", "python"): dict(color=C_ORANGE, marker="s", linestyle=(0,(4,2)),
                                        markerfacecolor=SURFACE,
                                        label=f"{MODEL_LABEL['llama31-8b']} · Python WEN"),
    }

    for (model, mode), style in style_map.items():
        base = CAMPAIGNS[model]
        means = []; stds = []
        for T in EPOCHS:
            m, s, _ = stat(base, mode, T, "wall_ms")
            means.append(m); stds.append(s)
            rows_csv.append((model, mode, T, m, s, 3))
        color = style.pop("color")
        ax.errorbar(EPOCHS, means, yerr=stds, color=color,
                    capsize=3, ecolor=color, linewidth=1.4,
                    markersize=6, markeredgewidth=1.2, markeredgecolor=color,
                    **style)

    ax.set_xscale("log")
    ax.set_xticks(EPOCHS)
    ax.set_xticklabels([str(T) for T in EPOCHS])
    ax.set_xlabel("Attestation epoch  T  (s, log scale)", color=INK_SECONDARY)
    ax.set_ylabel("Median per-round wall time  (ms)", color=INK_SECONDARY)
    ax.set_title("Per-round attestation latency vs epoch  (freshness–performance frontier)",
                 color=INK_PRIMARY, loc="left")
    ax.spines["top"].set_visible(False)
    ax.spines["right"].set_visible(False)
    ax.legend(loc="lower left", frameon=False)

    out_pdf = OUT / "fig4_freshness_frontier.pdf"
    fig.savefig(out_pdf)
    fig.savefig(OUT / "fig4_freshness_frontier.png")
    plt.close(fig)
    write_values_csv(OUT / "fig4_freshness_frontier_values.csv",
                     rows_csv[0], rows_csv[1:])
    print(f"wrote {out_pdf}")


# =========================================================================== #
# fig5 — one-time baseline cost across epochs × models
# =========================================================================== #
def fig5_baseline_cost():
    fig, ax = plt.subplots(figsize=(6.4, 3.4))
    x = np.arange(len(EPOCHS))
    width = 0.20
    rows_csv = [("model", "mode", "epoch_sec",
                 "baseline_wall_ms_mean", "baseline_wall_ms_std", "n_repeats")]

    def baseline_stats(base, mode, T):
        vals = []
        for r in REPEATS:
            rows = load_att(base, mode, T, r)
            b = [fnum(row["wall_ms"]) for row in rows if row["phase"] == "baseline"]
            if b:
                vals.append(b[0])
        vals = [v for v in vals if v is not None]
        if not vals: return (None, None, 0)
        return (statistics.mean(vals),
                statistics.pstdev(vals) if len(vals) > 1 else 0.0,
                len(vals))

    style = [
        ("phi3-mini",  "sgx",    C_BLUE,   f"{MODEL_LABEL['phi3-mini']} · SGX",     -1.5),
        ("phi3-mini",  "python", C_BLUE,   f"{MODEL_LABEL['phi3-mini']} · Python",  -0.5),
        ("llama31-8b", "sgx",    C_ORANGE, f"{MODEL_LABEL['llama31-8b']} · SGX",     0.5),
        ("llama31-8b", "python", C_ORANGE, f"{MODEL_LABEL['llama31-8b']} · Python",  1.5),
    ]

    for model, mode, color, label, offset in style:
        means = []; stds = []
        base = CAMPAIGNS[model]
        for T in EPOCHS:
            m, s, _ = baseline_stats(base, mode, T)
            means.append(m); stds.append(s)
            rows_csv.append((model, mode, T, m, s, 3))
        # SGX solid, Python hatched
        kwargs = dict(color=color, edgecolor=SURFACE, linewidth=0.5)
        if mode == "python":
            kwargs.update(alpha=0.55, hatch="///")
        ax.bar(x + offset * width, means, width, yerr=stds,
               capsize=2.5, ecolor=INK_SECONDARY, label=label, **kwargs)

    ax.set_xticks(x)
    ax.set_xticklabels([f"T = {T}" for T in EPOCHS])
    ax.set_ylabel("Baseline (full IMA replay) wall time  (ms)", color=INK_SECONDARY)
    ax.set_title("One-time baseline attestation cost  (n=3 mean ± std)",
                 color=INK_PRIMARY, loc="left")
    ax.spines["top"].set_visible(False)
    ax.spines["right"].set_visible(False)
    ax.legend(loc="upper right", frameon=False, ncol=2, fontsize=8)

    out_pdf = OUT / "fig5_baseline_cost.pdf"
    fig.savefig(out_pdf)
    fig.savefig(OUT / "fig5_baseline_cost.png")
    plt.close(fig)
    write_values_csv(OUT / "fig5_baseline_cost_values.csv",
                     rows_csv[0], rows_csv[1:])
    print(f"wrote {out_pdf}")


# =========================================================================== #
# fig6 — TTFT eCDF at T=30 s (representative cell, r=1)
# =========================================================================== #
def fig6_ttft_ecdf():
    fig, axes = plt.subplots(1, 2, figsize=(7.5, 3.4), sharey=True)
    rows_csv = [("model", "condition", "rank", "ttft_ms")]

    for ax, (model, base) in zip(axes, CAMPAIGNS.items()):
        for label, cond, mode, color, ls in (
            ("TDX-only",           "tdx-only",  None,     C_AQUA,   "-"),
            ("Vordr (SGX WEN)",    "tdx-vordr", "sgx",    C_BLUE,   "-"),
            ("Vordr (Python WEN)", "tdx-vordr", "python", C_ORANGE, (0,(4,2))),
        ):
            v = load_vllm(base, cond, mode, 30 if cond=="tdx-vordr" else None, 1)
            # vLLM's raw `ttfts` array is stored in SECONDS; convert to milliseconds
            ttfts = sorted(x * 1000.0 for x in v.get("ttfts", []))
            if not ttfts:
                continue
            n = len(ttfts)
            y = np.arange(1, n + 1) / n
            ax.step(ttfts, y, where="post", color=color, linewidth=1.6,
                    linestyle=ls, label=label)
            for rank, val in enumerate(ttfts, start=1):
                rows_csv.append((model, f"{cond}{'-'+mode if mode else ''}", rank, val))

        ax.set_xlabel("TTFT  (ms)", color=INK_SECONDARY)
        ax.set_title(MODEL_LABEL[model], color=INK_PRIMARY, loc="left")
        ax.spines["top"].set_visible(False)
        ax.spines["right"].set_visible(False)
        ax.set_ylim(0, 1.02)
        ax.grid(True)
        ax.set_xlim(left=0)

    axes[0].set_ylabel("Empirical CDF", color=INK_SECONDARY)
    handles, labels = axes[0].get_legend_handles_labels()
    fig.legend(handles, labels, loc="upper center", frameon=False, ncol=3,
               bbox_to_anchor=(0.5, 1.03))
    fig.suptitle("TTFT distribution at T = 30 s  (representative cell, r=1)",
                 color=INK_PRIMARY, x=0.02, ha="left", y=1.10, fontsize=11)

    out_pdf = OUT / "fig6_ttft_ecdf.pdf"
    fig.savefig(out_pdf)
    fig.savefig(OUT / "fig6_ttft_ecdf.png")
    plt.close(fig)
    write_values_csv(OUT / "fig6_ttft_ecdf_values.csv",
                     rows_csv[0], rows_csv[1:])
    print(f"wrote {out_pdf}")


# =========================================================================== #
# fig7 — Cost of confidential execution: Native vs TDX-only per metric
# =========================================================================== #
def fig7_native_vs_tdx_overhead():
    """Grouped bars: for each metric, show Native and TDX-only side by side per model.
    Percentage delta annotated above each TDX bar."""
    fig, axes = plt.subplots(1, 2, figsize=(7.6, 3.6), sharey=False)
    rows_csv = [("model", "metric",
                 "native_mean", "native_std",
                 "tdx_only_mean", "tdx_only_std",
                 "abs_delta", "pct_delta")]

    for ax, (model, base) in zip(axes, CAMPAIGNS.items()):
        # Two metrics: throughput and median TTFT (different scales — small multiples)
        # Simpler: single metric per panel? No — show throughput and TTFT on twin sub-panels
        # is confusing. Use ONE metric per panel: throughput on left, TTFT on right.
        pass  # placeholder

    plt.close(fig)  # discard the wireframe

    # Actual figure: two columns each with grouped bars for two metrics × 2 conditions
    fig, axes = plt.subplots(2, 2, figsize=(7.6, 5.6), sharex="col")
    metrics = [
        ("output_throughput", "Output throughput (tok/s)", "higher is better", False),
        ("median_ttft_ms",    "Median TTFT (ms)",          "lower is better",  True),
    ]
    width = 0.34
    x_pos = np.arange(len(CAMPAIGNS))

    for row_idx, (metric_key, ylabel, direction_note, lower_is_better) in enumerate(metrics):
        for col_idx, (model, base) in enumerate(CAMPAIGNS.items()):
            ax = axes[row_idx, col_idx]

            native_m, native_s, native_n = native_stat(model, metric_key)
            tdx_m,    tdx_s,    _        = vll_stat(base, "tdx-only", None, None, metric_key)

            if native_m is None:
                continue

            # Two-bar cluster centered on x=0
            ax.bar(0 - width/2, native_m, width, yerr=native_s,
                   color=C_GREEN, edgecolor=SURFACE, linewidth=0.6,
                   capsize=3, ecolor=INK_SECONDARY, label="Native")
            ax.bar(0 + width/2, tdx_m, width, yerr=tdx_s,
                   color=C_AQUA, edgecolor=SURFACE, linewidth=0.6,
                   capsize=3, ecolor=INK_SECONDARY, label="TDX-only")

            # Value labels above bars
            for xi, val, sd in [(-width/2, native_m, native_s), (width/2, tdx_m, tdx_s)]:
                ax.annotate(f"{val:.2f}" if metric_key == "output_throughput" else f"{val:.0f}",
                            xy=(xi, val + sd), xytext=(0, 3),
                            textcoords="offset points", ha="center",
                            fontsize=8, color=INK_PRIMARY)

            # Delta annotation
            abs_d = tdx_m - native_m
            pct_d = 100 * abs_d / native_m if native_m else 0
            arrow = "↓" if abs_d < 0 else "↑"
            # Whether that direction is bad
            is_bad = ((abs_d < 0) if not lower_is_better else (abs_d > 0))
            color = C_RED if is_bad else C_GREEN
            ax.annotate(f"{arrow} {abs(pct_d):.1f}% vs Native",
                        xy=(0, max(native_m, tdx_m) + max(native_s, tdx_s)),
                        xytext=(0, 20), textcoords="offset points",
                        ha="center", fontsize=9, color=color, fontweight="bold")

            rows_csv.append((model, metric_key,
                             native_m, native_s, tdx_m, tdx_s, abs_d, pct_d))

            ax.set_xticks([0])
            ax.set_xticklabels([MODEL_LABEL[model]])
            ax.spines["top"].set_visible(False)
            ax.spines["right"].set_visible(False)

            if col_idx == 0:
                ax.set_ylabel(ylabel, color=INK_SECONDARY)

            # Head-room for the arrow annotation
            hi = max(native_m + native_s, tdx_m + tdx_s)
            lo = 0
            ax.set_ylim(lo, hi * 1.35)

    # Single figure-level legend up top — avoids overlap with per-panel annotations
    from matplotlib.patches import Patch
    fig.legend(
        handles=[
            Patch(facecolor=C_GREEN, edgecolor=SURFACE, label="Native"),
            Patch(facecolor=C_AQUA,  edgecolor=SURFACE, label="TDX-only"),
        ],
        loc="upper center", frameon=False, ncol=2,
        bbox_to_anchor=(0.5, 1.02), fontsize=9,
    )
    fig.suptitle("Cost of confidential execution — Native vs TDX-only  (n=3, mean ± std)",
                 color=INK_PRIMARY, x=0.02, ha="left", y=1.07, fontsize=11)
    fig.subplots_adjust(hspace=0.35, top=0.90)

    out_pdf = OUT / "fig7_native_vs_tdx_overhead.pdf"
    fig.savefig(out_pdf)
    fig.savefig(OUT / "fig7_native_vs_tdx_overhead.png")
    plt.close(fig)
    write_values_csv(OUT / "fig7_native_vs_tdx_overhead_values.csv",
                     rows_csv[0], rows_csv[1:])
    print(f"wrote {out_pdf}")


def main():
    fig1_sgx_tax_by_epoch()
    fig2_phase_breakdown_T30()
    fig3_throughput_vs_condition()
    fig4_freshness_frontier()
    fig5_baseline_cost()
    fig6_ttft_ecdf()
    fig7_native_vs_tdx_overhead()


if __name__ == "__main__":
    main()
