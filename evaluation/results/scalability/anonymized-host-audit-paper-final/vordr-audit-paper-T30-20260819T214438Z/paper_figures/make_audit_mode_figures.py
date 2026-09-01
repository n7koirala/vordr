#!/usr/bin/env python3
"""Validate and plot the Vordr Mode 2/Mode 3 audit benchmark."""

from __future__ import annotations

import base64
import csv
import math
from pathlib import Path

import matplotlib.pyplot as plt
import numpy as np
from matplotlib.lines import Line2D
from matplotlib.patches import Patch


OUT_DIR = Path(__file__).resolve().parent
RUN_DIR = OUT_DIR.parent
MIB = 2**20
KIB = 2**10

MODES = ("ima-audit", "full-audit")
MODE_LABELS = {
    "ima-audit": "IMA-Audit RA (Mode 2)",
    "full-audit": "Full-Audit RA (Mode 3)",
}
MODE_SHORT = {"ima-audit": "Mode 2", "full-audit": "Mode 3"}
MODE_COLORS = {"ima-audit": "#2f6f3e", "full-audit": "#d97706"}
N_COLORS = {34000: "#2b6cb0", 50000: "#2f6f3e", 100000: "#d97706"}
N_LABELS = {34000: "34K", 50000: "50K", 100000: "100K"}
USERS = (1, 2, 4, 8, 16)

COMPONENT_COLORS = {
    "runtime": "#2b6cb0",
    "command": "#7656a6",
    "quote": "#a33a32",
    "envelope": "#aeb6c2",
}


def setup_style() -> None:
    plt.rcParams.update(
        {
            "font.family": "DejaVu Serif",
            "font.size": 10.5,
            "axes.labelsize": 11.5,
            "axes.titlesize": 11.5,
            "axes.spines.top": False,
            "axes.spines.right": False,
            "axes.linewidth": 0.9,
            "xtick.labelsize": 9.8,
            "ytick.labelsize": 9.8,
            "legend.fontsize": 9.0,
            "pdf.fonttype": 42,
            "ps.fonttype": 42,
        }
    )


def f(row: dict[str, str], key: str) -> float:
    value = row.get(key, "")
    return float(value) if value else 0.0


def i(row: dict[str, str], key: str) -> int:
    return int(round(f(row, key)))


def b64_wire_size(raw_bytes: float) -> int:
    return len(base64.b64encode(b"\0" * int(round(raw_bytes))))


def save(fig: plt.Figure, stem: str) -> None:
    fig.savefig(OUT_DIR / f"{stem}.pdf", bbox_inches="tight")
    fig.savefig(OUT_DIR / f"{stem}.png", dpi=240, bbox_inches="tight")
    plt.close(fig)


def write_csv(name: str, rows: list[dict[str, object]]) -> None:
    if not rows:
        return
    with (OUT_DIR / name).open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def load_and_validate() -> list[dict[str, object]]:
    rows: list[dict[str, object]] = []
    problems: list[str] = []
    for nominal_n in N_LABELS:
        for mode in MODES:
            path = RUN_DIR / f"{mode}-N{nominal_n}" / "vordr_single_wen_summary.csv"
            if not path.is_file():
                problems.append(f"missing {path}")
                continue
            with path.open("r", encoding="utf-8", newline="") as handle:
                source_rows = list(csv.DictReader(handle))
            seen_users = {i(row, "users") for row in source_rows}
            if seen_users != set(USERS):
                problems.append(
                    f"{path}: users={sorted(seen_users)}, expected={list(USERS)}"
                )
            for line, row in enumerate(source_rows, start=2):
                prefix = f"{path.name}:{line}"
                checks = {
                    "mode": row.get("evidence_mode") == mode,
                    "failed": i(row, "failed") == 0,
                    "error_rate": f(row, "error_rate_pct") == 0,
                    "tdx": row.get("tdx_verdict") == "TRUSTED",
                    "runtime": row.get("tdx_runtime_verdict") == "CLEAN",
                    "transport": row.get("transport") == "tls",
                    "sgx": row.get("server_runtime") == "gramine-sgx",
                    "proof": row.get("response_auth") == "ed25519",
                    "proof_verified": row.get("verify_proof") == "True",
                    "proof_origin": row.get("proof_key_origin") == "sgx-mrsigner-derived",
                    "repeat": i(row, "repeat") == 1,
                    "command_entries": i(row, "mean_command_log_entries") == 2000,
                    "payload": f(row, "mean_response_payload_bytes") > 0,
                    "runtime_evidence": f(row, "mean_runtime_evidence_bytes") > 0,
                    "ima": f(row, "mean_ima_log_bytes") > 0,
                    "nofile": i(row, "nofile_soft_limit") >= 65536,
                }
                raw_quote = f(row, "mean_raw_quote_bytes")
                checks["quote_policy"] = (
                    raw_quote == 0 if mode == "ima-audit" else raw_quote > 0
                )
                for name, ok in checks.items():
                    if not ok:
                        problems.append(f"{prefix}: failed {name}")
                converted: dict[str, object] = dict(row)
                converted["nominal_n"] = nominal_n
                converted["mode"] = mode
                rows.append(converted)
    if problems:
        raise ValueError("invalid audit dataset:\n  " + "\n  ".join(problems[:40]))
    if len(rows) != len(N_LABELS) * len(MODES) * len(USERS):
        raise ValueError(f"expected 30 rows, found {len(rows)}")
    return rows


def selected_rows(rows: list[dict[str, object]]) -> list[dict[str, object]]:
    """Use the highest-throughput row in each mode/N series."""
    selected = []
    for nominal_n in N_LABELS:
        for mode in MODES:
            group = [
                row
                for row in rows
                if row["nominal_n"] == nominal_n and row["mode"] == mode
            ]
            selected.append(max(group, key=lambda row: f(row, "throughput_rps")))
    return selected


def plot_response_composition(selected: list[dict[str, object]]) -> None:
    labels: list[str] = []
    runtime: list[float] = []
    command: list[float] = []
    quote: list[float] = []
    envelope: list[float] = []
    values: list[dict[str, object]] = []

    for row in selected:
        mode = str(row["mode"])
        nominal_n = int(row["nominal_n"])
        total_b = f(row, "mean_response_payload_bytes")
        runtime_b = f(row, "mean_runtime_evidence_bytes")
        command_b = b64_wire_size(f(row, "mean_command_log_bytes"))
        quote_b = b64_wire_size(f(row, "mean_raw_quote_bytes"))
        envelope_b = max(0.0, total_b - runtime_b - command_b - quote_b)

        labels.append(f"{N_LABELS[nominal_n]}\n{MODE_SHORT[mode]}")
        runtime.append(runtime_b / MIB)
        command.append(command_b / MIB)
        quote.append(quote_b / MIB)
        envelope.append(envelope_b / MIB)
        values.append(
            {
                "mode": mode,
                "nominal_ima_entries": nominal_n,
                "measured_mean_ima_entries": f(row, "mean_ima_entries"),
                "concurrent_requests": i(row, "users"),
                "total_response_mib": total_b / MIB,
                "runtime_evidence_mib": runtime_b / MIB,
                "raw_ima_mib": f(row, "mean_ima_log_bytes") / MIB,
                "command_log_raw_mib": f(row, "mean_command_log_bytes") / MIB,
                "command_log_wire_mib": command_b / MIB,
                "raw_quote_kib": f(row, "mean_raw_quote_bytes") / KIB,
                "raw_quote_wire_kib": quote_b / KIB,
                "wen_envelope_mib": envelope_b / MIB,
            }
        )

    x = np.arange(len(labels))
    fig, ax = plt.subplots(figsize=(7.6, 4.15))
    bottoms = np.zeros(len(labels))
    for component, heights, legend in (
        ("runtime", runtime, "Composed runtime evidence"),
        ("command", command, "Command log"),
        ("quote", quote, "Raw TDX quote (Mode 3)"),
        ("envelope", envelope, "WEN envelope/metadata"),
    ):
        ax.bar(
            x,
            heights,
            width=0.68,
            bottom=bottoms,
            color=COMPONENT_COLORS[component],
            edgecolor="white",
            linewidth=0.6,
            label=legend,
        )
        bottoms += np.asarray(heights)

    for index, total in enumerate(bottoms):
        ax.text(index, total + 0.65, f"{total:.2f}", ha="center", va="bottom", fontsize=9)
    ax.set_xticks(x, labels)
    ax.set_ylabel("Serialized response size (MiB)")
    ax.set_ylim(0, max(bottoms) * 1.18)
    ax.grid(axis="y", color="#d9dee8", linewidth=0.8)
    ax.set_axisbelow(True)
    ax.legend(frameon=False, ncol=2, loc="upper left")
    fig.text(
        0.5,
        -0.01,
        "Mode 3 carries an 8,000-byte quote (10.42 KiB after base64 encoding).",
        ha="center",
        fontsize=9,
        color="#243145",
    )
    fig.tight_layout(rect=(0, 0.04, 1, 1))
    save(fig, "fig1_audit_response_composition")
    write_csv("fig1_audit_response_composition_values.csv", values)


def plot_capacity(rows: list[dict[str, object]]) -> None:
    fig, (throughput_ax, latency_ax) = plt.subplots(1, 2, figsize=(8.25, 3.75))
    values: list[dict[str, object]] = []
    for nominal_n in N_LABELS:
        for mode in MODES:
            group = sorted(
                (
                    row
                    for row in rows
                    if row["nominal_n"] == nominal_n and row["mode"] == mode
                ),
                key=lambda row: i(row, "users"),
            )
            users = [i(row, "users") for row in group]
            throughput = [f(row, "throughput_rps") for row in group]
            latency = [f(row, "median_ms") for row in group]
            style = "-" if mode == "ima-audit" else "--"
            marker = "o" if mode == "ima-audit" else "s"
            color = N_COLORS[nominal_n]
            throughput_ax.plot(
                users,
                throughput,
                color=color,
                linestyle=style,
                marker=marker,
                markersize=5,
                linewidth=1.8,
            )
            latency_ax.plot(
                users,
                latency,
                color=color,
                linestyle=style,
                marker=marker,
                markersize=5,
                linewidth=1.8,
            )
            for row in group:
                values.append(
                    {
                        "mode": mode,
                        "nominal_ima_entries": nominal_n,
                        "measured_mean_ima_entries": f(row, "mean_ima_entries"),
                        "concurrent_requests": i(row, "users"),
                        "throughput_rps": f(row, "throughput_rps"),
                        "median_latency_ms": f(row, "median_ms"),
                        "p99_latency_ms": f(row, "p99_ms"),
                        "response_mib": f(row, "mean_response_payload_bytes") / MIB,
                    }
                )

    for ax in (throughput_ax, latency_ax):
        ax.set_xscale("log", base=2)
        ax.set_xticks(USERS, [str(value) for value in USERS])
        ax.set_xlabel("Concurrent end-user attestation requests")
        ax.grid(True, color="#d9dee8", linewidth=0.8)
        ax.set_axisbelow(True)
    throughput_ax.set_ylabel("Throughput (responses/s)")
    throughput_ax.set_title("(a) Serving throughput")
    latency_ax.set_yscale("log")
    latency_ax.set_ylabel("Median response latency (ms)")
    latency_ax.set_title("(b) Response latency")

    n_handles = [
        Line2D([0], [0], color=N_COLORS[n], linewidth=2, label=f"N={N_LABELS[n]}")
        for n in N_LABELS
    ]
    mode_handles = [
        Line2D([0], [0], color="black", linestyle="-", marker="o", label="Mode 2"),
        Line2D([0], [0], color="black", linestyle="--", marker="s", label="Mode 3"),
    ]
    fig.legend(
        handles=n_handles + mode_handles,
        frameon=False,
        ncol=5,
        loc="upper center",
        bbox_to_anchor=(0.5, 1.045),
    )
    fig.text(
        0.5,
        -0.015,
        "One 60 s run per point; persistent TLS connections; no confidence intervals.",
        ha="center",
        fontsize=9,
        color="#243145",
    )
    fig.tight_layout(rect=(0, 0.045, 1, 0.94))
    save(fig, "fig2_audit_serving_capacity")
    write_csv("fig2_audit_serving_capacity_values.csv", values)


def plot_peak_cost(selected: list[dict[str, object]]) -> None:
    x = np.arange(len(N_LABELS))
    width = 0.34
    fig, (throughput_ax, latency_ax) = plt.subplots(1, 2, figsize=(8.0, 3.65))
    values: list[dict[str, object]] = []

    for mode_index, mode in enumerate(MODES):
        group = [row for row in selected if row["mode"] == mode]
        group.sort(key=lambda row: int(row["nominal_n"]))
        positions = x + (mode_index - 0.5) * width
        throughput = [f(row, "throughput_rps") for row in group]
        latency = [f(row, "median_ms") for row in group]
        bars_t = throughput_ax.bar(
            positions,
            throughput,
            width,
            color=MODE_COLORS[mode],
            label=MODE_SHORT[mode],
        )
        bars_l = latency_ax.bar(positions, latency, width, color=MODE_COLORS[mode])
        throughput_ax.bar_label(bars_t, fmt="%.2f", padding=3, fontsize=8.6)
        latency_ax.bar_label(bars_l, fmt="%.0f", padding=3, fontsize=8.6)
        for row in group:
            values.append(
                {
                    "mode": mode,
                    "nominal_ima_entries": int(row["nominal_n"]),
                    "measured_mean_ima_entries": f(row, "mean_ima_entries"),
                    "concurrent_requests": i(row, "users"),
                    "throughput_rps": f(row, "throughput_rps"),
                    "median_latency_ms": f(row, "median_ms"),
                    "p99_latency_ms": f(row, "p99_ms"),
                    "response_mib": f(row, "mean_response_payload_bytes") / MIB,
                }
            )

    labels = [N_LABELS[n] for n in N_LABELS]
    for ax in (throughput_ax, latency_ax):
        ax.set_xticks(x, labels)
        ax.set_xlabel("Accumulated IMA entries")
        ax.grid(axis="y", color="#d9dee8", linewidth=0.8)
        ax.set_axisbelow(True)
    throughput_ax.set_ylabel("Peak throughput (responses/s)")
    throughput_ax.set_ylim(0, 6.8)
    throughput_ax.set_title("(a) Serving throughput")
    latency_ax.set_ylabel("Median response latency (ms)")
    latency_ax.set_ylim(0, 11000)
    latency_ax.set_title("(b) Latency at peak-throughput point")
    fig.legend(frameon=False, ncol=2, loc="upper center", bbox_to_anchor=(0.5, 1.045))
    fig.text(
        0.5,
        -0.015,
        "Peak throughput occurred at 16 concurrent requests for every measured series.",
        ha="center",
        fontsize=9,
        color="#243145",
    )
    fig.tight_layout(rect=(0, 0.045, 1, 0.94))
    save(fig, "fig3_audit_peak_serving_cost")
    write_csv("fig3_audit_peak_serving_cost_values.csv", values)


def write_table(selected: list[dict[str, object]]) -> None:
    body = []
    for row in selected:
        body.append(
            f"{MODE_SHORT[str(row['mode'])]} & {int(row['nominal_n']):,} & "
            f"{f(row, 'mean_ima_entries'):,.0f} & "
            f"{f(row, 'mean_response_payload_bytes') / MIB:.2f} & "
            f"{f(row, 'mean_raw_quote_bytes') / KIB:.2f} & "
            f"{f(row, 'throughput_rps'):.2f} & "
            f"{f(row, 'median_ms'):.0f} & {f(row, 'p99_ms'):.0f} \\\\"
        )
    text = "\n".join(
        [
            r"\begin{table*}[t]",
            r"\centering",
            r"\small",
            r"\setlength{\tabcolsep}{4pt}",
            r"\begin{tabular}{lrrrrrrr}",
            r"\toprule",
            r"Mode & Nominal $N$ & Measured $N$ & Wire (MiB) & Quote (KiB) & Resp./s & Median (ms) & p99 (ms) \\",
            r"\midrule",
            *body,
            r"\bottomrule",
            r"\end{tabular}",
            r"\caption{Measured Vordr audit-response serving cost at the peak-throughput concurrency point. Mode~2 omits the raw TDX quote; Mode~3 includes it. Each cell is one 60~s run, so no confidence interval is reported.}",
            r"\label{tab:vordr-audit-serving}",
            r"\end{table*}",
            "",
        ]
    )
    (OUT_DIR / "table_audit_mode_serving.tex").write_text(text, encoding="utf-8")


def write_analysis(selected: list[dict[str, object]]) -> None:
    by_key = {(str(row["mode"]), int(row["nominal_n"])): row for row in selected}
    m2_34 = by_key[("ima-audit", 34000)]
    m2_100 = by_key[("ima-audit", 100000)]
    m3_34 = by_key[("full-audit", 34000)]
    m3_100 = by_key[("full-audit", 100000)]
    m2_size_ratio = f(m2_100, "mean_response_payload_bytes") / f(
        m2_34, "mean_response_payload_bytes"
    )
    m2_throughput_ratio = f(m2_34, "throughput_rps") / f(m2_100, "throughput_rps")
    m2_latency_ratio = f(m2_100, "median_ms") / f(m2_34, "median_ms")
    quote_wire_kib = b64_wire_size(f(m3_34, "mean_raw_quote_bytes")) / KIB
    quote_share_34 = (
        b64_wire_size(f(m3_34, "mean_raw_quote_bytes"))
        / f(m3_34, "mean_response_payload_bytes")
        * 100
    )
    quote_share_100 = (
        b64_wire_size(f(m3_100, "mean_raw_quote_bytes"))
        / f(m3_100, "mean_response_payload_bytes")
        * 100
    )
    text = rf"""\paragraph{{Vordr audit-mode scalability.}}
Across all 30 measured cells, the WEN returned a \texttt{{TRUSTED}} TDX verdict and a \texttt{{CLEAN}} runtime verdict, all end-user Ed25519 proofs verified under the pinned SGX-derived key, and no request failed. The fixed command history contained 2,000 entries ({f(m2_34, 'mean_command_log_bytes') / MIB:.3f}~MiB before base64 encoding). Mode~2 correctly exposed no raw TDX quote, whereas Mode~3 exposed an 8,000-byte quote in every response.

The serialized Mode~2 response increased from {f(m2_34, 'mean_response_payload_bytes') / MIB:.2f}~MiB at the nominal 34K history to {f(m2_100, 'mean_response_payload_bytes') / MIB:.2f}~MiB at 100K, a {m2_size_ratio:.2f}$\times$ increase. The corresponding peak serving rate decreased from {f(m2_34, 'throughput_rps'):.2f} to {f(m2_100, 'throughput_rps'):.2f} responses/s ({m2_throughput_ratio:.2f}$\times$), while median latency at that concurrency increased from {f(m2_34, 'median_ms'):.0f} to {f(m2_100, 'median_ms'):.0f}~ms ({m2_latency_ratio:.2f}$\times$). This confirms that audit-response serving is dominated by serializing, enclave-copying, transmitting, and validating the accumulated IMA evidence rather than by fresh quote generation; quote generation remains on the periodic WEN--CVM refresh path.

Mode~3 adds an 8,000-byte raw quote, or {quote_wire_kib:.2f}~KiB after base64 encoding. This is only {quote_share_34:.3f}\% of the measured 34K Mode~3 response and {quote_share_100:.3f}\% at 100K. Consequently, Mode~2 and Mode~3 have nearly identical size and serving behavior at these histories. Their small throughput and latency differences are not evidence of a systematic mode effect: the experiment used one repetition, and the sequential runs differed by roughly one hundred IMA entries. The defensible conclusion is that accumulated IMA evidence, not inclusion of the raw DCAP quote, determines audit-mode serving cost.

\paragraph{{Measurement scope.}}
Each point is one 60-second closed-loop run over pre-established TLS connections with 1--16 concurrent end-user request streams. The WEN ran inside a Gramine SGX debug enclave and refreshed Vordr CVM evidence every 30 seconds. These measurements quantify delivery and end-user validation of a WEN-cached, already-verified audit snapshot; they do not represent generation of a fresh TDX or vTPM quote for every end-user request. Since only one repetition was collected, the figures intentionally omit error bars and should be reported as measured values rather than population estimates.
"""
    (OUT_DIR / "audit_mode_analysis.tex").write_text(text, encoding="utf-8")


def main() -> None:
    setup_style()
    rows = load_and_validate()
    selected = selected_rows(rows)
    plot_response_composition(selected)
    plot_capacity(rows)
    plot_peak_cost(selected)
    write_table(selected)
    write_analysis(selected)
    print(f"Validated {len(rows)} rows: 0 failures, all TRUSTED/CLEAN")
    print(f"Wrote audit-mode figures and paper artifacts to {OUT_DIR}")


if __name__ == "__main__":
    main()
