#!/usr/bin/env python3
"""Remake nginx Figure 2 with simplified labels and no error bars."""

from __future__ import annotations

import csv
import json
import math
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.ticker import FuncFormatter
import numpy as np


HERE = Path(__file__).resolve().parent.parent
NGINX_ROOT = HERE.parent.parent
FIGURES_DIR = HERE / "figures"
ROOTS = [
    NGINX_ROOT / "matrix-1kb-vordr-20260805",
    NGINX_ROOT / "matrix-100kb-vordr-20260811",
]

COND_ORDER = ["native", "tdx-only", "tdx-vordr"]
COND_COLORS = {
    "native": "#7f8c8d",
    "tdx-only": "#27ae60",
    "tdx-vordr": "#2980b9",
}
COND_LABELS = {
    "native": "Native",
    "tdx-only": "TDX",
    "tdx-vordr": "TDX-Vordr",
}
PAYLOADS = ["1kb", "100kb"]
PERCENTILES = [("p50", "p50"), ("p90", "p90"), ("p99", "p99"), ("p999", "p99.9"), ("p9999", "p99.99")]
Y_LIMS = {
    "1kb": (0.95, 60.0),
    "100kb": (0.95, 60.0),
}
Y_TICKS = {
    "1kb": [1, 2, 3, 5, 10, 20, 50],
    "100kb": [1, 2, 3, 5, 10, 20, 50],
}


plt.rcParams.update(
    {
        "font.family": "serif",
        "font.serif": ["Times New Roman", "DejaVu Serif", "serif"],
        "font.size": 13,
        "axes.titlesize": 15,
        "axes.labelsize": 14,
        "xtick.labelsize": 12.5,
        "ytick.labelsize": 12.5,
        "legend.fontsize": 14,
        "figure.dpi": 300,
        "savefig.dpi": 300,
        "savefig.bbox": "tight",
        "savefig.pad_inches": 0.05,
        "axes.grid": True,
        "grid.alpha": 0.25,
        "grid.linewidth": 0.5,
        "axes.spines.top": False,
        "axes.spines.right": False,
    }
)


def load_all_runs() -> list[dict[str, str]]:
    rows: list[dict[str, str]] = []
    for root in ROOTS:
        with (root / "all_runs.csv").open() as fh:
            for row in csv.DictReader(fh):
                rows.append(row)
    return rows


def to_float(value: str) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return float("nan")


def mean(values: list[float]) -> float | None:
    clean = [value for value in values if math.isfinite(value)]
    if not clean:
        return None
    return float(np.mean(clean))


def latency_value(row: dict[str, str], percentile: str) -> float:
    if percentile != "p9999":
        return to_float(row.get(f"lat_{percentile}_ms"))
    try:
        with (Path(row["run_dir"]) / "summary.json").open() as fh:
            summary = json.load(fh)
        return float(summary["wrk"]["latency"]["request_ms"]["p9999"])
    except (KeyError, OSError, TypeError, ValueError, json.JSONDecodeError):
        return float("nan")


def plot(rows: list[dict[str, str]], out_pdf: Path, out_png: Path, fixed_epoch: str = "30") -> None:
    fig, axes = plt.subplots(1, 2, figsize=(11.2, 4.4), sharey=False)

    for ax, payload in zip(axes, PAYLOADS):
        rows_p = [row for row in rows if row.get("payload") == payload]
        x = np.arange(len(PERCENTILES))
        width = 0.25

        for idx, cond in enumerate(COND_ORDER):
            subset = [
                row
                for row in rows_p
                if row.get("condition") == cond
                and row.get("interleave") == "no-updates"
                and (cond != "tdx-vordr" or row.get("epoch_sec") == fixed_epoch)
            ]
            means = []
            for col, _label in PERCENTILES:
                vals = [latency_value(row, col) for row in subset]
                means.append(mean(vals) or 0.0)
            ax.bar(
                x + (idx - 1) * width,
                means,
                width=width,
                color=COND_COLORS[cond],
                edgecolor="black",
                linewidth=0.5,
                label=COND_LABELS[cond] if ax is axes[0] else None,
            )

        ax.set_xticks(x)
        ax.set_xticklabels([label for _col, label in PERCENTILES])
        ax.set_title(payload.upper())
        ax.set_ylabel("Request latency (ms)")
        if any(rect.get_height() and rect.get_height() > 0 for rect in ax.patches):
            ax.set_yscale("log")
        ax.set_ylim(*Y_LIMS[payload])
        ax.set_yticks(Y_TICKS[payload])
        ax.yaxis.set_major_formatter(FuncFormatter(lambda value, _pos: f"{value:.2f}" if value < 10 else f"{value:.0f}"))
        ax.grid(axis="y", alpha=0.25, which="both")

    fig.legend(loc="upper center", bbox_to_anchor=(0.5, 1.02), ncol=3, frameon=False)
    fig.suptitle(f"Latency Tail by Condition (no-updates, epoch={fixed_epoch}s)", y=1.08, fontsize=16)
    fig.tight_layout()
    fig.savefig(out_pdf)
    fig.savefig(out_png)
    plt.close(fig)


def main() -> None:
    rows = load_all_runs()
    out_pdf = FIGURES_DIR / "fig2_latency_tail_by_condition.pdf"
    out_png = FIGURES_DIR / "fig2_latency_tail_by_condition.png"
    plot(rows, out_pdf, out_png)
    print(f"wrote {out_pdf}")
    print(f"wrote {out_png}")


if __name__ == "__main__":
    main()
