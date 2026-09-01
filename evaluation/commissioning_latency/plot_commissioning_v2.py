#!/usr/bin/env python3
"""Plot exhaustive Vordr commissioning phases."""

import argparse
import csv
import json
from pathlib import Path
from statistics import fmean

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np


CONDITIONS = ("native", "tdx-only", "tdx-vordr")
LABELS = {
    "native": "Native",
    "tdx-only": "TDX",
    "tdx-vordr": "TDX-Vordr",
}
PHASES = {
    "native": ("cloud_orchestration_ms", "boot_and_access_ms"),
    "tdx-only": ("cloud_orchestration_ms", "boot_and_access_ms"),
    "tdx-vordr": (
        "cloud_orchestration_ms",
        "boot_and_access_ms",
        "guest_security_ms",
        "protocol_dependencies_ms",
        "vtpm_gotpm_ms",
        "agent_bootstrap_ms",
        "wen_first_verification_ms",
    ),
}
PHASE_LABELS = {
    "cloud_orchestration_ms": "VM provisioning",
    "boot_and_access_ms": "Boot and SSH",
    "guest_security_ms": "Guest security",
    "protocol_dependencies_ms": "Vordr dependencies",
    "vtpm_gotpm_ms": "vTPM / gotpm",
    "agent_bootstrap_ms": "Agent bootstrap",
    "wen_first_verification_ms": "WEN verification",
}
COLORS = {
    "cloud_orchestration_ms": "#334E68",
    "boot_and_access_ms": "#9FB3C8",
    "guest_security_ms": "#2F80B7",
    "protocol_dependencies_ms": "#F2A541",
    "vtpm_gotpm_ms": "#9B51E0",
    "agent_bootstrap_ms": "#D64545",
    "wen_first_verification_ms": "#27AE60",
}


def number(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def load_rows(root):
    with (root / "all_samples.csv").open(encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle))
    accepted = []
    for row in rows:
        if row.get("success", "").lower() != "true":
            continue
        converted = dict(row)
        for key, value in row.items():
            parsed = number(value)
            if parsed is not None:
                converted[key] = parsed
        accepted.append(converted)
    return accepted


def mean_for(rows, condition, field):
    values = [
        float(row[field])
        for row in rows
        if row["condition"] == condition and row.get(field) not in (None, "")
    ]
    if not values:
        return 0.0
    return fmean(values)


def plot_phase_bars(rows, summary, output_dir):
    plt.rcParams.update(
        {
            "font.family": "serif",
            "font.size": 14.3,
            "axes.spines.top": False,
            "axes.spines.right": False,
            "axes.grid": True,
            "grid.alpha": 0.22,
            "savefig.bbox": "tight",
        }
    )
    fig, axis = plt.subplots(figsize=(7.3, 4.0))
    x_values = np.arange(len(CONDITIONS))
    bottoms = np.zeros(len(CONDITIONS))
    ordered_phases = []
    for condition in CONDITIONS:
        for phase in PHASES[condition]:
            if phase not in ordered_phases:
                ordered_phases.append(phase)

    figure_values = {"conditions": {}}
    for phase in ordered_phases:
        heights = []
        for index, condition in enumerate(CONDITIONS):
            value = (
                mean_for(rows, condition, phase) / 1000.0
                if phase in PHASES[condition]
                else 0.0
            )
            heights.append(value)
        axis.bar(
            x_values,
            heights,
            bottom=bottoms,
            width=0.62,
            color=COLORS[phase],
            edgecolor="black",
            linewidth=0.35,
            label=PHASE_LABELS[phase],
        )
        bottoms += np.array(heights)

    ci_seconds = np.array(
        [summary[condition]["ci95_ms"] / 1000.0 for condition in CONDITIONS]
    )
    for index, condition in enumerate(CONDITIONS):
        n = int(summary[condition]["n"])
        axis.text(
            index,
            bottoms[index],
            f"{bottoms[index]:.1f}s",
            ha="center",
            va="bottom",
            fontsize=13,
        )
        figure_values["conditions"][condition] = {
            "n": n,
            "mean_total_s": bottoms[index],
            "ci95_s": ci_seconds[index],
            "mean_phases_s": {
                phase: mean_for(rows, condition, phase) / 1000.0
                for phase in PHASES[condition]
            },
        }

    axis.set_xticks(x_values)
    axis.set_xticklabels([LABELS[name] for name in CONDITIONS])
    axis.set_ylabel("Time to ready (s)")
    axis.set_title("CVM commissioning latency")
    axis.legend(
        frameon=False,
        fontsize=11.7,
        loc="upper left",
        bbox_to_anchor=(0.0, 0.96),
        ncol=1,
    )
    axis.set_axisbelow(True)
    axis.margins(y=0.08)
    fig.tight_layout()
    destination = output_dir / "fig_phase_bars.pdf"
    fig.savefig(destination)
    plt.close(fig)
    (output_dir / "fig_phase_bars_values.json").write_text(
        json.dumps(figure_values, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    print(f"[plot] wrote {destination}")


def plot_samples(rows, output_dir):
    data = [
        [
            float(row["total_ms"]) / 1000.0
            for row in rows
            if row["condition"] == condition
        ]
        for condition in CONDITIONS
    ]
    fig, axis = plt.subplots(figsize=(5.8, 3.6))
    axis.boxplot(data, labels=[LABELS[name] for name in CONDITIONS], showmeans=True)
    for index, values in enumerate(data, start=1):
        jitter = np.linspace(-0.05, 0.05, len(values))
        axis.scatter(index + jitter, values, s=22, color="#1F2933", zorder=5)
    axis.set_ylabel("Time to ready (s)")
    axis.set_title("Successful commissioning samples")
    fig.tight_layout()
    destination = output_dir / "fig_total_samples.pdf"
    fig.savefig(destination)
    plt.close(fig)
    print(f"[plot] wrote {destination}")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", required=True, type=Path)
    parser.add_argument("--out-dir", type=Path)
    args = parser.parse_args()
    root = args.root.resolve()
    output_dir = (args.out_dir or root / "figures").resolve()
    output_dir.mkdir(parents=True, exist_ok=True)
    rows = load_rows(root)
    summary = json.loads((root / "summary.json").read_text(encoding="utf-8"))
    missing = [condition for condition in CONDITIONS if condition not in summary]
    if missing:
        raise SystemExit(f"cannot plot; missing successful conditions: {missing}")
    plot_phase_bars(rows, summary, output_dir)
    plot_samples(rows, output_dir)
    if "wen-boot" in summary:
        boot = summary["wen-boot"]
        print(
            "[plot] one-time WEN boot: "
            f"{boot['mean_ms'] / 1000.0:.3f}s "
            f"(95% CI +/- {boot['ci95_ms'] / 1000.0:.3f}s, n={boot['n']})"
        )


if __name__ == "__main__":
    main()
