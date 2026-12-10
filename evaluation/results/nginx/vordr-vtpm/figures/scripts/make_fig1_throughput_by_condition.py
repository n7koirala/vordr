#!/usr/bin/env python3
"""Remake nginx Figure 1 with fixed axis caps and simplified labels."""

from __future__ import annotations

import csv
import math
from collections import defaultdict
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
INTERLEAVES = ["no-updates", "with-updates"]
INTERLEAVE_LABELS = {
    "no-updates": "No updates",
    "with-updates": "With Updates",
}
Y_LIMS = {
    "1kb": (79400.0, 80000.0),
    "100kb": (19850.0, 20000.0),
}
Y_TICKS = {
    "1kb": [79400, 79600, 79800, 80000],
    "100kb": [19850, 19900, 19950, 20000],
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
        "legend.fontsize": 12,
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


def filter_rows(rows: list[dict[str, str]], **filters: str) -> list[dict[str, str]]:
    out: list[dict[str, str]] = []
    for row in rows:
        if all(str(row.get(key)) == str(value) for key, value in filters.items()):
            out.append(row)
    return out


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


def aggregate(rows: list[dict[str, str]], metric: str, **filters: str) -> dict[tuple[str, str], float]:
    grouped: dict[tuple[str, str], list[float]] = defaultdict(list)
    for row in filter_rows(rows, **filters):
        grouped[(row["condition"], row["interleave"])].append(to_float(row.get(metric)))
    out: dict[tuple[str, str], float] = {}
    for key, values in grouped.items():
        m = mean(values)
        if m is not None:
            out[key] = m
    return out


def add_value_labels(ax: plt.Axes, upper: float) -> None:
    margin = (upper - ax.get_ylim()[0]) * 0.02
    for rect in ax.patches:
        height = rect.get_height()
        if height is None or height <= 0:
            continue
        ax.annotate(
            f"{height:.0f}",
            xy=(rect.get_x() + rect.get_width() / 2, min(height, upper - margin)),
            xytext=(0, 3),
            textcoords="offset points",
            ha="center",
            va="bottom",
            fontsize=8.5,
        )


def plot(rows: list[dict[str, str]], out_pdf: Path, out_png: Path, fixed_epoch: str = "30") -> None:
    fig, axes = plt.subplots(1, 2, figsize=(10, 3.8), sharey=False)

    for ax, payload in zip(axes, PAYLOADS):
        rows_p = [row for row in rows if row.get("payload") == payload]
        agg: dict[tuple[str, str], float] = {}
        for cond in COND_ORDER:
            for interleave in INTERLEAVES:
                filters = {"condition": cond, "interleave": interleave}
                if cond == "tdx-vordr":
                    filters["epoch_sec"] = fixed_epoch
                agg.update(aggregate(rows_p, "req_per_s", **filters))

        x = np.arange(len(COND_ORDER))
        width = 0.4
        for idx, interleave in enumerate(INTERLEAVES):
            means = [agg.get((cond, interleave), 0.0) for cond in COND_ORDER]
            offsets = x + (idx - 0.5) * width
            ax.bar(
                offsets,
                means,
                width=width,
                color=[COND_COLORS[cond] for cond in COND_ORDER],
                edgecolor="black",
                linewidth=0.5,
                hatch="" if interleave == "no-updates" else "//",
                label=INTERLEAVE_LABELS[interleave] if ax is axes[0] else None,
            )

        lower, upper = Y_LIMS[payload]
        ax.set_ylim(lower, upper)
        ax.set_yticks(Y_TICKS[payload])
        ax.yaxis.set_major_formatter(FuncFormatter(lambda value, _pos: f"{value:,.0f}"))
        add_value_labels(ax, upper)
        ax.set_xticks(x)
        ax.set_xticklabels([COND_LABELS[cond] for cond in COND_ORDER])
        ax.set_title(payload)
        ax.set_ylabel("Throughput (req/s)")
        ax.grid(axis="y", alpha=0.25)

    handles = [
        plt.Rectangle(
            (0, 0),
            1,
            1,
            facecolor="lightgray",
            hatch="" if interleave == "no-updates" else "//",
            edgecolor="black",
        )
        for interleave in INTERLEAVES
    ]
    fig.legend(
        handles,
        [INTERLEAVE_LABELS[interleave] for interleave in INTERLEAVES],
        loc="upper center",
        bbox_to_anchor=(0.5, 1.02),
        ncol=2,
        frameon=False,
    )
    fig.suptitle(f"Throughput by Condition (epoch={fixed_epoch}s for TDX-Vordr)", y=1.08, fontsize=16)
    fig.tight_layout()
    fig.savefig(out_pdf)
    fig.savefig(out_png)
    plt.close(fig)


def main() -> None:
    rows = load_all_runs()
    out_pdf = FIGURES_DIR / "fig1_throughput_by_condition.pdf"
    out_png = FIGURES_DIR / "fig1_throughput_by_condition.png"
    plot(rows, out_pdf, out_png)
    print(f"wrote {out_pdf}")
    print(f"wrote {out_png}")


if __name__ == "__main__":
    main()
