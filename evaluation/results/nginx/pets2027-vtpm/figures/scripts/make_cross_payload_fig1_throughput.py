#!/usr/bin/env python3
"""Build a cross-payload nginx version of Figure 1."""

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
    "1 KB": 11,
    "100 KB": -15,
}

COND_ORDER = ["native", "tdx-only", "tdx-vordr"]
COND_LABELS = {
    "native": "Native",
    "tdx-only": "TDX",
    "tdx-vordr": "TDX + Vordr",
}
INTERLEAVES = ["no-updates", "with-updates"]
INTERLEAVE_LABELS = {
    "no-updates": "No-updates",
    "with-updates": "With updates",
}

REF_EPOCH = "30"
LOG_SIZE = "warm"


plt.rcParams.update(
    {
        "font.family": "serif",
        "font.serif": ["Times New Roman", "DejaVu Serif", "serif"],
        "font.size": 13.5,
        "axes.titlesize": 14.5,
        "axes.labelsize": 15,
        "xtick.labelsize": 13.5,
        "ytick.labelsize": 13.5,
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
        for interleave in INTERLEAVES:
            native_rows = [
                row
                for row in rows
                if row.get("payload") == payload_key
                and row.get("log_size") == LOG_SIZE
                and row.get("interleave") == interleave
                and row.get("condition") == "native"
            ]
            native_mean, _ = mean_std([to_float(row.get("req_per_s")) for row in native_rows])
            for condition in COND_ORDER:
                subset = [
                    row
                    for row in rows
                    if row.get("payload") == payload_key
                    and row.get("log_size") == LOG_SIZE
                    and row.get("interleave") == interleave
                    and row.get("condition") == condition
                    and (condition != "tdx-vordr" or row.get("epoch_sec") == REF_EPOCH)
                ]
                values = [to_float(row.get("req_per_s")) for row in subset]
                mean_req, std_req = mean_std(values)
                retained = 100.0 * mean_req / native_mean if native_mean > 0.0 else float("nan")
                retained_std = 100.0 * std_req / native_mean if native_mean > 0.0 else float("nan")
                records.append(
                    {
                        "payload": payload_label,
                        "payload_key": payload_key,
                        "interleave": interleave,
                        "condition": condition,
                        "display_condition": COND_LABELS[condition],
                        "mean_req_per_s": mean_req,
                        "std_req_per_s": std_req,
                        "mean_retained_pct_vs_native": retained,
                        "std_retained_pct_vs_native": retained_std,
                        "rep_count": len([value for value in values if math.isfinite(value)]),
                        "log_size": LOG_SIZE,
                        "epoch_sec": REF_EPOCH if condition == "tdx-vordr" else "",
                        "run_dirs": ";".join(row.get("run_dir", "") for row in subset),
                    }
                )
    return records


def write_values_csv(records: list[dict[str, object]], path: Path) -> None:
    fields = [
        "payload",
        "payload_key",
        "interleave",
        "condition",
        "display_condition",
        "log_size",
        "epoch_sec",
        "rep_count",
        "mean_req_per_s",
        "std_req_per_s",
        "mean_retained_pct_vs_native",
        "std_retained_pct_vs_native",
        "run_dirs",
    ]
    with path.open("w", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=fields)
        writer.writeheader()
        for record in records:
            writer.writerow(record)


def req_label(value: float) -> str:
    if value >= 1000.0:
        return f"{value / 1000.0:.2f}k"
    return f"{value:.1f}"


def compute_ylim(records: list[dict[str, object]]) -> tuple[float, float]:
    values = [
        float(record["mean_retained_pct_vs_native"])
        for record in records
        if math.isfinite(float(record["mean_retained_pct_vs_native"]))
    ]
    lo = min(values)
    hi = max(values)
    pad = max(0.02, (hi - lo) * 0.45)
    return lo - pad, hi + pad


def plot(records: list[dict[str, object]], pdf_path: Path, png_path: Path) -> None:
    x = np.arange(len(COND_ORDER))
    ylim = compute_ylim(records)
    fig, axes = plt.subplots(1, 2, figsize=(10.3, 4.8), sharex=True, sharey=True)

    for ax, interleave in zip(axes, INTERLEAVES):
        ax.axhline(100.0, color="#444444", linewidth=1.0, linestyle="--", zorder=1)
        ax.set_title(INTERLEAVE_LABELS[interleave], pad=8)
        ax.set_xlim(-0.2, len(COND_ORDER) - 0.8)
        ax.set_ylim(*ylim)
        ax.yaxis.set_major_formatter(FuncFormatter(lambda value, _pos: f"{value:.2f}"))
        ax.grid(axis="y", color="#d6dbe2", alpha=0.55)
        ax.grid(axis="x", alpha=0.0)

        for payload_label in MATRIX_ROOTS:
            style = PAYLOAD_STYLES[payload_label]
            subset = [
                record
                for record in records
                if record["payload"] == payload_label and record["interleave"] == interleave
            ]
            yvals = [
                float(
                    next(
                        record["mean_retained_pct_vs_native"]
                        for record in subset
                        if record["condition"] == condition
                    )
                )
                for condition in COND_ORDER
            ]
            raw_reqs = [
                float(
                    next(
                        record["mean_req_per_s"]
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
            for xpos, ypos, req in zip(x, yvals, raw_reqs):
                ax.annotate(
                    req_label(req),
                    xy=(xpos, ypos),
                    xytext=(0, PAYLOAD_LABEL_OFFSETS[payload_label]),
                    textcoords="offset points",
                    ha="center",
                    va="center",
                    fontsize=11.5,
                    color=PAYLOAD_COLORS[payload_label],
                )

        ax.set_xticks(x)
        ax.set_xticklabels([COND_LABELS[condition] for condition in COND_ORDER])
        ax.tick_params(axis="x", length=0)

    axes[0].set_ylabel("Retained throughput (%)")
    fig.supxlabel("Condition", y=0.08, fontsize=14)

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

    fig.suptitle("Cross-payload NGINX throughput retention", fontsize=16.5, y=0.985)
    fig.text(
        0.5,
        0.93,
        "Representative slice: warm IMA baseline, T=30 s for TDX + Vordr, labels show mean req/s",
        ha="center",
        fontsize=12.2,
    )
    fig.legend(
        handles=legend_handles,
        loc="upper center",
        bbox_to_anchor=(0.5, 0.885),
        ncol=2,
        frameon=False,
        title="Payload",
    )
    fig.tight_layout(rect=[0.02, 0.02, 1.0, 0.84])
    fig.savefig(pdf_path)
    fig.savefig(png_path)
    plt.close(fig)


def main() -> None:
    records = load_all_records()
    values_csv = DATA_DIR / "fig1_cross_payload_throughput_values.csv"
    pdf_path = FIGURES_DIR / "fig1_cross_payload_throughput.pdf"
    png_path = FIGURES_DIR / "fig1_cross_payload_throughput.png"
    write_values_csv(records, values_csv)
    plot(records, pdf_path, png_path)
    print(f"wrote {pdf_path}")
    print(f"wrote {png_path}")
    print(f"wrote {values_csv}")


if __name__ == "__main__":
    main()
