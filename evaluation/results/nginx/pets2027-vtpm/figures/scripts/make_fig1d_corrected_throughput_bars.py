#!/usr/bin/env python3
"""Plot corrected warm-baseline NGINX throughput as grouped bars."""

from __future__ import annotations

from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.lines import Line2D
from matplotlib.patches import Patch
from matplotlib.ticker import FuncFormatter
import numpy as np

from make_fig1b_corrected_throughput import (
    CONDITION_LABELS,
    CONDITIONS,
    HERE,
    LOG_SIZE,
    MATRIX_ROOTS,
    OFFERED_LOAD,
    PAYLOAD_KEYS,
    VORDR_EPOCH_SEC,
    collect_records as collect_no_update_records,
    load_csv,
    panel_ylim as corrected_panel_ylim,
    validate_wrk_run,
)

FIGURES_DIR = HERE / "figures"
DATA_DIR = HERE / "data"


UPDATE_MODES = ["no-updates", "with-updates"]
UPDATE_LABELS = {
    "no-updates": "No updates",
    "with-updates": "With updates",
}
UPDATE_COLORS = {
    "no-updates": "#2ca25f",
    "with-updates": "#3182bd",
}
UPDATE_HATCHES = {
    "no-updates": "",
    "with-updates": "//",
}


plt.rcParams.update(
    {
        "font.family": "serif",
        "font.serif": ["Times New Roman", "DejaVu Serif", "serif"],
        "font.size": 12.5,
        "axes.titlesize": 14,
        "axes.labelsize": 13.5,
        "xtick.labelsize": 11.5,
        "ytick.labelsize": 11.5,
        "legend.fontsize": 11,
        "figure.dpi": 300,
        "savefig.dpi": 300,
        "savefig.bbox": "tight",
        "savefig.pad_inches": 0.05,
        "axes.spines.top": False,
        "axes.spines.right": False,
        "axes.grid": True,
        "grid.alpha": 0.25,
        "grid.linewidth": 0.55,
    }
)


def collect_records() -> list[dict[str, object]]:
    records: list[dict[str, object]] = []
    for payload_label, root in MATRIX_ROOTS.items():
        payload_key = PAYLOAD_KEYS[payload_label]
        target = OFFERED_LOAD[payload_label]
        rows = load_csv(root / "all_runs.csv")

        for update_mode in UPDATE_MODES:
            expected_repetitions = 3 if update_mode == "no-updates" else 1
            for condition in CONDITIONS:
                subset = [
                    row
                    for row in rows
                    if row.get("payload") == payload_key
                    and row.get("condition") == condition
                    and row.get("log_size") == LOG_SIZE
                    and row.get("interleave") == update_mode
                    and (
                        condition != "tdx-vordr"
                        or row.get("epoch_sec") == VORDR_EPOCH_SEC
                    )
                ]
                subset.sort(key=lambda row: int(row["rep"]))
                if len(subset) != expected_repetitions:
                    raise ValueError(
                        f"{payload_label}/{condition}/{update_mode}: found "
                        f"{len(subset)} runs, expected {expected_repetitions}"
                    )

                values: list[float] = []
                run_dirs: list[str] = []
                for row in subset:
                    value, recorded_target = validate_wrk_run(root, row)
                    if recorded_target != target:
                        raise ValueError(
                            f"unexpected target for {row['run_dir']}: "
                            f"{recorded_target}"
                        )
                    values.append(value)
                    run_dirs.append(row["run_dir"])

                records.append(
                    {
                        "payload": payload_label,
                        "condition": condition,
                        "display_condition": CONDITION_LABELS[condition],
                        "update_mode": update_mode,
                        "mean_req_per_s": float(np.mean(values)),
                        "offered_load_req_per_s": target,
                        "rep_count": len(values),
                        "log_size": LOG_SIZE,
                        "epoch_sec": (
                            VORDR_EPOCH_SEC if condition == "tdx-vordr" else ""
                        ),
                        "run_dirs": ";".join(run_dirs),
                    }
                )
    return records


def write_values(records: list[dict[str, object]], path: Path) -> None:
    import csv

    fields = [
        "payload",
        "condition",
        "display_condition",
        "update_mode",
        "mean_req_per_s",
        "offered_load_req_per_s",
        "rep_count",
        "log_size",
        "epoch_sec",
        "run_dirs",
    ]
    with path.open("w", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=fields)
        writer.writeheader()
        writer.writerows(records)


def plot(records: list[dict[str, object]], pdf_path: Path, png_path: Path) -> None:
    fig, axes = plt.subplots(1, 2, figsize=(9.2, 4.0), sharey=False)
    x = np.arange(len(CONDITIONS), dtype=float)
    width = 0.34
    no_update_records = collect_no_update_records()

    for ax, payload_label in zip(axes, MATRIX_ROOTS):
        target = OFFERED_LOAD[payload_label]
        subset = [row for row in records if row["payload"] == payload_label]
        no_update_subset = [
            row for row in no_update_records if row["payload"] == payload_label
        ]

        for mode_index, update_mode in enumerate(UPDATE_MODES):
            mode_rows = {
                str(row["condition"]): row
                for row in subset
                if row["update_mode"] == update_mode
            }
            means = [
                float(mode_rows[condition]["mean_req_per_s"])
                for condition in CONDITIONS
            ]
            positions = x + (mode_index - 0.5) * width
            ax.bar(
                positions,
                means,
                width=width,
                color=UPDATE_COLORS[update_mode],
                edgecolor="black",
                linewidth=0.65,
                hatch=UPDATE_HATCHES[update_mode],
                zorder=3,
            )

        ax.axhline(
            target,
            color="#333333",
            linestyle="--",
            linewidth=1.2,
            zorder=4,
        )
        ax.set_ylim(*corrected_panel_ylim(no_update_subset, target))
        ax.set_xticks(x)
        ax.set_xticklabels([CONDITION_LABELS[condition] for condition in CONDITIONS])
        ax.set_title(f"{payload_label} response")
        ax.set_ylabel("Throughput (req/s)")
        ax.yaxis.set_major_formatter(FuncFormatter(lambda value, _pos: f"{value:,.0f}"))
        ax.grid(axis="x", alpha=0.0)
        ax.plot(
            (-0.012, 0.012),
            (-0.014, 0.014),
            transform=ax.transAxes,
            color="black",
            linewidth=1.0,
            clip_on=False,
        )

    legend_handles = [
        Patch(
            facecolor=UPDATE_COLORS[update_mode],
            edgecolor="black",
            linewidth=0.65,
            hatch=UPDATE_HATCHES[update_mode],
            label=UPDATE_LABELS[update_mode],
        )
        for update_mode in UPDATE_MODES
    ]
    legend_handles.append(
        Line2D(
            [0],
            [0],
            color="#333333",
            linestyle="--",
            linewidth=1.2,
            label="Fixed offered load",
        )
    )
    fig.legend(
        handles=legend_handles,
        loc="upper center",
        bbox_to_anchor=(0.5, 1.03),
        ncol=3,
        frameon=False,
    )
    fig.tight_layout(rect=(0, 0, 1, 0.92), w_pad=2.0)
    fig.savefig(pdf_path)
    fig.savefig(png_path)
    plt.close(fig)


def main() -> None:
    records = collect_records()
    values_path = DATA_DIR / "fig1d_corrected_throughput_bars_values.csv"
    pdf_path = FIGURES_DIR / "fig1d_corrected_throughput_bars.pdf"
    png_path = FIGURES_DIR / "fig1d_corrected_throughput_bars.png"
    write_values(records, values_path)
    plot(records, pdf_path, png_path)
    print(f"wrote {values_path}")
    print(f"wrote {pdf_path}")
    print(f"wrote {png_path}")


if __name__ == "__main__":
    main()
