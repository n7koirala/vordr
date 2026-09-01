#!/usr/bin/env python3
"""Generate the NGINX p99.99 epoch sweep and target-resource table.

The paper-facing outputs use the warm (approximately 100K-entry),
no-intentional-updates runs.  All reported values are means over the three
repetitions in each payload matrix.  Resource samples are restricted to the
300-second wrk2 measurement window and exclude the 30-second warmup.
"""

from __future__ import annotations

import csv
import json
import math
from pathlib import Path
from statistics import mean, stdev

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.lines import Line2D
import numpy as np


HERE = Path(__file__).resolve().parent.parent
NGINX_ROOT = HERE.parent.parent
FIGURES_DIR = HERE / "figures"
DATA_DIR = HERE / "data"
ANALYSIS_DIR = HERE / "analysis"

MATRIX_ROOTS = {
    "1 KB": NGINX_ROOT / "matrix-1kb-vordr-20260805",
    "100 KB": NGINX_ROOT / "matrix-100kb-vordr-20260811",
}
PAYLOAD_KEYS = {"1 KB": "1kb", "100 KB": "100kb"}
PAYLOAD_COLORS = {"1 KB": "#1f4e79", "100 KB": "#a23b2a"}
EPOCHS = [15, 30, 60, 300]
LOG_SIZE = "warm"
INTERLEAVE = "no-updates"
MIB_TO_MB = 1024**2 / 1_000_000


plt.rcParams.update(
    {
        "font.family": "serif",
        "font.serif": ["Times New Roman", "DejaVu Serif", "serif"],
        "font.size": 12.5,
        "axes.titlesize": 13.5,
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
        "grid.linewidth": 0.6,
        "axes.spines.top": False,
        "axes.spines.right": False,
    }
)


def load_csv(path: Path) -> list[dict[str, str]]:
    with path.open(newline="") as fh:
        return list(csv.DictReader(fh))


def finite_stats(values: list[float]) -> tuple[float, float]:
    clean = [value for value in values if math.isfinite(value)]
    if not clean:
        raise ValueError("no finite values")
    return mean(clean), stdev(clean) if len(clean) > 1 else 0.0


def selected_rows(root: Path, condition: str, epoch: int | None = None) -> list[dict[str, str]]:
    payload_key = next(
        PAYLOAD_KEYS[label] for label, matrix_root in MATRIX_ROOTS.items() if matrix_root == root
    )
    rows = [
        row
        for row in load_csv(root / "all_runs.csv")
        if row.get("payload") == payload_key
        and row.get("condition") == condition
        and row.get("log_size") == LOG_SIZE
        and row.get("interleave") == INTERLEAVE
        and (condition != "tdx-vordr" or row.get("epoch_sec") == str(epoch))
    ]
    rows.sort(key=lambda row: int(row["rep"]))
    if len(rows) != 3:
        raise RuntimeError(
            f"expected three runs for {root.name}/{condition}/T={epoch}, found {len(rows)}"
        )
    return rows


def run_summary(row: dict[str, str]) -> dict:
    with (Path(row["run_dir"]) / "summary.json").open() as fh:
        return json.load(fh)


def p9999_records() -> list[dict[str, object]]:
    records: list[dict[str, object]] = []
    for payload, root in MATRIX_ROOTS.items():
        baseline_rows = selected_rows(root, "tdx-only")
        baseline_values = [
            float(run_summary(row)["wrk"]["latency"]["request_ms"]["p9999"])
            for row in baseline_rows
        ]
        baseline_mean, baseline_std = finite_stats(baseline_values)
        records.append(
            {
                "payload": payload,
                "condition": "tdx-only",
                "epoch_sec": "",
                "rep_count": len(baseline_values),
                "mean_p9999_ms": baseline_mean,
                "std_p9999_ms": baseline_std,
                "replicate_values_ms": ";".join(f"{value:.6f}" for value in baseline_values),
                "run_dirs": ";".join(row["run_dir"] for row in baseline_rows),
            }
        )

        for epoch in EPOCHS:
            rows = selected_rows(root, "tdx-vordr", epoch)
            values = [
                float(run_summary(row)["wrk"]["latency"]["request_ms"]["p9999"])
                for row in rows
            ]
            value_mean, value_std = finite_stats(values)
            records.append(
                {
                    "payload": payload,
                    "condition": "tdx-vordr",
                    "epoch_sec": epoch,
                    "rep_count": len(values),
                    "mean_p9999_ms": value_mean,
                    "std_p9999_ms": value_std,
                    "replicate_values_ms": ";".join(f"{value:.6f}" for value in values),
                    "run_dirs": ";".join(row["run_dir"] for row in rows),
                }
            )
    return records


def measurement_samples(row: dict[str, str]) -> list[dict[str, str]]:
    summary = run_summary(row)
    run = summary["run"]
    start = float(run["t0_epoch"]) + float(run["warmup_sec"])
    end = start + float(run["duration_sec"])
    samples = [
        sample
        for sample in load_csv(Path(row["run_dir"]) / "sampler.csv")
        if start <= float(sample["ts_epoch"]) <= end
    ]
    if len(samples) < 2:
        raise RuntimeError(f"too few measurement-window samples in {row['run_dir']}")
    return samples


def resource_records() -> list[dict[str, object]]:
    records: list[dict[str, object]] = []
    for payload, root in MATRIX_ROOTS.items():
        for condition in ("native", "tdx-only", "tdx-vordr"):
            rows = selected_rows(root, condition, 30 if condition == "tdx-vordr" else None)
            memory_means: list[float] = []
            growth_rates: list[float] = []
            for row in rows:
                samples = measurement_samples(row)
                memory_means.append(mean(float(sample["mem_used_mb"]) for sample in samples))
                first, last = samples[0], samples[-1]
                elapsed_min = (float(last["ts_epoch"]) - float(first["ts_epoch"])) / 60.0
                growth_rates.append(
                    (int(last["ima_entry_count"]) - int(first["ima_entry_count"])) / elapsed_min
                )
            memory_mean, memory_std = finite_stats(memory_means)
            growth_mean, growth_std = finite_stats(growth_rates)
            records.append(
                {
                    "payload": payload,
                    "condition": condition,
                    "epoch_sec": 30 if condition == "tdx-vordr" else "",
                    "rep_count": len(rows),
                    "memory_mean_mib": memory_mean,
                    "memory_std_mib": memory_std,
                    "ima_growth_mean_entries_per_min": growth_mean,
                    "ima_growth_std_entries_per_min": growth_std,
                    "memory_replicates_mib": ";".join(f"{value:.6f}" for value in memory_means),
                    "ima_growth_replicates_entries_per_min": ";".join(
                        f"{value:.6f}" for value in growth_rates
                    ),
                    "run_dirs": ";".join(row["run_dir"] for row in rows),
                }
            )
    return records


def write_records(path: Path, records: list[dict[str, object]]) -> None:
    with path.open("w", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=list(records[0]))
        writer.writeheader()
        writer.writerows(records)


def plot_p9999(records: list[dict[str, object]]) -> None:
    x = np.arange(len(EPOCHS))
    fig, axes = plt.subplots(1, 2, figsize=(8.8, 3.45), sharey=True)

    for ax, payload in zip(axes, MATRIX_ROOTS):
        payload_records = [record for record in records if record["payload"] == payload]
        baseline = next(record for record in payload_records if record["condition"] == "tdx-only")
        vordr = sorted(
            (record for record in payload_records if record["condition"] == "tdx-vordr"),
            key=lambda record: int(record["epoch_sec"]),
        )
        means = np.array([float(record["mean_p9999_ms"]) for record in vordr])
        stds = np.array([float(record["std_p9999_ms"]) for record in vordr])
        color = PAYLOAD_COLORS[payload]

        ax.errorbar(
            x,
            means,
            yerr=stds,
            color=color,
            marker="o",
            markeredgecolor="black",
            markeredgewidth=0.7,
            linewidth=2.2,
            markersize=7,
            capsize=3.2,
            zorder=3,
        )
        ax.axhline(
            float(baseline["mean_p9999_ms"]),
            color="#555555",
            linestyle="--",
            linewidth=1.7,
            zorder=2,
        )
        for xpos, value in zip(x, means):
            ax.annotate(
                f"{value:.2f}",
                (xpos, value),
                xytext=(0, 9),
                textcoords="offset points",
                ha="center",
                va="bottom",
                fontsize=9.5,
                color=color,
            )
        ax.text(
            0.02,
            float(baseline["mean_p9999_ms"]) + 0.8,
            f"TDX: {float(baseline['mean_p9999_ms']):.2f}",
            transform=ax.get_yaxis_transform(),
            ha="left",
            va="bottom",
            fontsize=9.3,
            color="#444444",
        )
        ax.set_title(payload)
        ax.set_xticks(x, [str(epoch) for epoch in EPOCHS])
        ax.set_xlabel("Attestation period, $T$ (s)")
        ax.set_xlim(-0.35, len(EPOCHS) - 0.65)
        ax.set_ylim(0, 47)
        ax.grid(axis="x", visible=False)

    axes[0].set_ylabel("p99.99 request latency (ms)")
    handles = [
        Line2D([0], [0], color="#555555", linestyle="--", linewidth=1.7, label="TDX baseline"),
        Line2D(
            [0],
            [0],
            color="#555555",
            marker="o",
            markeredgecolor="black",
            markeredgewidth=0.7,
            linewidth=2.2,
            label="TDX-Vordr (mean $\\pm$ 1 SD)",
        ),
    ]
    fig.legend(handles=handles, loc="upper center", bbox_to_anchor=(0.5, 1.04), ncol=2, frameon=False)
    fig.tight_layout(rect=(0, 0, 1, 0.91), w_pad=1.4)
    fig.savefig(FIGURES_DIR / "fig3_p9999_vs_epoch.pdf")
    fig.savefig(FIGURES_DIR / "fig3_p9999_vs_epoch.png")
    plt.close(fig)


def write_resource_table(records: list[dict[str, object]]) -> None:
    by_key = {(record["payload"], record["condition"]): record for record in records}
    condition_labels = {
        "native": "Native",
        "tdx-only": "TDX",
        "tdx-vordr": "TDX-Vordr",
    }
    lines = [
        r"\begin{table}[t]",
        r"  \centering",
        r"  \footnotesize",
        r"  \setlength{\tabcolsep}{4pt}",
        r"  \begin{tabular}{llrr}",
        r"    \toprule",
        r"    Payload & Condition & System memory (MB) & IMA entries/min \\",
        r"    \midrule",
    ]
    for payload in MATRIX_ROOTS:
        for row_index, condition in enumerate(("native", "tdx-only", "tdx-vordr")):
            record = by_key[(payload, condition)]
            payload_cell = payload if row_index == 0 else ""
            memory_mb = float(record["memory_mean_mib"]) * MIB_TO_MB
            lines.append(
                f"    {payload_cell} & {condition_labels[condition]} "
                f"& {memory_mb:.1f} "
                f"& {float(record['ima_growth_mean_entries_per_min']):.2f} \\\\"
            )
        if payload != list(MATRIX_ROOTS)[-1]:
            lines.append(r"    \addlinespace[1pt]")
    lines.extend(
        [
            r"    \bottomrule",
            r"  \end{tabular}",
            r"  \caption{Target-side resource indicators for the warm, no-intentional-updates NGINX runs at $T=30$~s (means over three 300-s repetitions). The \texttt{vm\_sampler.py} tool sampled \texttt{/proc/meminfo} every 5~s; memory is the measurement-window mean of system-wide $\mathrm{MemTotal}-\mathrm{MemAvailable}$ in decimal MB, not process RSS.}",
            r"  \label{tab:nginx-vordr-resources}",
            r"\end{table}",
        ]
    )
    (ANALYSIS_DIR / "table1_resource_overhead.tex").write_text(
        "\n".join(lines) + "\n"
    )


def main() -> None:
    latency = p9999_records()
    resources = resource_records()
    write_records(DATA_DIR / "fig3_p9999_vs_epoch_values.csv", latency)
    write_records(DATA_DIR / "table1_resource_overhead_values.csv", resources)
    plot_p9999(latency)
    write_resource_table(resources)
    print("Generated fig3_p9999_vs_epoch.{pdf,png}")
    print("Generated fig3_p9999_vs_epoch_values.csv")
    print("Generated table1_resource_overhead.{tex,values.csv}")


if __name__ == "__main__":
    main()
