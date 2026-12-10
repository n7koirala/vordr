#!/usr/bin/env python3
"""Combine validated 1-KB and 100-KB NGINX throughput on a log axis."""

from __future__ import annotations

from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.lines import Line2D
from matplotlib.ticker import FuncFormatter, FixedLocator, NullFormatter
import numpy as np

from make_fig1b_corrected_throughput import (
    CONDITION_LABELS,
    CONDITIONS,
    HERE,
    OFFERED_LOAD,
    collect_records,
)

FIGURES_DIR = HERE / "figures"


PAYLOADS = ["1 KB", "100 KB"]
PAYLOAD_COLORS = {
    "1 KB": "#1f77b4",
    "100 KB": "#c44e52",
}
PAYLOAD_MARKERS = {
    "1 KB": "o",
    "100 KB": "s",
}
PAYLOAD_OFFSETS = {
    "1 KB": -0.13,
    "100 KB": 0.13,
}
TARGET_LINE_STYLES = {
    "1 KB": (0, (6, 3)),
    "100 KB": (0, (2, 2)),
}


plt.rcParams.update(
    {
        "font.family": "serif",
        "font.serif": ["Times New Roman", "DejaVu Serif", "serif"],
        "font.size": 12.5,
        "axes.labelsize": 14,
        "xtick.labelsize": 12.5,
        "ytick.labelsize": 12,
        "legend.fontsize": 11,
        "figure.dpi": 300,
        "savefig.dpi": 300,
        "savefig.bbox": "tight",
        "savefig.pad_inches": 0.05,
        "axes.spines.top": False,
        "axes.spines.right": False,
    }
)


def plot(records: list[dict[str, object]], pdf_path: Path, png_path: Path) -> None:
    fig, ax = plt.subplots(figsize=(7.2, 4.5))
    x = np.arange(len(CONDITIONS), dtype=float)

    for payload in PAYLOADS:
        subset = {
            str(record["condition"]): record
            for record in records
            if record["payload"] == payload
        }
        xpos = x + PAYLOAD_OFFSETS[payload]
        means = [float(subset[condition]["mean_req_per_s"]) for condition in CONDITIONS]
        errors = [float(subset[condition]["std_req_per_s"]) for condition in CONDITIONS]
        color = PAYLOAD_COLORS[payload]

        ax.errorbar(
            xpos,
            means,
            yerr=errors,
            fmt=PAYLOAD_MARKERS[payload],
            linestyle="none",
            markersize=8,
            color=color,
            markeredgecolor="black",
            markeredgewidth=0.7,
            ecolor=color,
            elinewidth=1.7,
            capsize=5,
            capthick=1.4,
            zorder=4,
        )

        target = OFFERED_LOAD[payload]
        ax.axhline(
            target,
            color=color,
            linestyle=TARGET_LINE_STYLES[payload],
            linewidth=1.25,
            alpha=0.8,
            zorder=1,
        )

        label_offset = (0, -14) if payload == "1 KB" else (0, 8)
        label_va = "top" if payload == "1 KB" else "bottom"
        for point_x, mean, error in zip(xpos, means, errors):
            error_text = f"{error:,.2f}" if error < 0.1 else f"{error:,.1f}"
            ax.annotate(
                f"{mean:,.1f}\n$\\pm {error_text}$",
                (point_x, mean),
                xytext=label_offset,
                textcoords="offset points",
                ha="center",
                va=label_va,
                fontsize=9.8,
                linespacing=1.0,
                color=color,
            )

    ax.set_yscale("log")
    ax.set_ylim(16_000, 100_000)
    ax.yaxis.set_major_locator(FixedLocator([20_000, 40_000, 80_000]))
    ax.yaxis.set_major_formatter(FuncFormatter(lambda value, _pos: f"{value:,.0f}"))
    ax.yaxis.set_minor_formatter(NullFormatter())
    ax.set_xticks(x)
    ax.set_xticklabels([CONDITION_LABELS[condition] for condition in CONDITIONS])
    ax.set_ylabel("Achieved throughput (req/s, log scale)")
    ax.set_xlabel("Execution environment")
    ax.grid(axis="y", which="major", color="#d4d8dd", linewidth=0.65, alpha=0.7)
    ax.grid(axis="y", which="minor", alpha=0.0)

    legend_handles = [
        Line2D(
            [0],
            [0],
            color=PAYLOAD_COLORS[payload],
            marker=PAYLOAD_MARKERS[payload],
            linestyle=TARGET_LINE_STYLES[payload],
            markeredgecolor="black",
            markeredgewidth=0.7,
            markersize=8,
            label=f"{payload} ({OFFERED_LOAD[payload]:,.0f} req/s)",
        )
        for payload in PAYLOADS
    ]
    ax.legend(
        handles=legend_handles,
        loc="center",
        bbox_to_anchor=(0.5, 0.65),
        ncol=2,
        frameon=False,
        title="Points: mean $\\pm$ SD ($n=3$); dashed lines: offered load",
        title_fontsize=10.5,
    )

    fig.tight_layout()
    fig.savefig(pdf_path)
    fig.savefig(png_path)
    plt.close(fig)


def main() -> None:
    records = collect_records()
    pdf_path = FIGURES_DIR / "fig1c_corrected_throughput_logscale.pdf"
    png_path = FIGURES_DIR / "fig1c_corrected_throughput_logscale.png"
    plot(records, pdf_path, png_path)
    print(f"wrote {pdf_path}")
    print(f"wrote {png_path}")


if __name__ == "__main__":
    main()
