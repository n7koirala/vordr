#!/usr/bin/env python3
"""Generate the two figures selected for the main paper."""

from __future__ import annotations

import csv
import statistics
import sys
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np


HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

import make_paper_figures as base  # noqa: E402


CONDITIONS = (
    ("native", "Native"),
    ("tdx-only", "TDX-only"),
    ("vordr-sgx", "TDX-Vordr"),
)
METRICS = (
    ("vllm_request_throughput", "Request throughput (req/s)"),
    ("vllm_median_ttft_ms", "Median TTFT (ms)"),
)
OUTPUT_TTFT_METRICS = (
    ("vllm_output_throughput", "Output throughput (tokens/s)"),
    ("vllm_median_ttft_ms", "Median TTFT (ms)"),
)
ROUND_BREAKDOWN_COMPONENTS = (
    ("TLS connect (WEN–CVM)", "tls", "#7f8c8d"),
    ("Req/res. processing (WEN–CVM)", "other", "#bdc3c7"),
    ("IMA extraction (CVM)", "ima", "#f2b134"),
    ("RTMR3 extension (CVM)", "rtmr", "#3caea3"),
    ("vTPM quote (CVM)", "vtpm", "#ed553b"),
    ("TDX quote (CVM)", "tdx", "#20639b"),
    ("Verification (WEN)", "wen", "#228833"),
    ("Checkpoint sealing (WEN)", "seal", "#9b59b6"),
)


def write_csv(rows: list[dict]) -> None:
    path = HERE / "fig1_cross_model_application_overhead_values.csv"
    with path.open("w", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def save(fig, name: str) -> None:
    fig.savefig(HERE / f"{name}.pdf")
    fig.savefig(HERE / f"{name}.png")
    plt.close(fig)


def figure1() -> None:
    rows = []
    fig, axes = plt.subplots(1, 2, figsize=(9.3, 3.9))
    x = np.arange(len(CONDITIONS))
    width = 0.34

    for metric_index, (ax, (metric, ylabel)) in enumerate(zip(axes, METRICS)):
        for model_index, model in enumerate(base.MODELS):
            means = []
            stds = []
            for condition, label in CONDITIONS:
                mean, std, repeats = base.condition_metric(model, condition, metric)
                means.append(mean)
                stds.append(std)
                rows.append(
                    {
                        "model": model,
                        "metric": metric,
                        "condition": condition,
                        "display_label": label,
                        "mean": mean,
                        "std_across_repeats": std,
                        "n_repeats": repeats,
                    }
                )

            positions = x + (model_index - 0.5) * width
            ax.bar(
                positions,
                means,
                width,
                yerr=stds,
                capsize=3,
                color=base.MODEL_COLOR[model],
                edgecolor="white",
                linewidth=0.6,
                label=base.MODEL_LABEL[model],
            )

        ax.set_xticks(x)
        ax.set_xticklabels([label for _, label in CONDITIONS])
        ax.set_ylabel(ylabel)
        ax.xaxis.grid(False)
        base.panel_label(ax, "(a)" if metric_index == 0 else "(b)")

    axes[0].set_ylim(0.02, 0.17)
    ttft_max = max(
        row["mean"] + row["std_across_repeats"]
        for row in rows
        if row["metric"] == "vllm_median_ttft_ms"
    )
    axes[1].set_ylim(0, ttft_max * 1.12)

    handles, labels = axes[0].get_legend_handles_labels()
    fig.legend(
        handles,
        labels,
        frameon=False,
        loc="upper center",
        ncol=2,
        bbox_to_anchor=(0.5, 1.04),
    )
    fig.tight_layout(rect=(0.01, 0, 1, 0.92), w_pad=2.2)
    save(fig, "fig1_cross_model_application_overhead")
    write_csv(rows)


def figure5() -> None:
    original_output = base.HERE
    try:
        base.HERE = HERE
        base.fig5_round_breakdown_t30()
    finally:
        base.HERE = original_output


def output_throughput_figure() -> None:
    rows = []
    fig, ax = plt.subplots(figsize=(5.6, 4.0))
    x = np.arange(len(CONDITIONS))
    width = 0.34

    for model_index, model in enumerate(base.MODELS):
        means = []
        stds = []
        for condition, label in CONDITIONS:
            mean, std, repeats = base.condition_metric(
                model, condition, "vllm_output_throughput"
            )
            means.append(mean)
            stds.append(std)
            rows.append(
                {
                    "model": model,
                    "condition": condition,
                    "display_label": label,
                    "mean_output_tokens_per_sec": mean,
                    "std_across_repeats": std,
                    "n_repeats": repeats,
                }
            )

        positions = x + (model_index - 0.5) * width
        ax.bar(
            positions,
            means,
            width,
            yerr=stds,
            capsize=3,
            color=base.MODEL_COLOR[model],
            edgecolor="white",
            linewidth=0.6,
            label=base.MODEL_LABEL[model],
        )

    ax.set_xticks(x)
    ax.set_xticklabels([label for _, label in CONDITIONS])
    ax.set_ylabel("Output throughput (tokens/s)")
    ax.set_ylim(0, 40)
    ax.xaxis.grid(False)
    handles, labels = ax.get_legend_handles_labels()
    fig.legend(
        handles,
        labels,
        frameon=False,
        loc="upper center",
        ncol=2,
        bbox_to_anchor=(0.5, 1.03),
    )
    fig.tight_layout(rect=(0, 0, 1, 0.91))
    save(fig, "fig_output_throughput_by_condition")

    path = HERE / "fig_output_throughput_by_condition_values.csv"
    with path.open("w", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def output_throughput_ttft_figure() -> None:
    rows = []
    fig, axes = plt.subplots(1, 2, figsize=(9.3, 3.9))
    x = np.arange(len(CONDITIONS))
    width = 0.34

    for metric_index, (ax, (metric, ylabel)) in enumerate(
        zip(axes, OUTPUT_TTFT_METRICS)
    ):
        for model_index, model in enumerate(base.MODELS):
            means = []
            stds = []
            for condition, label in CONDITIONS:
                mean, std, repeats = base.condition_metric(model, condition, metric)
                means.append(mean)
                stds.append(std)
                rows.append(
                    {
                        "model": model,
                        "metric": metric,
                        "condition": condition,
                        "display_label": label,
                        "mean": mean,
                        "std_across_repeats": std,
                        "n_repeats": repeats,
                    }
                )

            positions = x + (model_index - 0.5) * width
            ax.bar(
                positions,
                means,
                width,
                color=base.MODEL_COLOR[model],
                edgecolor="white",
                linewidth=0.6,
                label=base.MODEL_LABEL[model],
            )
            for position, mean in zip(positions, means):
                ax.annotate(
                    f"{mean:.2f}",
                    xy=(position, mean),
                    xytext=(0, 3),
                    textcoords="offset points",
                    ha="center",
                    va="bottom",
                    fontsize=7,
                )

        ax.set_xticks(x)
        ax.set_xticklabels(
            ["TDX" if condition == "tdx-only" else label
             for condition, label in CONDITIONS]
        )
        ax.set_ylabel(ylabel)
        ax.xaxis.grid(False)
        base.panel_label(ax, "(a)" if metric_index == 0 else "(b)")

    axes[0].set_ylim(0, 40)
    ttft_max = max(
        row["mean"] + row["std_across_repeats"]
        for row in rows
        if row["metric"] == "vllm_median_ttft_ms"
    )
    axes[1].set_ylim(0, ttft_max * 1.12)

    handles, labels = axes[0].get_legend_handles_labels()
    fig.legend(
        handles,
        labels,
        frameon=False,
        loc="upper center",
        ncol=2,
        bbox_to_anchor=(0.5, 1.04),
    )
    fig.tight_layout(rect=(0.01, 0, 1, 0.92), w_pad=2.2)
    save(fig, "fig_output_throughput_and_median_ttft")

    path = HERE / "fig_output_throughput_and_median_ttft_values.csv"
    with path.open("w", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)



def _round_breakdown_components(row: dict) -> dict[str, float]:
    components = base.exclusive_components(row)
    tls = base.fnum(row.get("t_tls_connect_ms"), 0.0)
    transport = components.pop("tls_transport")
    components["tls"] = tls
    components["other"] = max(0.0, transport - tls)
    return components


def figure5_by_period() -> None:
    rows_out = []
    values_by_interval = []

    for interval in base.EPOCHS:
        component_cells = {
            key: [] for _, key, _ in ROUND_BREAKDOWN_COMPONENTS
        }
        wall_cells = []

        for model in base.MODELS:
            for repeat in base.REPEATS:
                rounds = [
                    row
                    for row in base.read_csv(
                        base.attestation_path(model, "sgx", interval, repeat)
                    )
                    if row["phase"] == "measurement"
                ]
                if not rounds:
                    raise RuntimeError(
                        f"no recurring rounds for {model}, T={interval}, "
                        f"repeat={repeat}"
                    )
                components = [_round_breakdown_components(row) for row in rounds]
                for _, key, _ in ROUND_BREAKDOWN_COMPONENTS:
                    component_cells[key].append(
                        statistics.mean(item[key] for item in components)
                    )
                wall_cells.append(
                    statistics.mean(item["wall"] for item in components)
                )

        interval_values = {}
        for label, key, _ in ROUND_BREAKDOWN_COMPONENTS:
            mean, std, cells = base.mean_std(component_cells[key])
            interval_values[key] = mean
            rows_out.append(
                {
                    "attestation_period_sec": interval,
                    "component": label,
                    "mean_ms": mean,
                    "std_across_model_repeat_means_ms": std,
                    "n_model_repeat_cells": cells,
                    "aggregation": (
                        "mean recurring rounds per model-repeat, then equal "
                        "mean across 2 models x 3 repeats"
                    ),
                }
            )

        wall_mean, wall_std, cells = base.mean_std(wall_cells)
        interval_values["wall"] = wall_mean
        interval_values["wall_std"] = wall_std
        values_by_interval.append(interval_values)
        rows_out.append(
            {
                "attestation_period_sec": interval,
                "component": "Total recurring round latency",
                "mean_ms": wall_mean,
                "std_across_model_repeat_means_ms": wall_std,
                "n_model_repeat_cells": cells,
                "aggregation": (
                    "mean recurring rounds per model-repeat, then equal "
                    "mean across 2 models x 3 repeats"
                ),
            }
        )

    fig, ax = plt.subplots(figsize=(9.2, 4.8))
    x = np.arange(len(base.EPOCHS))
    bottom = np.zeros(len(base.EPOCHS))

    for label, key, color in ROUND_BREAKDOWN_COMPONENTS:
        values = np.array([cell[key] for cell in values_by_interval])
        ax.bar(
            x,
            values,
            bottom=bottom,
            width=0.62,
            color=color,
            edgecolor="white",
            linewidth=0.6,
            label=label,
        )
        bottom += values

    for xpos, cell in zip(x, values_by_interval):
        ax.annotate(
            f"{cell['wall']:.1f} ms",
            xy=(xpos, cell["wall"]),
            xytext=(0, 5),
            textcoords="offset points",
            ha="center",
            va="bottom",
            fontsize=9.5,
            fontweight="bold",
        )

    ax.set_xticks(x)
    ax.set_xticklabels([str(interval) for interval in base.EPOCHS])
    ax.set_xlabel(r"Attestation period $T$ (s)")
    ax.set_ylabel("Recurring round latency (ms)", fontsize=11.5)
    ax.xaxis.grid(False)
    ax.set_ylim(0, max(cell["wall"] for cell in values_by_interval) * 1.18)
    ax.legend(
        frameon=False,
        loc="upper center",
        bbox_to_anchor=(0.5, -0.18),
        ncol=4,
        fontsize=8.8,
    )
    fig.tight_layout(rect=(0, 0.17, 1, 1))
    save(fig, "fig5_round_breakdown_by_period")

    path = HERE / "fig5_round_breakdown_by_period_values.csv"
    with path.open("w", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows_out[0]))
        writer.writeheader()
        writer.writerows(rows_out)



def figure5_t30_improved() -> None:
    rows_out = []
    labels = []
    values_by_model = []

    for model in base.MODELS:
        component_repeats = {
            key: [] for _, key, _ in ROUND_BREAKDOWN_COMPONENTS
        }
        wall_repeats = []

        for repeat in base.REPEATS:
            rounds = [
                row
                for row in base.read_csv(
                    base.attestation_path(model, "sgx", 30, repeat)
                )
                if row["phase"] == "measurement"
            ]
            if not rounds:
                raise RuntimeError(
                    f"no recurring rounds for {model}, T=30, repeat={repeat}"
                )
            components = [_round_breakdown_components(row) for row in rounds]
            for _, key, _ in ROUND_BREAKDOWN_COMPONENTS:
                component_repeats[key].append(
                    statistics.mean(item[key] for item in components)
                )
            wall_repeats.append(
                statistics.mean(item["wall"] for item in components)
            )

        model_values = {}
        for label, key, _ in ROUND_BREAKDOWN_COMPONENTS:
            mean, std, repeats = base.mean_std(component_repeats[key])
            model_values[key] = mean
            rows_out.append(
                {
                    "model": model,
                    "attestation_period_sec": 30,
                    "component": label,
                    "mean_ms": mean,
                    "std_across_repeats_ms": std,
                    "n_repeats": repeats,
                    "aggregation": "mean recurring rounds, then mean repeats",
                }
            )

        wall_mean, wall_std, repeats = base.mean_std(wall_repeats)
        model_values["wall"] = wall_mean
        model_values["wall_std"] = wall_std
        values_by_model.append(model_values)
        model_label = base.MODEL_LABEL[model]
        if model_label == "Llama 3.1 8B AWQ":
            model_label = "Llama 3.1 8B\nAWQ"
        labels.append(model_label)
        rows_out.append(
            {
                "model": model,
                "attestation_period_sec": 30,
                "component": "Total recurring round latency",
                "mean_ms": wall_mean,
                "std_across_repeats_ms": wall_std,
                "n_repeats": repeats,
                "aggregation": "mean recurring rounds, then mean repeats",
            }
        )

    fig, ax = plt.subplots(figsize=(9.2, 4.5))
    y = np.arange(len(labels))
    left = np.zeros(len(labels))

    for label, key, color in ROUND_BREAKDOWN_COMPONENTS:
        values = np.array([cell[key] for cell in values_by_model])
        ax.barh(
            y,
            values,
            left=left,
            color=color,
            height=0.55,
            edgecolor="white",
            linewidth=0.6,
            label=label,
        )
        left += values

    for ypos, cell, total in zip(y, values_by_model, left):
        ax.annotate(
            f"{cell['wall']:.1f}",
            xy=(total, ypos),
            xytext=(5, 0),
            textcoords="offset points",
            ha="left",
            va="center",
            fontsize=12.5,
        )

    ax.set_yticks(y)
    ax.set_yticklabels(labels)
    ax.invert_yaxis()
    ax.set_xlabel("Incremental attestation latency (ms)")
    ax.yaxis.grid(False)
    ax.set_xlim(0, max(cell["wall"] for cell in values_by_model) * 1.16)
    ax.legend(
        frameon=False,
        loc="upper center",
        bbox_to_anchor=(0.5, -0.18),
        ncol=4,
        fontsize=8.8,
    )
    fig.tight_layout(rect=(0, 0.17, 1, 1))
    save(fig, "fig5_round_breakdown_T30")

    path = HERE / "fig5_round_breakdown_T30_values.csv"
    with path.open("w", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows_out[0]))
        writer.writeheader()
        writer.writerows(rows_out)



def main() -> None:
    figure1()
    figure5_t30_improved()
    output_throughput_figure()
    output_throughput_ttft_figure()
    print(f"wrote main-paper figures to {HERE}")


if __name__ == "__main__":
    main()
