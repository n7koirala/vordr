#!/usr/bin/env python3
"""Build a cross-payload nginx version of Figure 2."""

from __future__ import annotations

import csv
import math
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.lines import Line2D
from matplotlib.ticker import FuncFormatter
import numpy as np


HERE = Path(__file__).resolve().parent.parent
NGINX_ROOT = HERE.parent.parent
FIGURES_DIR = HERE / "figures"
DATA_DIR = HERE / "data"

MATRIX_ROOTS = {
    "1 KB": NGINX_ROOT / "matrix-1kb-vordr-20260805",
    "100 KB": NGINX_ROOT / "matrix-100kb-vordr-20260811",
}
PAYLOAD_KEYS = {
    "1 KB": "1kb",
    "100 KB": "100kb",
}
PAYLOAD_COLORS = {
    "1 KB": "#1f4e79",
    "100 KB": "#a23b2a",
}
PAYLOAD_STYLES = {
    "1 KB": {"marker": "o", "linestyle": "-"},
    "100 KB": {"marker": "s", "linestyle": "--"},
}
PAYLOAD_LABEL_OFFSETS = {
    "1 KB": 10,
    "100 KB": -14,
}

COND_ORDER = ["native", "tdx-only", "tdx-vordr"]
COND_LABELS = {
    "native": "Native",
    "tdx-only": "TDX",
    "tdx-vordr": "TDX + Vordr",
}
PERCENTILES = [
    ("lat_p50_ms", "p50"),
    ("lat_p90_ms", "p90"),
    ("lat_p99_ms", "p99"),
    ("lat_p999_ms", "p99.9"),
]

REF_EPOCH = "30"
LOG_SIZE = "warm"
INTERLEAVE = "no-updates"


plt.rcParams.update(
    {
        "font.family": "serif",
        "font.serif": ["Times New Roman", "DejaVu Serif", "serif"],
        "font.size": 13,
        "axes.titlesize": 14,
        "axes.labelsize": 14,
        "xtick.labelsize": 12.5,
        "ytick.labelsize": 12.5,
        "legend.fontsize": 12,
        "figure.dpi": 300,
        "savefig.dpi": 300,
        "savefig.bbox": "tight",
        "savefig.pad_inches": 0.06,
        "axes.grid": True,
        "grid.alpha": 0.2,
        "grid.linewidth": 0.55,
        "axes.spines.top": False,
        "axes.spines.right": False,
        "lines.linewidth": 2.2,
        "lines.markersize": 8,
    }
)


def load_rows(path: Path) -> list[dict[str, str]]:
    with path.open() as fh:
        return list(csv.DictReader(fh))


def to_float(value: str) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return float("nan")


def mean_std(values: list[float]) -> tuple[float, float]:
    clean = [value for value in values if math.isfinite(value)]
    if not clean:
        return float("nan"), float("nan")
    if len(clean) == 1:
        return clean[0], 0.0
    return float(np.mean(clean)), float(np.std(clean, ddof=1))


def load_all_records() -> list[dict[str, object]]:
    records: list[dict[str, object]] = []
    for payload_label, root in MATRIX_ROOTS.items():
        payload_key = PAYLOAD_KEYS[payload_label]
        rows = load_rows(root / "all_runs.csv")
        for metric, percentile_label in PERCENTILES:
            for condition in COND_ORDER:
                subset = [
                    row
                    for row in rows
                    if row.get("payload") == payload_key
                    and row.get("log_size") == LOG_SIZE
                    and row.get("interleave") == INTERLEAVE
                    and row.get("condition") == condition
                    and (condition != "tdx-vordr" or row.get("epoch_sec") == REF_EPOCH)
                ]
                values = [to_float(row.get(metric)) for row in subset]
                mean_latency, std_latency = mean_std(values)
                records.append(
                    {
                        "payload": payload_label,
                        "payload_key": payload_key,
                        "condition": condition,
                        "display_condition": COND_LABELS[condition],
                        "percentile": percentile_label,
                        "metric": metric,
                        "mean_latency_ms": mean_latency,
                        "std_latency_ms": std_latency,
                        "rep_count": len([value for value in values if math.isfinite(value)]),
                        "log_size": LOG_SIZE,
                        "interleave": INTERLEAVE,
                        "epoch_sec": REF_EPOCH if condition == "tdx-vordr" else "",
                        "run_dirs": ";".join(row.get("run_dir", "") for row in subset),
                    }
                )
    return records


def write_values_csv(records: list[dict[str, object]], path: Path) -> None:
    fields = [
        "payload",
        "payload_key",
        "condition",
        "display_condition",
        "percentile",
        "metric",
        "log_size",
        "interleave",
        "epoch_sec",
        "rep_count",
        "mean_latency_ms",
        "std_latency_ms",
        "run_dirs",
    ]
    with path.open("w", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=fields)
        writer.writeheader()
        for record in records:
            writer.writerow(record)


def panel_ylim(values: list[float]) -> tuple[float, float]:
    clean = [value for value in values if math.isfinite(value) and value > 0.0]
    lo = min(clean)
    hi = max(clean)
    return lo * 0.88, hi * 1.22


def latency_label(value: float) -> str:
    return f"{value:.2f}"


def plot(records: list[dict[str, object]], pdf_path: Path, png_path: Path) -> None:
    x = np.arange(len(COND_ORDER))
    fig, axes = plt.subplots(2, 2, figsize=(10.8, 7.0), sharex=True)

    for ax, (_metric, percentile_label) in zip(axes.flat, PERCENTILES):
        panel_records = [record for record in records if record["percentile"] == percentile_label]
        y_values = [float(record["mean_latency_ms"]) for record in panel_records]
        ax.set_title(percentile_label, pad=8)
        ax.set_xlim(-0.15, len(COND_ORDER) - 0.85)
        ax.set_yscale("log")
        ax.set_ylim(*panel_ylim(y_values))
        ax.yaxis.set_major_formatter(FuncFormatter(lambda value, _pos: f"{value:.2f}" if value < 10 else f"{value:.0f}"))
        ax.grid(axis="y", which="major", color="#d6dbe2", alpha=0.55)
        ax.grid(axis="x", alpha=0.0)

        for payload_label in MATRIX_ROOTS:
            style = PAYLOAD_STYLES[payload_label]
            subset = [
                record
                for record in panel_records
                if record["payload"] == payload_label
            ]
            yvals = [
                float(
                    next(
                        record["mean_latency_ms"]
                        for record in subset
                        if record["condition"] == condition
                    )
                )
                for condition in COND_ORDER
            ]
            ax.plot(
                x,
                yvals,
                color=PAYLOAD_COLORS[payload_label],
                linestyle=style["linestyle"],
                marker=style["marker"],
                markeredgecolor="black",
                markeredgewidth=0.8,
                linewidth=2.3,
                markersize=8,
                zorder=3,
            )
            for xpos, ypos in zip(x, yvals):
                ax.annotate(
                    latency_label(ypos),
                    xy=(xpos, ypos),
                    xytext=(0, PAYLOAD_LABEL_OFFSETS[payload_label]),
                    textcoords="offset points",
                    ha="center",
                    va="center",
                    fontsize=10.8,
                    color=PAYLOAD_COLORS[payload_label],
                )

        ax.set_xticks(x)
        ax.set_xticklabels([COND_LABELS[condition] for condition in COND_ORDER])
        ax.tick_params(axis="x", length=0)

    axes[0, 0].set_ylabel("Latency (ms)")
    axes[1, 0].set_ylabel("Latency (ms)")
    fig.supxlabel("Condition", y=0.06, fontsize=14)

    legend_handles = [
        Line2D(
            [0],
            [0],
            color=PAYLOAD_COLORS[payload_label],
            marker=PAYLOAD_STYLES[payload_label]["marker"],
            linestyle=PAYLOAD_STYLES[payload_label]["linestyle"],
            markeredgecolor="black",
            markeredgewidth=0.8,
            linewidth=2.3,
            markersize=8,
            label=payload_label,
        )
        for payload_label in MATRIX_ROOTS
    ]

    fig.suptitle("Cross-payload NGINX latency tail", fontsize=16.5, y=0.985)
    fig.text(
        0.5,
        0.94,
        "Representative slice: warm no-updates, T=30 s for TDX + Vordr, labels show mean latency (ms)",
        ha="center",
        fontsize=12.2,
    )
    fig.legend(
        handles=legend_handles,
        loc="upper center",
        bbox_to_anchor=(0.5, 0.90),
        ncol=2,
        frameon=False,
        title="Payload",
    )
    fig.tight_layout(rect=[0.02, 0.02, 1.0, 0.86])
    fig.savefig(pdf_path)
    fig.savefig(png_path)
    plt.close(fig)


def main() -> None:
    records = load_all_records()
    values_csv = DATA_DIR / "fig2_cross_payload_latency_tail_values.csv"
    pdf_path = FIGURES_DIR / "fig2_cross_payload_latency_tail.pdf"
    png_path = FIGURES_DIR / "fig2_cross_payload_latency_tail.png"
    write_values_csv(records, values_csv)
    plot(records, pdf_path, png_path)
    print(f"wrote {pdf_path}")
    print(f"wrote {png_path}")
    print(f"wrote {values_csv}")


if __name__ == "__main__":
    main()
