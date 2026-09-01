#!/usr/bin/env python3
"""Plot validated NGINX throughput under a fixed offered load.

This paper-facing figure intentionally uses only the warm, no-intentional-
updates measurements. Each selected run must contain a complete 300-second
wrk2 measurement with no reported request errors. TDX-Vordr is fixed at a
30-second attestation period.
"""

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
DATA_DIR = HERE / "data"
MATRIX_ROOTS = {
    "1 KB": NGINX_ROOT / "matrix-1kb-vordr-20260805",
    "100 KB": NGINX_ROOT / "matrix-100kb-vordr-20260811",
}
PAYLOAD_KEYS = {"1 KB": "1kb", "100 KB": "100kb"}
OFFERED_LOAD = {"1 KB": 80_000.0, "100 KB": 20_000.0}

CONDITIONS = ["native", "tdx-only", "tdx-vordr"]
CONDITION_LABELS = {
    "native": "Native",
    "tdx-only": "TDX",
    "tdx-vordr": "Vordr",
}
CONDITION_COLORS = {
    "native": "#7f8c8d",
    "tdx-only": "#27ae60",
    "tdx-vordr": "#2980b9",
}

LOG_SIZE = "warm"
INTERLEAVE = "no-updates"
VORDR_EPOCH_SEC = "30"
EXPECTED_DURATION_SEC = 300.0
EXPECTED_REPETITIONS = 3


plt.rcParams.update(
    {
        "font.family": "serif",
        "font.serif": ["Times New Roman", "DejaVu Serif", "serif"],
        "font.size": 12.5,
        "axes.titlesize": 14,
        "axes.labelsize": 13.5,
        "xtick.labelsize": 11.5,
        "ytick.labelsize": 11.5,
        "legend.fontsize": 11.5,
        "figure.dpi": 300,
        "savefig.dpi": 300,
        "savefig.bbox": "tight",
        "savefig.pad_inches": 0.05,
        "axes.grid": True,
        "grid.alpha": 0.25,
        "grid.linewidth": 0.55,
        "axes.spines.top": False,
        "axes.spines.right": False,
    }
)


def load_csv(path: Path) -> list[dict[str, str]]:
    with path.open() as fh:
        return list(csv.DictReader(fh))


def resolve_run_dir(root: Path, row: dict[str, str]) -> Path:
    recorded = Path(row["run_dir"])
    if recorded.exists():
        return recorded
    candidate = root / row["condition"] / recorded.name
    if candidate.exists():
        return candidate
    raise FileNotFoundError(f"cannot resolve run directory: {row['run_dir']}")


def validate_wrk_run(root: Path, row: dict[str, str]) -> tuple[float, float]:
    run_dir = resolve_run_dir(root, row)
    with (run_dir / "wrk.json").open() as fh:
        wrk = json.load(fh)

    duration = float(wrk["duration_sec"])
    if not math.isclose(duration, EXPECTED_DURATION_SEC, abs_tol=0.5):
        raise ValueError(
            f"incomplete wrk2 run {run_dir}: {duration:.3f}s, "
            f"expected {EXPECTED_DURATION_SEC:.0f}s"
        )

    errors = wrk.get("errors", {})
    nonzero_errors = {
        name: int(value) for name, value in errors.items() if int(value) != 0
    }
    if nonzero_errors:
        raise ValueError(f"wrk2 errors in {run_dir}: {nonzero_errors}")

    throughput = float(wrk["request_throughput"])
    target = float(row["rps_target"])
    return throughput, target


def collect_records() -> list[dict[str, object]]:
    records: list[dict[str, object]] = []
    for payload_label, root in MATRIX_ROOTS.items():
        rows = load_csv(root / "all_runs.csv")
        payload_key = PAYLOAD_KEYS[payload_label]
        expected_target = OFFERED_LOAD[payload_label]

        for condition in CONDITIONS:
            subset = [
                row
                for row in rows
                if row.get("payload") == payload_key
                and row.get("condition") == condition
                and row.get("log_size") == LOG_SIZE
                and row.get("interleave") == INTERLEAVE
                and (
                    condition != "tdx-vordr"
                    or row.get("epoch_sec") == VORDR_EPOCH_SEC
                )
            ]
            subset.sort(key=lambda row: int(row["rep"]))
            if len(subset) != EXPECTED_REPETITIONS:
                raise ValueError(
                    f"{payload_label}/{condition}: found {len(subset)} runs, "
                    f"expected {EXPECTED_REPETITIONS}"
                )

            values: list[float] = []
            run_dirs: list[str] = []
            for row in subset:
                value, target = validate_wrk_run(root, row)
                if not math.isclose(target, expected_target):
                    raise ValueError(
                        f"unexpected offered load for {row['run_dir']}: {target}"
                    )
                values.append(value)
                run_dirs.append(str(resolve_run_dir(root, row).relative_to(HERE.parents[4])))

            mean = float(np.mean(values))
            std = float(np.std(values, ddof=1))
            records.append(
                {
                    "payload": payload_label,
                    "condition": condition,
                    "display_condition": CONDITION_LABELS[condition],
                    "offered_load_req_per_s": expected_target,
                    "mean_req_per_s": mean,
                    "std_req_per_s": std,
                    "attained_offered_load_pct": 100.0 * mean / expected_target,
                    "rep_count": len(values),
                    "log_size": LOG_SIZE,
                    "interleave": INTERLEAVE,
                    "epoch_sec": VORDR_EPOCH_SEC if condition == "tdx-vordr" else "",
                    "run_dirs": ";".join(run_dirs),
                }
            )
    return records


def write_values(records: list[dict[str, object]], path: Path) -> None:
    fields = [
        "payload",
        "condition",
        "display_condition",
        "offered_load_req_per_s",
        "mean_req_per_s",
        "std_req_per_s",
        "attained_offered_load_pct",
        "rep_count",
        "log_size",
        "interleave",
        "epoch_sec",
        "run_dirs",
    ]
    with path.open("w", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=fields)
        writer.writeheader()
        writer.writerows(records)


def panel_ylim(records: list[dict[str, object]], target: float) -> tuple[float, float]:
    low = min(float(row["mean_req_per_s"]) - float(row["std_req_per_s"]) for row in records)
    high = max(
        target,
        max(float(row["mean_req_per_s"]) + float(row["std_req_per_s"]) for row in records),
    )
    span = max(high - low, target * 0.0005)
    return low - 0.18 * span, high + 0.20 * span


def plot(records: list[dict[str, object]], pdf_path: Path, png_path: Path) -> None:
    fig, axes = plt.subplots(1, 2, figsize=(9.2, 3.75), sharey=False)
    x = np.arange(len(CONDITIONS))

    for ax, payload_label in zip(axes, MATRIX_ROOTS):
        subset = [row for row in records if row["payload"] == payload_label]
        by_condition = {str(row["condition"]): row for row in subset}
        target = OFFERED_LOAD[payload_label]

        means = [float(by_condition[condition]["mean_req_per_s"]) for condition in CONDITIONS]
        errors = [float(by_condition[condition]["std_req_per_s"]) for condition in CONDITIONS]
        colors = [CONDITION_COLORS[condition] for condition in CONDITIONS]

        ax.axhline(
            target,
            color="#333333",
            linestyle="--",
            linewidth=1.2,
            label="Fixed offered load",
            zorder=1,
        )
        for xpos, mean, error, color in zip(x, means, errors, colors):
            ax.errorbar(
                xpos,
                mean,
                yerr=error,
                fmt="o",
                markersize=8,
                color=color,
                markeredgecolor="black",
                markeredgewidth=0.7,
                ecolor=color,
                elinewidth=1.7,
                capsize=5,
                capthick=1.4,
                zorder=3,
            )
            ax.annotate(
                f"{mean:,.1f}",
                (xpos, mean),
                xytext=(0, -15),
                textcoords="offset points",
                ha="center",
                va="top",
                fontsize=10,
                color="#222222",
            )

        ax.set_ylim(*panel_ylim(subset, target))
        ax.set_xticks(x)
        ax.set_xticklabels([CONDITION_LABELS[condition] for condition in CONDITIONS])
        ax.set_title(f"{payload_label} response")
        ax.set_ylabel("Achieved throughput (req/s)")
        ax.yaxis.set_major_formatter(FuncFormatter(lambda value, _pos: f"{value:,.0f}"))
        ax.grid(axis="x", alpha=0.0)
        ax.text(
            0.02,
            0.05,
            "mean $\\pm$ SD, $n=3$",
            transform=ax.transAxes,
            fontsize=10.5,
            color="#444444",
        )

    handles, labels = axes[0].get_legend_handles_labels()
    fig.legend(
        handles,
        labels,
        loc="upper center",
        bbox_to_anchor=(0.5, 1.03),
        frameon=False,
        ncol=1,
    )
    fig.tight_layout(rect=(0, 0, 1, 0.94), w_pad=2.2)
    fig.savefig(pdf_path)
    fig.savefig(png_path)
    plt.close(fig)


def main() -> None:
    records = collect_records()
    values_path = DATA_DIR / "fig1b_corrected_throughput_values.csv"
    pdf_path = FIGURES_DIR / "fig1b_corrected_throughput.pdf"
    png_path = FIGURES_DIR / "fig1b_corrected_throughput.png"
    write_values(records, values_path)
    plot(records, pdf_path, png_path)
    print(f"wrote {values_path}")
    print(f"wrote {pdf_path}")
    print(f"wrote {png_path}")


if __name__ == "__main__":
    main()
