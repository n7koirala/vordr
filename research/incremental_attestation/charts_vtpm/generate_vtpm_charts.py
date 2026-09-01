#!/usr/bin/env python3
"""Generate Vordr paper figures from the vTPM/RTMR3 benchmarks."""

import argparse
import csv
import os
from collections import defaultdict

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import matplotlib.ticker as mticker
import numpy as np
from matplotlib.colors import LinearSegmentedColormap


N_VALUES = [10000, 50000, 100000, 200000]
DELTA_VALUES = [100, 500, 1000, 5000, 10000, 15000]
ALL_MODES = ["Non-Optimized", "Optimized (Python)", "Optimized (SGX)"]
OPT_MODES = ["Optimized (Python)", "Optimized (SGX)"]
OPT_LABELS = {"Optimized (Python)": "Optim(Python)", "Optimized (SGX)": "Optim(SGX)"}
COLORS = {
    "Non-Optimized": "#c0392b",
    "Optimized (Python)": "#27ae60",
    "Optimized (SGX)": "#2980b9",
}
MARKERS = {
    "Non-Optimized": "s",
    "Optimized (Python)": "^",
    "Optimized (SGX)": "o",
}
BREAKDOWN_COLORS = {
    "IMA sync": "#f28e2b",
    "vTPM quote": "#59a14f",
    "TDX quote": "#76b7b2",
    "RTMR extend": "#edc949",
    "Transport*": "#4e79a7",
    "WEN verify": "#af7aa1",
    "Checkpoint seal": "#e15759",
}

plt.rcParams.update({
    "font.family": "serif",
    "font.serif": ["Times New Roman", "DejaVu Serif", "serif"],
    "font.size": 11,
    "axes.titlesize": 12,
    "axes.labelsize": 11,
    "xtick.labelsize": 10,
    "ytick.labelsize": 10,
    "legend.fontsize": 9,
    "figure.dpi": 300,
    "savefig.dpi": 300,
    "savefig.bbox": "tight",
    "savefig.pad_inches": 0.05,
    "axes.grid": True,
    "grid.alpha": 0.25,
    "grid.linewidth": 0.5,
    "axes.spines.top": False,
    "axes.spines.right": False,
    "lines.linewidth": 1.8,
    "lines.markersize": 6,
})


def truthy(value):
    return str(value).strip().lower() in {"1", "true", "yes", "ok"}


def mean(rows, field):
    return float(np.mean([float(row[field]) for row in rows]))


def load_data(paths, allow_failed=False):
    grouped = defaultdict(list)
    rejected = 0
    for path in paths:
        if not os.path.isfile(path):
            raise FileNotFoundError(path)
        with open(path, newline="", encoding="utf-8") as handle:
            for row in csv.DictReader(handle):
                version = row.get("protocol_version", "").strip()
                if version != "1.2":
                    raise ValueError(
                        f"expected Vordr data, got {version!r} in {path}"
                    )
                mode = row.get("mode", "").strip()
                if mode not in ALL_MODES:
                    raise ValueError(f"unsupported mode {mode!r} in {path}")
                if not truthy(row.get("overall_ok", "")):
                    rejected += 1
                    if not allow_failed:
                        continue
                key = (mode, int(row["baseline_N"]), int(row["delta_n"]))
                grouped[key].append(row)

    data = {mode: {} for mode in ALL_MODES}
    for (mode, n_value, delta), rows in grouped.items():
        data[mode][(n_value, delta)] = {
            "total": mean(rows, "t_total_ms"),
            "total_std": float(np.std([float(r["t_total_ms"]) for r in rows])),
            "connect": mean(rows, "t_connect_ms"),
            "request": mean(rows, "t_request_ms"),
            "response": mean(rows, "t_response_ms"),
            "ima_sync": mean(rows, "t_server_ima_read_ms"),
            "vtpm_quote": mean(rows, "t_vtpm_quote_ms"),
            "tdx_quote": mean(rows, "t_server_quote_ms"),
            "rtmr_extend": mean(rows, "t_rtmr_extend_ms"),
            "runtime_verify": mean(rows, "t_ima_verify_ms"),
            "checkpoint_commit": mean(rows, "t_checkpoint_commit_ms"),
            "quote_verify": mean(rows, "t_quote_verify_ms"),
            "actual_delta": mean(rows, "delta_actual"),
            "wire_entries": mean(rows, "ima_entries_received"),
            "wire_kb": mean(rows, "ima_data_kb"),
            "repeats": len(rows),
        }
    return data, rejected


def validate_matrix(data):
    missing = []
    for mode in ALL_MODES:
        for n_value in N_VALUES:
            for delta in DELTA_VALUES:
                if (n_value, delta) not in data[mode]:
                    missing.append(f"{mode}: N={n_value}, delta={delta}")
    if missing:
        preview = "\n  ".join(missing[:12])
        suffix = "\n  ..." if len(missing) > 12 else ""
        raise ValueError(
            f"incomplete experiment matrix ({len(missing)} missing cells):\n"
            f"  {preview}{suffix}"
        )


def savefig(fig, name, output_dir):
    for extension in ("pdf", "png"):
        fig.savefig(os.path.join(output_dir, f"{name}.{extension}"))
    plt.close(fig)
    print(f"  wrote {name}.pdf and {name}.png")


def latency_formatter(value, _position):
    return f"{value:,.0f}" if value >= 1 else f"{value:.1f}"


def fig1_latency_vs_n(data, output_dir):
    shown_deltas = [100, 1000, 5000, 15000]
    fig, axes = plt.subplots(1, 4, figsize=(7.2, 2.6), sharey=False)
    for axis_index, delta in enumerate(shown_deltas):
        axis = axes[axis_index]
        panel_values = []
        for mode in ALL_MODES:
            values = [data[mode][(n_value, delta)]["total"] for n_value in N_VALUES]
            panel_values.extend(values)
            axis.plot(
                np.array(N_VALUES) / 1000,
                values,
                color=COLORS[mode],
                marker=MARKERS[mode],
                markersize=5,
                linewidth=1.5,
                label=mode,
            )
        delta_label = f"{delta // 1000}K" if delta >= 1000 else str(delta)
        axis.set_title(rf"$\Delta n$ = {delta_label}", fontsize=10)
        if axis_index == 0:
            axis.set_ylabel("Total Latency (ms)")
        axis.set_yscale("log")
        panel_max = max(panel_values)
        axis.set_ylim(top=panel_max * 1.12)
        lower, _upper = axis.get_ylim()
        standard_ticks = [
            tick
            for tick in axis.yaxis.get_majorticklocs()
            if lower <= tick < panel_max * 0.95
        ]
        axis.yaxis.set_major_locator(
            mticker.FixedLocator([*standard_ticks, panel_max])
        )
        axis.yaxis.set_major_formatter(mticker.FuncFormatter(latency_formatter))
    fig.supxlabel("Baseline N (x10^3)", y=0.04)
    handles, labels = axes[0].get_legend_handles_labels()
    fig.legend(
        handles,
        labels,
        loc="lower center",
        ncol=3,
        bbox_to_anchor=(0.5, -0.10),
        frameon=False,
        fontsize=9,
    )
    fig.suptitle("Vordr Attestation Latency vs. IMA Log Size", y=1.02)
    plt.tight_layout(rect=(0, 0.12, 1, 1))
    savefig(fig, "fig1_latency_vs_N", output_dir)


def fig2_latency_vs_delta(data, output_dir):
    fig, axes = plt.subplots(1, 4, figsize=(7.2, 2.6), sharey=False)
    for axis_index, n_value in enumerate(N_VALUES):
        axis = axes[axis_index]
        for mode in ALL_MODES:
            values = [data[mode][(n_value, delta)]["total"] for delta in DELTA_VALUES]
            axis.plot(
                np.array(DELTA_VALUES) / 1000,
                values,
                color=COLORS[mode],
                marker=MARKERS[mode],
                markersize=5,
                linewidth=1.5,
                label=mode,
            )
        axis.set_title(f"N = {n_value // 1000}K", fontsize=10)
        if axis_index == 0:
            axis.set_ylabel("Total Latency (ms)")
        axis.set_yscale("log")
        axis.yaxis.set_major_formatter(mticker.FuncFormatter(latency_formatter))
    fig.supxlabel("Delta n (x10^3)", y=0.04)
    handles, labels = axes[0].get_legend_handles_labels()
    fig.legend(
        handles,
        labels,
        loc="lower center",
        ncol=3,
        bbox_to_anchor=(0.5, -0.10),
        frameon=False,
        fontsize=9,
    )
    fig.suptitle("Vordr Attestation Latency vs. Update Size", y=1.02)
    plt.tight_layout(rect=(0, 0.12, 1, 1))
    savefig(fig, "fig2_latency_vs_delta", output_dir)


def fig3_speedup_heatmap(data, output_dir):
    matrix = np.zeros((len(N_VALUES), len(DELTA_VALUES)))
    for row_index, n_value in enumerate(N_VALUES):
        for column_index, delta in enumerate(DELTA_VALUES):
            baseline = data["Non-Optimized"][(n_value, delta)]["total"]
            optimized = data["Optimized (SGX)"][(n_value, delta)]["total"]
            matrix[row_index, column_index] = baseline / optimized

    figure, axis = plt.subplots(figsize=(4.5, 3.0))
    cmap = LinearSegmentedColormap.from_list(
        "speedup", ["#f7fbff", "#6baed6", "#08519c", "#08306b"]
    )
    maximum = float(np.max(matrix))
    image = axis.imshow(
        matrix,
        cmap=cmap,
        aspect="auto",
        vmin=min(1.0, float(np.min(matrix))),
        vmax=maximum * 1.05,
    )
    axis.set_xticks(range(len(DELTA_VALUES)))
    axis.set_xticklabels(
        [f"{d // 1000}K" if d >= 1000 else str(d) for d in DELTA_VALUES],
        fontsize=9,
    )
    axis.set_yticks(range(len(N_VALUES)))
    axis.set_yticklabels([f"{n // 1000}K" for n in N_VALUES], fontsize=9)
    axis.set_xlabel(r"Update Size $\Delta n$")
    axis.set_ylabel("Baseline N")
    axis.set_title("Optimized (SGX) vs Non-Optimized", fontsize=11)
    threshold = maximum * 0.45
    for row_index in range(len(N_VALUES)):
        for column_index in range(len(DELTA_VALUES)):
            value = matrix[row_index, column_index]
            color = "white" if value > threshold else "black"
            axis.text(
                column_index,
                row_index,
                f"{value:.1f}x",
                ha="center",
                va="center",
                fontsize=9,
                fontweight="bold",
                color=color,
            )
    colorbar = figure.colorbar(image, ax=axis, shrink=0.8, pad=0.02)
    colorbar.set_label("Speedup Factor", fontsize=10)
    plt.tight_layout()
    savefig(figure, "fig3_speedup_heatmap", output_dir)


def fig6_sgx_overhead(data, output_dir):
    figure, (verify_axis, total_axis, overhead_axis) = plt.subplots(
        1, 3, figsize=(7.2, 2.8)
    )

    for mode in OPT_MODES:
        values = []
        for delta in DELTA_VALUES:
            values.append(
                np.mean(
                    [data[mode][(n_value, delta)]["runtime_verify"] for n_value in N_VALUES]
                )
            )
        verify_axis.plot(
            np.array(DELTA_VALUES) / 1000,
            values,
            color=COLORS[mode],
            marker=MARKERS[mode],
            markersize=5,
            linewidth=1.5,
            label=OPT_LABELS[mode],
        )
    verify_axis.set_xlabel("Delta n (x10^3)")
    verify_axis.set_ylabel("Total Latency (ms)")
    verify_axis.set_title("(a) IMA+vTPM verification cost", fontsize=9.5)
    verify_axis.legend(fontsize=7.5)

    shown_n = 200000
    x_positions = np.arange(len(DELTA_VALUES))
    width = 0.35
    for mode_index, mode in enumerate(OPT_MODES):
        values = [data[mode][(shown_n, delta)]["total"] for delta in DELTA_VALUES]
        total_axis.bar(
            x_positions + mode_index * width - width / 2,
            values,
            width,
            label=OPT_LABELS[mode],
            color=COLORS[mode],
            edgecolor="white",
            linewidth=0.5,
        )
    total_axis.set_xticks(x_positions)
    total_axis.set_xticklabels(
        [f"{d // 1000}K" if d >= 1000 else str(d) for d in DELTA_VALUES],
        fontsize=8,
        rotation=30,
        ha="right",
    )
    total_axis.set_xlabel("Delta n")
    total_axis.set_ylabel("Total Latency (ms)")
    total_axis.set_title("(b) End-to-end (N=200K)", fontsize=9.5)
    total_axis.legend(fontsize=7.5)

    n_markers = {10000: "o", 50000: "s", 100000: "^", 200000: "D"}
    for n_value in N_VALUES:
        overheads = []
        for delta in DELTA_VALUES:
            python_ms = data["Optimized (Python)"][(n_value, delta)][
                "runtime_verify"
            ]
            sgx_ms = data["Optimized (SGX)"][(n_value, delta)]["runtime_verify"]
            overheads.append((sgx_ms - python_ms) / python_ms * 100.0)
        overhead_axis.plot(
            np.array(DELTA_VALUES) / 1000,
            overheads,
            marker=n_markers[n_value],
            markersize=4,
            linewidth=1.0,
            label=f"N={n_value // 1000}K",
        )
    overhead_axis.axhline(
        y=0, color="gray", linestyle="--", linewidth=0.8, alpha=0.5
    )
    overhead_axis.set_xlabel("Delta n (x10^3)")
    overhead_axis.set_ylabel("SGX Overhead (%)")
    overhead_axis.set_title("(c) SGX verification overhead", fontsize=9.5)
    overhead_axis.legend(fontsize=7, loc="best")

    plt.tight_layout()
    savefig(figure, "fig6_sgx_overhead", output_dir)


def phase_breakdown(point):
    """Return additive phase costs for one end-to-end SGX measurement.

    The CSV does not expose a socket-only transfer timer. Transport is
    therefore the end-to-end residual after subtracting every directly timed
    server and WEN phase. It includes connection setup, request/response
    transfer, TLS framing, serialization, and untimed scheduling overhead.
    """
    wen_verify = point["quote_verify"] + point["runtime_verify"]
    measured = {
        "IMA sync": point["ima_sync"],
        "vTPM quote": point["vtpm_quote"],
        "TDX quote": point["tdx_quote"],
        "RTMR extend": point["rtmr_extend"],
        "WEN verify": wen_verify,
        "Checkpoint seal": point["checkpoint_commit"],
    }
    transport = max(0.0, point["total"] - sum(measured.values()))
    return {
        "IMA sync": measured["IMA sync"],
        "vTPM quote": measured["vTPM quote"],
        "TDX quote": measured["TDX quote"],
        "RTMR extend": measured["RTMR extend"],
        "Transport*": transport,
        "WEN verify": measured["WEN verify"],
        "Checkpoint seal": measured["Checkpoint seal"],
    }


def fig7_phase_breakdown(data, output_dir):
    """Break down optimized SGX latency at the largest IMA baseline."""
    shown_n = 200000
    breakdowns = [
        phase_breakdown(data["Optimized (SGX)"][(shown_n, delta)])
        for delta in DELTA_VALUES
    ]
    x_positions = np.arange(len(DELTA_VALUES))
    labels = [f"{d // 1000}K" if d >= 1000 else str(d) for d in DELTA_VALUES]

    figure, (stack_axis, detail_axis) = plt.subplots(
        1,
        2,
        figsize=(7.2, 3.25),
        gridspec_kw={"width_ratios": [1.55, 1.0]},
    )

    bottoms = np.zeros(len(DELTA_VALUES))
    for component in BREAKDOWN_COLORS:
        values = np.array([item[component] for item in breakdowns])
        stack_axis.bar(
            x_positions,
            values,
            0.68,
            bottom=bottoms,
            color=BREAKDOWN_COLORS[component],
            edgecolor="white",
            linewidth=0.45,
            label=component,
        )
        bottoms += values
    stack_axis.set_xticks(x_positions)
    stack_axis.set_xticklabels(labels, fontsize=9)
    stack_axis.set_xlabel("Update size Delta n")
    stack_axis.set_ylabel("End-to-end latency (ms)")
    stack_axis.set_title("(a) Optimized SGX at N=200K", fontsize=10)
    stack_axis.yaxis.set_major_formatter(mticker.FuncFormatter(latency_formatter))

    detail_components = [
        "IMA sync",
        "vTPM quote",
        "TDX quote",
        "RTMR extend",
        "WEN verify",
        "Checkpoint seal",
    ]
    for component in detail_components:
        detail_axis.plot(
            np.array(DELTA_VALUES) / 1000,
            [item[component] for item in breakdowns],
            marker="o",
            markersize=4,
            linewidth=1.35,
            color=BREAKDOWN_COLORS[component],
            label=component,
        )
    detail_axis.set_xlabel("Delta n (x10^3)")
    detail_axis.set_ylabel("Component latency (ms)")
    detail_axis.set_yscale("log")
    detail_axis.set_title("(b) Measured protocol phases", fontsize=10)
    detail_axis.yaxis.set_major_formatter(mticker.FuncFormatter(latency_formatter))

    handles, legend_labels = stack_axis.get_legend_handles_labels()
    figure.legend(
        handles,
        legend_labels,
        loc="lower center",
        ncol=4,
        bbox_to_anchor=(0.5, -0.09),
        frameon=False,
        fontsize=7.7,
    )
    figure.text(
        0.5,
        -0.13,
        "*Transport is the response-path residual and includes network, TLS, "
        "serialization, and untimed scheduling.",
        ha="center",
        fontsize=7.2,
    )
    plt.tight_layout(rect=(0, 0.09, 1, 1))
    savefig(figure, "fig7_protocol_phase_breakdown", output_dir)



def parse_args():
    parser = argparse.ArgumentParser(
        description="Generate Vordr paper figures and phase breakdown"
    )
    parser.add_argument("--non-optimized", required=True)
    parser.add_argument("--optimized-python", required=True)
    parser.add_argument("--optimized-sgx", required=True)
    parser.add_argument("--output-dir", required=True)
    parser.add_argument(
        "--allow-failed",
        action="store_true",
        help="Include rows whose overall protocol verdict is false",
    )
    return parser.parse_args()


def main():
    args = parse_args()
    os.makedirs(args.output_dir, exist_ok=True)
    data, rejected = load_data(
        [args.non_optimized, args.optimized_python, args.optimized_sgx],
        allow_failed=args.allow_failed,
    )
    validate_matrix(data)
    print("Generating Vordr paper figures")
    print(f"  rejected failed rows: {rejected}")
    fig1_latency_vs_n(data, args.output_dir)
    fig2_latency_vs_delta(data, args.output_dir)
    fig3_speedup_heatmap(data, args.output_dir)
    fig6_sgx_overhead(data, args.output_dir)
    fig7_phase_breakdown(data, args.output_dir)
    print("Figure 6 compares the same composed verifier in Python and Gramine SGX.")
    print("Panel (a)/(c) use runtime_verify_ms; panel (b) uses end-to-end latency.")
    print("Figure 7 uses measured phases; transport is the end-to-end residual.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
