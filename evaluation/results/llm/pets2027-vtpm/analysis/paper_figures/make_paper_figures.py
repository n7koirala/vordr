#!/usr/bin/env python3
"""Generate the paper-oriented PETS 2027 Vordr LLM figure set.

The script reads only completed campaign artifacts and writes PDF, PNG, and
source-value CSV files beside itself. It deliberately does not reuse the old
phase-breakdown aggregation because t_response_receive_ms encloses the CVM
server phases. Figure 5 derives mutually exclusive components per round.
"""

from __future__ import annotations

import csv
import json
import math
import statistics
from collections import defaultdict
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
from matplotlib.lines import Line2D
from matplotlib.patches import Patch
from matplotlib.ticker import FuncFormatter


HERE = Path(__file__).resolve().parent
ANALYSIS = HERE.parent
ROOT = ANALYSIS.parent

CAMPAIGNS = {
    "phi3-mini": ROOT / "overnight-phi3-20260731T235829Z" / "phi3-mini",
    "llama31-8b": (
        ROOT / "phi3-completed-llama31-20260801T212420Z" / "llama31-8b"
    ),
}
NATIVE_ROOT = ROOT / "native-20260802T175843Z"
NATIVE_BASES = {
    "phi3-mini": NATIVE_ROOT / "phi3-mini",
    "llama31-8b": NATIVE_ROOT / "llama31-8b",
}
MODELS = ("phi3-mini", "llama31-8b")
MODES = ("sgx",)
EPOCHS = (15, 30, 60, 300)
REPEATS = (1, 2, 3)

MODEL_LABEL = {
    "phi3-mini": "Phi-3 Mini",
    "llama31-8b": "Llama 3.1 8B AWQ",
}
MODE_LABEL = {"sgx": "SGX WEN"}

C_NATIVE = "#7f8c8d"
C_TDX = "#269e6a"
C_SGX = "#2869a6"
C_PHI = "#1f4e79"
C_LLAMA = "#a23b2a"
C_RED = "#b23a3a"
C_GOLD = "#d4a017"
C_PURPLE = "#6f4c9b"
C_CYAN = "#3caea3"
INK = "#171717"
MUTED = "#555555"
GRID = "#d9dde2"
SURFACE = "#ffffff"

MODEL_COLOR = {"phi3-mini": C_PHI, "llama31-8b": C_LLAMA}
MODEL_MARKER = {"phi3-mini": "o", "llama31-8b": "s"}
MODE_STYLE = {
    "sgx": dict(color=C_SGX, marker="o", linestyle="-"),
}

plt.rcParams.update(
    {
        "font.family": "serif",
        "font.serif": ["Times New Roman", "DejaVu Serif", "serif"],
        "font.size": 12.5,
        "axes.titlesize": 13.5,
        "axes.labelsize": 13.5,
        "xtick.labelsize": 12,
        "ytick.labelsize": 12,
        "legend.fontsize": 11,
        "figure.dpi": 300,
        "savefig.dpi": 300,
        "savefig.bbox": "tight",
        "savefig.pad_inches": 0.06,
        "axes.grid": True,
        "axes.axisbelow": True,
        "grid.alpha": 0.55,
        "grid.color": GRID,
        "grid.linewidth": 0.55,
        "axes.spines.top": False,
        "axes.spines.right": False,
        "axes.edgecolor": "#9aa0a6",
        "axes.facecolor": SURFACE,
        "figure.facecolor": SURFACE,
        "lines.linewidth": 2.1,
        "lines.markersize": 7,
    }
)


def fnum(value, default=None):
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def mean_std(values):
    xs = [float(value) for value in values if value is not None]
    if not xs:
        return math.nan, math.nan, 0
    return (
        statistics.mean(xs),
        statistics.pstdev(xs) if len(xs) > 1 else 0.0,
        len(xs),
    )


def read_csv(path: Path):
    with path.open(newline="") as handle:
        return list(csv.DictReader(handle))


def read_json(path: Path):
    with path.open() as handle:
        return json.load(handle)


def write_csv(name: str, rows: list[dict], fields: list[str] | None = None):
    path = HERE / f"{name}_values.csv"
    if fields is None:
        fields = list(rows[0].keys()) if rows else []
    with path.open("w", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)
    return path


def save_figure(fig, name: str):
    pdf = HERE / f"{name}.pdf"
    png = HERE / f"{name}.png"
    fig.savefig(pdf)
    fig.savefig(png)
    plt.close(fig)
    print(f"wrote {pdf.name}, {png.name}")


ALL_RUNS = read_csv(ANALYSIS / "all_runs.csv")
ABLATION_RUNS = read_csv(ANALYSIS / "ablation_all_runs.csv")


def primary_rows(model, condition, mode=None, epoch=None):
    rows = []
    for row in ALL_RUNS:
        if row["model"] != model or row["condition"] != condition:
            continue
        if mode is not None and row.get("mode") != mode:
            continue
        if epoch is not None and fnum(row.get("epoch_sec")) != float(epoch):
            continue
        rows.append(row)
    return rows


def metric_values(model, condition, key, mode=None, epoch=None):
    return [fnum(row.get(key)) for row in primary_rows(model, condition, mode, epoch)]


def metric_stat(model, condition, key, mode=None, epoch=None):
    return mean_std(metric_values(model, condition, key, mode, epoch))


def attestation_path(model, mode, epoch, repeat):
    return (
        CAMPAIGNS[model]
        / "tdx-vordr"
        / mode
        / f"T-{epoch}s"
        / f"repeat-{repeat}"
        / "attestations.csv"
    )


def vllm_path(model, condition, repeat, mode=None, epoch=None):
    if condition == "native":
        return NATIVE_BASES[model] / "native" / "T-inf" / f"repeat-{repeat}" / "vllm.json"
    if condition == "tdx-only":
        return CAMPAIGNS[model] / "tdx-only" / "T-inf" / f"repeat-{repeat}" / "vllm.json"
    return (
        CAMPAIGNS[model]
        / "tdx-vordr"
        / str(mode)
        / f"T-{epoch}s"
        / f"repeat-{repeat}"
        / "vllm.json"
    )


def panel_label(ax, label):
    ax.text(
        -0.09,
        1.04,
        label,
        transform=ax.transAxes,
        fontsize=13,
        fontweight="bold",
        va="bottom",
    )


def condition_metric(model, condition, key):
    if condition == "native":
        return metric_stat(model, "native", key)
    if condition == "tdx-only":
        return metric_stat(model, "tdx-only", key)
    if condition == "vordr-sgx":
        return metric_stat(model, "tdx-vordr", key, "sgx", 30)
    raise ValueError(condition)


def fig1_cross_model_application_overhead():
    conditions = ("native", "tdx-only", "vordr-sgx")
    labels = ("Native", "TDX-only", "Vordr\nSGX")
    metrics = (
        ("vllm_output_throughput", "Output throughput (% of Native)"),
        ("vllm_median_ttft_ms", "Median TTFT (% of Native)"),
    )
    rows_out = []
    fig, axes = plt.subplots(1, 2, figsize=(9.3, 3.9))
    x = np.arange(len(conditions))

    for metric_idx, (ax, (key, ylabel)) in enumerate(zip(axes, metrics)):
        for model in MODELS:
            native_mean, _, _ = condition_metric(model, "native", key)
            means = []
            stds = []
            for condition in conditions:
                mean, std, n = condition_metric(model, condition, key)
                normalized = 100.0 * mean / native_mean
                normalized_std = 100.0 * std / native_mean
                means.append(normalized)
                stds.append(normalized_std)
                rows_out.append(
                    {
                        "model": model,
                        "metric": key,
                        "condition": condition,
                        "mean_raw": mean,
                        "std_raw": std,
                        "n_repeats": n,
                        "native_normalized_pct": normalized,
                        "normalized_std_pct": normalized_std,
                    }
                )
            ax.errorbar(
                x,
                means,
                yerr=stds,
                capsize=3,
                color=MODEL_COLOR[model],
                marker=MODEL_MARKER[model],
                label=MODEL_LABEL[model],
            )

        ax.axhline(100, color=C_NATIVE, linestyle=":", linewidth=1.4)
        ax.set_xticks(x)
        ax.set_xticklabels(labels)
        ax.set_ylabel(ylabel)
        ax.xaxis.grid(False)
        values = [
            row["native_normalized_pct"]
            for row in rows_out
            if row["metric"] == key
        ]
        margin = 4 if metric_idx == 0 else 10
        ax.set_ylim(max(0, min(values) - margin), max(values) + margin)
        panel_label(ax, "(a)" if metric_idx == 0 else "(b)")

    axes[0].legend(frameon=False, loc="lower left")
    fig.tight_layout(w_pad=2.2)
    save_figure(fig, "fig1_cross_model_application_overhead")
    write_csv("fig1_cross_model_application_overhead", rows_out)


def fig2_epoch_throughput():
    rows_out = []
    fig, axes = plt.subplots(1, 2, figsize=(9.3, 3.8), sharey=True)
    x = np.arange(len(EPOCHS))

    for idx, (ax, model) in enumerate(zip(axes, MODELS)):
        anchor_mean, anchor_std, anchor_n = metric_stat(
            model, "tdx-only", "vllm_output_throughput"
        )
        anchor_std_pct = 100.0 * anchor_std / anchor_mean
        ax.axhspan(
            100 - anchor_std_pct,
            100 + anchor_std_pct,
            color=C_TDX,
            alpha=0.13,
            linewidth=0,
        )
        ax.axhline(100, color=C_TDX, linestyle=":", linewidth=1.5, label="TDX-only")
        rows_out.append(
            {
                "model": model,
                "mode": "tdx-only",
                "epoch_sec": "",
                "mean_tok_s": anchor_mean,
                "std_tok_s": anchor_std,
                "n_repeats": anchor_n,
                "tdx_normalized_pct": 100.0,
                "normalized_std_pct": anchor_std_pct,
            }
        )

        for mode in MODES:
            means = []
            stds = []
            for epoch in EPOCHS:
                mean, std, n = metric_stat(
                    model,
                    "tdx-vordr",
                    "vllm_output_throughput",
                    mode,
                    epoch,
                )
                norm = 100.0 * mean / anchor_mean
                norm_std = 100.0 * std / anchor_mean
                means.append(norm)
                stds.append(norm_std)
                rows_out.append(
                    {
                        "model": model,
                        "mode": mode,
                        "epoch_sec": epoch,
                        "mean_tok_s": mean,
                        "std_tok_s": std,
                        "n_repeats": n,
                        "tdx_normalized_pct": norm,
                        "normalized_std_pct": norm_std,
                    }
                )
            ax.errorbar(x, means, yerr=stds, capsize=3, label=MODE_LABEL[mode], **MODE_STYLE[mode])

        ax.set_xticks(x)
        ax.set_xticklabels([str(epoch) for epoch in EPOCHS])
        ax.set_xlabel("Attestation epoch T (s)")
        ax.set_title(MODEL_LABEL[model])
        ax.xaxis.grid(False)
        panel_label(ax, "(a)" if idx == 0 else "(b)")

    axes[0].set_ylabel("Output throughput (% of TDX-only)")
    axes[0].set_ylim(98.5, 101.5)
    handles, labels = axes[0].get_legend_handles_labels()
    fig.legend(handles, labels, frameon=False, loc="upper center", ncol=2, bbox_to_anchor=(0.5, 1.04))
    fig.tight_layout(rect=(0.01, 0, 1, 0.92), w_pad=2.2)
    save_figure(fig, "fig2_epoch_throughput")
    write_csv("fig2_epoch_throughput", rows_out)


def fig3_round_latency_by_epoch():
    rows_out = []
    fig, axes = plt.subplots(1, 2, figsize=(9.3, 3.8), sharey=True)
    x = np.arange(len(EPOCHS))

    for idx, (ax, model) in enumerate(zip(axes, MODELS)):
        for mode in MODES:
            means = []
            stds = []
            for epoch in EPOCHS:
                mean, std, n = metric_stat(model, "tdx-vordr", "med_wall_ms", mode, epoch)
                means.append(mean)
                stds.append(std)
                rows_out.append(
                    {
                        "model": model,
                        "mode": mode,
                        "epoch_sec": epoch,
                        "mean_of_run_medians_ms": mean,
                        "std_across_repeats_ms": std,
                        "n_repeats": n,
                    }
                )
            ax.errorbar(x, means, yerr=stds, capsize=3, label=MODE_LABEL[mode], **MODE_STYLE[mode])

        ax.set_xticks(x)
        ax.set_xticklabels([str(epoch) for epoch in EPOCHS])
        ax.set_xlabel("Attestation epoch T (s)")
        ax.set_title(MODEL_LABEL[model])
        ax.xaxis.grid(False)
        panel_label(ax, "(a)" if idx == 0 else "(b)")

    axes[0].set_ylabel("Recurring round latency (ms)")
    axes[0].set_ylim(280, 445)
    handles, labels = axes[0].get_legend_handles_labels()
    fig.legend(handles, labels, frameon=False, loc="upper center", ncol=2, bbox_to_anchor=(0.5, 1.04))
    fig.tight_layout(rect=(0.01, 0, 1, 0.92), w_pad=2.2)
    save_figure(fig, "fig3_round_latency_by_epoch")
    write_csv("fig3_round_latency_by_epoch", rows_out)


def fig4_attestation_duty_cycle():
    rows_out = []
    fig, axes = plt.subplots(1, 2, figsize=(9.3, 3.8), sharey=True)
    x = np.arange(len(EPOCHS))

    for idx, (ax, model) in enumerate(zip(axes, MODELS)):
        for mode in MODES:
            means = []
            stds = []
            for epoch in EPOCHS:
                values = [
                    100.0 * value / (epoch * 1000.0)
                    for value in metric_values(model, "tdx-vordr", "med_wall_ms", mode, epoch)
                    if value is not None
                ]
                mean, std, n = mean_std(values)
                means.append(mean)
                stds.append(std)
                rows_out.append(
                    {
                        "model": model,
                        "mode": mode,
                        "epoch_sec": epoch,
                        "mean_recurring_duty_pct": mean,
                        "std_across_repeats_pct": std,
                        "n_repeats": n,
                    }
                )
            ax.errorbar(x, means, yerr=stds, capsize=3, label=MODE_LABEL[mode], **MODE_STYLE[mode])
            if mode != "sgx":
                continue
            for xpos, value in zip(x, means):
                ax.annotate(f"{value:.2f}%", (xpos, value), xytext=(0, 6), textcoords="offset points", ha="center", fontsize=8.5, color=MODE_STYLE[mode]["color"])

        ax.set_yscale("log")
        ax.set_xticks(x)
        ax.set_xticklabels([str(epoch) for epoch in EPOCHS])
        ax.set_xlabel("Attestation epoch T (s)")
        ax.set_title(MODEL_LABEL[model])
        ax.xaxis.grid(False)
        ax.yaxis.set_major_formatter(FuncFormatter(lambda y, _pos: f"{y:g}%"))
        panel_label(ax, "(a)" if idx == 0 else "(b)")

    axes[0].set_ylabel("Recurring attestation time / epoch")
    axes[0].set_ylim(0.08, 4.0)
    handles, labels = axes[0].get_legend_handles_labels()
    fig.legend(handles, labels, frameon=False, loc="upper center", ncol=2, bbox_to_anchor=(0.5, 1.04))
    fig.tight_layout(rect=(0.01, 0, 1, 0.92), w_pad=2.2)
    save_figure(fig, "fig4_attestation_duty_cycle")
    write_csv("fig4_attestation_duty_cycle", rows_out)


BREAKDOWN_COMPONENTS = (
    ("TLS/transport residual", "tls_transport", "#7f8c8d"),
    ("IMA extraction", "ima", "#f2b134"),
    ("RTMR3 extension", "rtmr", "#3caea3"),
    ("vTPM quote", "vtpm", "#ed553b"),
    ("TDX quote", "tdx", "#20639b"),
    ("WEN verification", "wen", "#6f4c9b"),
    ("Checkpoint sealing", "seal", "#9b59b6"),
)


def exclusive_components(row):
    wall = fnum(row["wall_ms"], 0.0)
    nonce = fnum(row["t_nonce_ms"], 0.0)
    tls = fnum(row["t_tls_connect_ms"], 0.0)
    send = fnum(row["t_request_send_ms"], 0.0)
    response = fnum(row["t_response_receive_ms"], 0.0)
    ima = fnum(row["t_server_ima_extract_ms"], 0.0)
    rtmr = fnum(row["t_server_rtmr_extend_ms"], 0.0)
    vtpm = fnum(row["t_server_vtpm_quote_ms"], 0.0)
    tdx = fnum(row["t_server_tdx_quote_ms"], 0.0)
    dcap = fnum(row["t_wen_dcap_verify_ms"], 0.0)
    runtime = fnum(row["t_wen_runtime_verify_ms"], 0.0)
    seal = fnum(row["t_wen_checkpoint_commit_ms"], 0.0)

    response_residual = response - (ima + rtmr + vtpm + tdx)
    outer_residual = wall - (nonce + tls + send + response + dcap + runtime + seal)
    if response_residual < -0.05 or outer_residual < -0.05:
        raise ValueError(
            f"negative timing residual: response={response_residual}, outer={outer_residual}"
        )
    transport = nonce + tls + send + max(0.0, response_residual) + max(0.0, outer_residual)
    return {
        "tls_transport": transport,
        "ima": ima,
        "rtmr": rtmr,
        "vtpm": vtpm,
        "tdx": tdx,
        "wen": dcap + runtime,
        "seal": seal,
        "wall": wall,
    }


def fig5_round_breakdown_t30():
    rows_out = []
    labels = []
    values_by_cell = []

    for model in MODELS:
        for mode in MODES:
            repeat_components = defaultdict(list)
            for repeat in REPEATS:
                rows = [
                    row
                    for row in read_csv(attestation_path(model, mode, 30, repeat))
                    if row["phase"] == "measurement"
                ]
                components = [exclusive_components(row) for row in rows]
                for _, key, _ in BREAKDOWN_COMPONENTS:
                    repeat_components[key].append(statistics.mean(item[key] for item in components))
                repeat_components["wall"].append(statistics.mean(item["wall"] for item in components))

            cell = {}
            for label, key, _ in BREAKDOWN_COMPONENTS:
                mean, std, n = mean_std(repeat_components[key])
                cell[key] = mean
                rows_out.append(
                    {
                        "model": model,
                        "mode": mode,
                        "component": label,
                        "mean_ms": mean,
                        "std_across_repeats_ms": std,
                        "n_repeats": n,
                        "aggregation": "mean rounds, then mean repeats",
                    }
                )
            wall_mean, wall_std, n = mean_std(repeat_components["wall"])
            cell["wall"] = wall_mean
            cell["wall_std"] = wall_std
            labels.append(f"{MODEL_LABEL[model]}\n{MODE_LABEL[mode]}")
            values_by_cell.append(cell)

    fig, ax = plt.subplots(figsize=(9.2, 4.4))
    y = np.arange(len(labels))
    left = np.zeros(len(labels))
    for label, key, color in BREAKDOWN_COMPONENTS:
        vals = np.array([cell[key] for cell in values_by_cell])
        ax.barh(y, vals, left=left, color=color, edgecolor="white", linewidth=0.6, label=label)
        left += vals
    for ypos, cell in zip(y, values_by_cell):
        ax.text(left[ypos] + 4, ypos, f"{cell['wall']:.0f} ms", va="center", fontsize=10, fontweight="bold")

    ax.set_yticks(y)
    ax.set_yticklabels(labels)
    ax.invert_yaxis()
    ax.set_xlabel("Recurring round latency (ms)")
    ax.yaxis.grid(False)
    ax.legend(frameon=False, loc="upper center", bbox_to_anchor=(0.5, -0.19), ncol=4, fontsize=9.5)
    fig.tight_layout(rect=(0, 0.12, 1, 1))
    save_figure(fig, "fig5_round_breakdown_T30")
    write_csv("fig5_round_breakdown_T30", rows_out)


def fig6_sgx_enclave_tax():
    rows_out = []
    fig, ax = plt.subplots(figsize=(9.0, 4.1))
    x = np.arange(len(EPOCHS))
    width = 0.34

    for model_idx, model in enumerate(MODELS):
        dcap = []
        runtime = []
        seal = []
        for epoch in EPOCHS:
            dcap_mean, _, dcap_n = metric_stat(
                model, "tdx-vordr", "med_wen_dcap_verify_ms", "sgx", epoch
            )
            runtime_mean, _, runtime_n = metric_stat(
                model, "tdx-vordr", "med_wen_runtime_verify_ms", "sgx", epoch
            )
            seal_mean, _, seal_n = metric_stat(
                model, "tdx-vordr", "med_wen_checkpoint_commit_ms", "sgx", epoch
            )
            if len({dcap_n, runtime_n, seal_n}) != 1:
                raise RuntimeError("SGX WEN phase repeat counts do not match")
            dcap.append(dcap_mean)
            runtime.append(runtime_mean)
            seal.append(seal_mean)
            rows_out.append(
                {
                    "model": model,
                    "epoch_sec": epoch,
                    "dcap_verification_ms": dcap_mean,
                    "runtime_verification_ms": runtime_mean,
                    "checkpoint_sealing_ms": seal_mean,
                    "total_sgx_wen_ms": dcap_mean + runtime_mean + seal_mean,
                    "n_repeats": dcap_n,
                }
            )

        xpos = x + (model_idx - 0.5) * width
        color = MODEL_COLOR[model]
        ax.bar(xpos, dcap, width, color=color, edgecolor="white", linewidth=0.5)
        ax.bar(
            xpos,
            runtime,
            width,
            bottom=dcap,
            color=color,
            alpha=0.72,
            hatch="...",
            edgecolor="white",
            linewidth=0.5,
        )
        lower = np.asarray(dcap) + np.asarray(runtime)
        ax.bar(
            xpos,
            seal,
            width,
            bottom=lower,
            color=color,
            alpha=0.48,
            hatch="///",
            edgecolor="white",
            linewidth=0.5,
        )
        for xp, dv, rv, sv in zip(xpos, dcap, runtime, seal):
            total = dv + rv + sv
            ax.text(
                xp,
                total + 0.10,
                f"{total:.2f}",
                ha="center",
                fontsize=9,
                fontweight="bold",
            )

    ax.set_xticks(x)
    ax.set_xticklabels([str(epoch) for epoch in EPOCHS])
    ax.set_xlabel("Attestation epoch T (s)")
    ax.set_ylabel("SGX WEN cost per round (ms)")
    ax.set_ylim(0, 12.5)
    model_legend = [
        Patch(facecolor=MODEL_COLOR[model], label=MODEL_LABEL[model]) for model in MODELS
    ]
    phase_legend = [
        Patch(facecolor="#777777", label="DCAP verification"),
        Patch(
            facecolor="#777777",
            alpha=0.72,
            hatch="...",
            label="Runtime verification",
        ),
        Patch(
            facecolor="#777777",
            alpha=0.48,
            hatch="///",
            label="Checkpoint sealing",
        ),
    ]
    first = ax.legend(
        handles=model_legend,
        frameon=False,
        loc="lower left",
        bbox_to_anchor=(0.0, 1.01),
        ncol=2,
    )
    ax.add_artist(first)
    ax.legend(
        handles=phase_legend,
        frameon=False,
        loc="lower right",
        bbox_to_anchor=(1.0, 1.01),
        ncol=2,
    )
    ax.xaxis.grid(False)
    fig.tight_layout(rect=(0.01, 0, 1, 0.88))
    save_figure(fig, "fig6_sgx_enclave_tax")
    write_csv("fig6_sgx_enclave_tax", rows_out)


def pooled_ttft_ms(model, condition, mode=None, epoch=None):
    values = []
    for repeat in REPEATS:
        doc = read_json(vllm_path(model, condition, repeat, mode, epoch))
        values.extend(float(value) * 1000.0 for value in doc.get("ttfts", []))
    return np.asarray(values, dtype=float)


def fig7_ttft_ecdf_t30():
    conditions = (
        ("native", None, None, "Native", C_NATIVE, "-"),
        ("tdx-only", None, None, "TDX-only", C_TDX, "-"),
        ("tdx-vordr", "sgx", 30, "Vordr SGX", C_SGX, "-"),
    )
    rows_out = []
    fig, axes = plt.subplots(1, 2, figsize=(9.3, 3.9), sharey=True)

    for idx, (ax, model) in enumerate(zip(axes, MODELS)):
        for condition, mode, epoch, label, color, linestyle in conditions:
            values = pooled_ttft_ms(model, condition, mode, epoch)
            ordered = np.sort(values)
            cdf = np.arange(1, len(ordered) + 1) / len(ordered)
            ax.step(ordered, cdf, where="post", color=color, linestyle=linestyle, label=label)
            rows_out.append(
                {
                    "model": model,
                    "condition": label,
                    "epoch_sec": epoch or "",
                    "n_requests": len(values),
                    "p50_ms": np.percentile(values, 50),
                    "p95_ms": np.percentile(values, 95),
                    "p99_ms": np.percentile(values, 99),
                }
            )
        ax.set_xscale("log")
        ax.set_xlabel("Time to first token (ms, log scale)")
        ax.set_title(MODEL_LABEL[model])
        ax.set_ylim(0, 1.01)
        ax.xaxis.grid(True, which="major")
        panel_label(ax, "(a)" if idx == 0 else "(b)")

    axes[0].set_ylabel("Empirical CDF")
    handles, labels = axes[0].get_legend_handles_labels()
    fig.legend(handles, labels, frameon=False, loc="upper center", ncol=3, bbox_to_anchor=(0.5, 1.04))
    fig.tight_layout(rect=(0.01, 0, 1, 0.92), w_pad=2.2)
    save_figure(fig, "fig7_ttft_ecdf_T30")
    write_csv("fig7_ttft_ecdf_T30", rows_out)


def fig8_baseline_full_replay():
    rows_out = []
    fig, axes = plt.subplots(1, 2, figsize=(9.3, 3.9), sharey=True)

    for idx, (ax, model) in enumerate(zip(axes, MODELS)):
        for mode in MODES:
            xs = []
            ys = []
            for epoch in EPOCHS:
                for repeat in REPEATS:
                    baseline = [
                        row
                        for row in read_csv(attestation_path(model, mode, epoch, repeat))
                        if row["phase"] == "baseline"
                    ]
                    if not baseline:
                        continue
                    row = baseline[0]
                    count = fnum(row["ima_total_count"])
                    wall = fnum(row["wall_ms"])
                    xs.append(count / 1000.0)
                    ys.append(wall / 1000.0)
                    rows_out.append(
                        {
                            "model": model,
                            "mode": mode,
                            "epoch_cell_sec": epoch,
                            "repeat": repeat,
                            "ima_entries": int(count),
                            "baseline_wall_ms": wall,
                        }
                    )
            ax.scatter(xs, ys, color=MODE_STYLE[mode]["color"], marker=MODE_STYLE[mode]["marker"], s=48, alpha=0.85, label=MODE_LABEL[mode])
            if len(set(xs)) > 1:
                coeff = np.polyfit(xs, ys, 1)
                fit_x = np.linspace(min(xs), max(xs), 100)
                ax.plot(fit_x, np.polyval(coeff, fit_x), color=MODE_STYLE[mode]["color"], linestyle=MODE_STYLE[mode]["linestyle"], linewidth=1.3, alpha=0.8)
        ax.set_xlabel("IMA entries at baseline (thousands)")
        ax.set_title(MODEL_LABEL[model])
        panel_label(ax, "(a)" if idx == 0 else "(b)")

    axes[0].set_ylabel("Full-replay latency (s)")
    fig.tight_layout(rect=(0.01, 0, 1, 0.98), w_pad=2.4)
    save_figure(fig, "fig8_baseline_full_replay")
    write_csv("fig8_baseline_full_replay", rows_out)


COMBOS = (
    ("cold", "no-updates"),
    ("cold", "with-updates"),
    ("warm", "no-updates"),
    ("warm", "with-updates"),
)
COMBO_LABEL = {
    ("cold", "no-updates"): "cold\nno-updates",
    ("cold", "with-updates"): "cold\nwith-updates",
    ("warm", "no-updates"): "warm\nno-updates",
    ("warm", "with-updates"): "warm\nwith-updates",
}


def ablation_values(model, condition, combo, key):
    log_size, interleave = combo
    return [
        fnum(row.get(key))
        for row in ABLATION_RUNS
        if row["model"] == model
        and row["condition"] == condition
        and row["log_size"] == log_size
        and row["interleave"] == interleave
        and fnum(row.get(key)) is not None
    ]


def fig9_ablation_throughput_ratio():
    rows_out = []
    fig, ax = plt.subplots(figsize=(9.0, 4.2))
    x = np.arange(len(COMBOS))

    for model in MODELS:
        means = []
        stds = []
        for combo in COMBOS:
            tdx_mean, tdx_std, tdx_n = mean_std(
                ablation_values(model, "tdx-only", combo, "vllm_output_throughput")
            )
            vordr_mean, vordr_std, vordr_n = mean_std(
                ablation_values(model, "tdx-vordr", combo, "vllm_output_throughput")
            )
            ratio = 100.0 * vordr_mean / tdx_mean
            ratio_std = ratio * math.sqrt(
                (vordr_std / vordr_mean) ** 2 + (tdx_std / tdx_mean) ** 2
            )
            means.append(ratio)
            stds.append(ratio_std)
            rows_out.append(
                {
                    "model": model,
                    "log_size_label": combo[0],
                    "interleave": combo[1],
                    "tdx_only_mean_tok_s": tdx_mean,
                    "tdx_only_std_tok_s": tdx_std,
                    "tdx_only_n": tdx_n,
                    "vordr_sgx_mean_tok_s": vordr_mean,
                    "vordr_sgx_std_tok_s": vordr_std,
                    "vordr_sgx_n": vordr_n,
                    "vordr_over_tdx_pct": ratio,
                    "propagated_std_pct": ratio_std,
                }
            )
        ax.errorbar(
            x,
            means,
            yerr=stds,
            capsize=3,
            color=MODEL_COLOR[model],
            marker=MODEL_MARKER[model],
            label=MODEL_LABEL[model],
        )

    ax.axhline(100, color=C_TDX, linestyle=":", linewidth=1.5)
    ax.set_xticks(x)
    ax.set_xticklabels([COMBO_LABEL[combo] for combo in COMBOS])
    ax.set_ylabel("Vordr SGX throughput\n(% of matched TDX-only)")
    ax.set_ylim(97.5, 102.0)
    ax.xaxis.grid(False)
    ax.legend(frameon=False, ncol=2, loc="upper center")
    fig.tight_layout(rect=(0.02, 0, 1, 1))
    save_figure(fig, "fig9_ablation_throughput_ratio")
    write_csv("fig9_ablation_throughput_ratio", rows_out)


def fig10_ablation_runtime_cost():
    rows_out = []
    metrics = (
        ("med_wall_ms", "Recurring round latency (ms)"),
        ("med_server_ima_extract_ms", "CVM IMA extraction (ms)"),
    )
    fig, axes = plt.subplots(1, 2, figsize=(9.3, 3.9))
    x = np.arange(len(COMBOS))

    for idx, (ax, (key, ylabel)) in enumerate(zip(axes, metrics)):
        for model in MODELS:
            means = []
            stds = []
            for combo in COMBOS:
                mean, std, n = mean_std(ablation_values(model, "tdx-vordr", combo, key))
                means.append(mean)
                stds.append(std)
                counts = ablation_values(model, "tdx-vordr", combo, "final_ima_total")
                count_mean, _, _ = mean_std(counts)
                rows_out.append(
                    {
                        "model": model,
                        "metric": key,
                        "log_size_label": combo[0],
                        "interleave": combo[1],
                        "mean": mean,
                        "std_across_repeats": std,
                        "n_repeats": n,
                        "mean_final_ima_entries": count_mean,
                    }
                )
            ax.errorbar(x, means, yerr=stds, capsize=3, color=MODEL_COLOR[model], marker=MODEL_MARKER[model], label=MODEL_LABEL[model])
        ax.set_xticks(x)
        ax.set_xticklabels([COMBO_LABEL[combo] for combo in COMBOS])
        ax.set_ylabel(ylabel)
        ax.xaxis.grid(False)
        panel_label(ax, "(a)" if idx == 0 else "(b)")

    handles, labels = axes[0].get_legend_handles_labels()
    fig.legend(handles, labels, frameon=False, loc="upper center", ncol=2, bbox_to_anchor=(0.5, 1.04))
    fig.tight_layout(rect=(0.01, 0, 1, 0.92), w_pad=2.4)
    save_figure(fig, "fig10_ablation_runtime_cost")
    write_csv("fig10_ablation_runtime_cost", rows_out)


def audit_data():
    chart_rows = [
        row
        for row in ALL_RUNS
        if row["condition"] != "tdx-vordr" or row.get("mode") in MODES
    ]
    primary_vordr = [row for row in chart_rows if row["condition"] == "tdx-vordr"]
    all_ok = 0
    measurement_rounds = 0
    stable_fd_cells = 0
    fast_path_true = 0
    negative_residuals = 0

    for model in MODELS:
        for mode in MODES:
            for epoch in EPOCHS:
                for repeat in REPEATS:
                    rows = [
                        row
                        for row in read_csv(attestation_path(model, mode, epoch, repeat))
                        if row["phase"] == "measurement"
                    ]
                    measurement_rounds += len(rows)
                    all_ok += sum(row.get("overall_ok") == "True" for row in rows)
                    generations = {row.get("fd_generation") for row in rows}
                    if len(generations) == 1:
                        stable_fd_cells += 1
                    fast_path_true += sum(row.get("fd_fast_path") == "True" for row in rows)
                    for row in rows:
                        try:
                            exclusive_components(row)
                        except ValueError:
                            negative_residuals += 1

    audit = {
        "primary_rows": len(chart_rows),
        "primary_vordr_cells": len(primary_vordr),
        "measurement_rounds": measurement_rounds,
        "successful_measurement_rounds": all_ok,
        "stable_fd_generation_cells": stable_fd_cells,
        "expected_vordr_cells": len(MODELS) * len(MODES) * len(EPOCHS) * len(REPEATS),
        "count_only_fast_path_rounds": fast_path_true,
        "negative_timing_residual_rounds": negative_residuals,
        "ablation_rows": len(ABLATION_RUNS),
    }
    (HERE / "data_audit.json").write_text(json.dumps(audit, indent=2) + "\n")
    if all_ok != measurement_rounds:
        raise RuntimeError("not all primary measurement rounds passed verification")
    if stable_fd_cells != audit["expected_vordr_cells"]:
        raise RuntimeError("persistent descriptor generation changed within at least one cell")
    if negative_residuals:
        raise RuntimeError("phase-breakdown residuals are negative")
    print(f"wrote data_audit.json ({measurement_rounds} successful measurement rounds)")


def main():
    audit_data()
    fig1_cross_model_application_overhead()
    fig2_epoch_throughput()
    fig3_round_latency_by_epoch()
    fig4_attestation_duty_cycle()
    fig5_round_breakdown_t30()
    fig6_sgx_enclave_tax()
    fig7_ttft_ecdf_t30()
    fig8_baseline_full_replay()
    fig9_ablation_throughput_ratio()
    fig10_ablation_runtime_cost()


if __name__ == "__main__":
    main()
