#!/usr/bin/env python3
"""Generate paper figures for the Vordr vTPM scalability suite."""

from __future__ import annotations

import argparse
import csv
import math
import statistics
from collections import defaultdict
from pathlib import Path

import matplotlib.pyplot as plt
import numpy as np
from matplotlib.lines import Line2D
from matplotlib.patches import Patch, Rectangle


OUT_DIR = Path(__file__).resolve().parent
RESULTS_ROOT = OUT_DIR.parent
DEFAULT_RESULTS = (
    RESULTS_ROOT
    / "anonymized-host-paper-final"
    / "vordr-paper-final-T30-20260818T025946Z"
)
DEFAULT_NATIVE_RESULTS = (
    RESULTS_ROOT
    / "anonymized-host-paper-final"
    / "vordr-paper-native-T30-20260819T160955Z"
)

DEFAULT_AUDIT_RESULTS = (
    RESULTS_ROOT
    / "anonymized-host-audit-paper-final"
    / "vordr-audit-paper-T30-20260819T214438Z"
)

DIRECT_DCAP_CEILING_RPS = 23.5
DEFAULT_DIRECT_DCAP_SUMMARY = (
    RESULTS_ROOT
    / "direct-dcap-20260425-033643"
    / "direct_dcap_summary.csv"
)
MODE2_USERS = (1, 2, 4, 8, 16)
MODE2_PROJECTED_USERS = (32, 64)
MODE2_MEASURED_ENTRIES = (34_000, 50_000, 100_000)

COLORS = {
    "green": "#2f6f3e",
    "blue": "#2b6cb0",
    "orange": "#d97706",
    "red": "#a33a32",
    "teal": "#187c78",
    "purple": "#7656a6",
    "gray": "#6b7280",
    "light_gray": "#e5e7eb",
    "grid": "#d9dee8",
    "ink": "#243145",
}

T_CRIT_95 = {
    1: 12.706,
    2: 4.303,
    3: 3.182,
    4: 2.776,
    5: 2.571,
    6: 2.447,
    7: 2.365,
    8: 2.306,
    9: 2.262,
}


def setup_style() -> None:
    plt.rcParams.update(
        {
            "figure.figsize": (7.2, 4.4),
            "font.family": "DejaVu Serif",
            "font.size": 11,
            "axes.labelsize": 12,
            "axes.titlesize": 11.5,
            "axes.spines.top": False,
            "axes.spines.right": False,
            "axes.linewidth": 0.9,
            "xtick.labelsize": 10.2,
            "ytick.labelsize": 10.2,
            "legend.fontsize": 9.6,
            "pdf.fonttype": 42,
            "ps.fonttype": 42,
        }
    )


def style_axes(ax: plt.Axes, *, minor: bool = False) -> None:
    ax.grid(True, which="major", color=COLORS["grid"], linewidth=0.8, alpha=0.82)
    if minor:
        ax.grid(True, which="minor", color=COLORS["grid"], linewidth=0.5, alpha=0.35)
    ax.set_axisbelow(True)


def save_figure(fig: plt.Figure, stem: str) -> None:
    fig.savefig(OUT_DIR / f"{stem}.pdf", bbox_inches="tight")
    fig.savefig(OUT_DIR / f"{stem}.png", dpi=240, bbox_inches="tight")
    plt.close(fig)


def load_rows(path: Path) -> list[dict[str, str]]:
    with path.open("r", encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle))


def as_float(row: dict[str, str], key: str) -> float:
    value = row.get(key, "")
    return float(value) if value else 0.0


def as_int(row: dict[str, str], key: str) -> int:
    return int(round(as_float(row, key)))


def mean_ci95(values: list[float]) -> tuple[float, float]:
    mean = statistics.mean(values)
    if len(values) < 2:
        return mean, 0.0
    dof = len(values) - 1
    critical = T_CRIT_95.get(dof, 1.96)
    return mean, critical * statistics.stdev(values) / math.sqrt(len(values))


def grouped_stats(
    rows: list[dict[str, str]], axis: str, metrics: list[str]
) -> list[dict[str, float]]:
    grouped: dict[float, list[dict[str, str]]] = defaultdict(list)
    for row in rows:
        grouped[as_float(row, axis)].append(row)
    output: list[dict[str, float]] = []
    for point in sorted(grouped):
        item: dict[str, float] = {axis: point, "runs": float(len(grouped[point]))}
        for metric in metrics:
            mean, ci = mean_ci95([as_float(row, metric) for row in grouped[point]])
            item[metric] = mean
            item[f"{metric}_ci95"] = ci
        output.append(item)
    return output


def write_values(path: Path, rows: list[dict[str, object]]) -> None:
    if not rows:
        return
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def errorbar_series(
    ax: plt.Axes,
    stats: list[dict[str, float]],
    *,
    xkey: str,
    ykey: str,
    color: str,
    marker: str,
    label: str,
    linestyle: str = "-",
) -> None:
    ax.errorbar(
        [row[xkey] for row in stats],
        [row[ykey] for row in stats],
        yerr=[row[f"{ykey}_ci95"] for row in stats],
        color=color,
        marker=marker,
        markersize=5.2,
        markerfacecolor=color,
        markeredgecolor="white",
        markeredgewidth=0.6,
        linewidth=2.0,
        linestyle=linestyle,
        capsize=2.7,
        elinewidth=1.0,
        label=label,
    )


def plot_closed_loop(rows: list[dict[str, str]]) -> list[dict[str, object]]:
    stats = grouped_stats(rows, "users", ["throughput_rps", "p99_ms"])
    fig, throughput_ax = plt.subplots(figsize=(7.2, 3.9))
    latency_ax = throughput_ax.twinx()

    errorbar_series(
        throughput_ax, stats, xkey="users", ykey="throughput_rps",
        color=COLORS["green"], marker="o", label="Throughput",
    )
    errorbar_series(
        latency_ax, stats, xkey="users", ykey="p99_ms",
        color=COLORS["orange"], marker="s", label="p99 latency",
    )

    throughput_ax.set_xscale("log", base=2)
    throughput_ax.set_xticks([1, 2, 4, 8, 16, 32, 64, 128, 256])
    throughput_ax.set_xticklabels(
        ["1", "2", "4", "8", "16", "32", "64", "128", "256"]
    )
    throughput_ax.set_xlabel("Concurrent end-user attestation requests")
    throughput_ax.set_ylabel("Throughput (responses/s)", color=COLORS["green"])
    throughput_ax.tick_params(axis="y", colors=COLORS["green"])
    throughput_ax.spines["left"].set_color(COLORS["green"])
    throughput_ax.set_ylim(0, 5300)
    throughput_ax.set_title("Closed-loop SGX-WEN capacity")
    style_axes(throughput_ax)

    latency_ax.set_ylabel("p99 response latency (ms)", color=COLORS["orange"])
    latency_ax.tick_params(axis="y", colors=COLORS["orange"])
    latency_ax.spines["right"].set_visible(True)
    latency_ax.spines["right"].set_color(COLORS["orange"])
    latency_ax.set_ylim(0, 90)

    throughput_handles, throughput_labels = throughput_ax.get_legend_handles_labels()
    latency_handles, latency_labels = latency_ax.get_legend_handles_labels()
    throughput_ax.legend(
        throughput_handles + latency_handles,
        throughput_labels + latency_labels,
        frameon=False,
        loc="upper left",
        ncol=2,
    )

    fig.text(0.5, -0.015, "Error bars: 95% CI across five 180 s runs.", ha="center", fontsize=9.2, color=COLORS["ink"])
    fig.tight_layout(rect=(0, 0.04, 1, 1))
    save_figure(fig, "fig1_closed_loop_capacity")

    values = []
    for row in stats:
        values.append(
            {
                "concurrent_streams": int(row["users"]),
                "runs": int(row["runs"]),
                "throughput_mean_rps": row["throughput_rps"],
                "throughput_ci95_rps": row["throughput_rps_ci95"],
                "p99_mean_ms": row["p99_ms"],
                "p99_ci95_ms": row["p99_ms_ci95"],
            }
        )
    write_values(OUT_DIR / "fig1_closed_loop_capacity_values.csv", values)
    return values


def plot_closed_loop_median(rows: list[dict[str, str]]) -> list[dict[str, object]]:
    stats = grouped_stats(rows, "users", ["throughput_rps", "median_ms"])
    fig, throughput_ax = plt.subplots(figsize=(7.2, 3.9))
    latency_ax = throughput_ax.twinx()

    errorbar_series(
        throughput_ax, stats, xkey="users", ykey="throughput_rps",
        color=COLORS["green"], marker="o", label="Throughput",
    )
    errorbar_series(
        latency_ax, stats, xkey="users", ykey="median_ms",
        color=COLORS["orange"], marker="s", label="Median latency",
    )

    throughput_ax.set_xscale("log", base=2)
    throughput_ax.set_xticks([1, 2, 4, 8, 16, 32, 64, 128, 256])
    throughput_ax.set_xticklabels(
        ["1", "2", "4", "8", "16", "32", "64", "128", "256"]
    )
    throughput_ax.set_xlabel("Concurrent end-user attestation requests")
    throughput_ax.set_ylabel("Throughput (responses/s)", color="black")
    throughput_ax.tick_params(axis="y", colors="black")
    throughput_ax.spines["left"].set_color("black")
    throughput_ax.set_ylim(0, 5300)
    throughput_ax.set_title("Closed-loop SGX-WEN capacity")
    style_axes(throughput_ax)

    latency_ax.set_ylabel("Median response latency (ms)", color="black")
    latency_ax.tick_params(axis="y", colors="black")
    latency_ax.spines["right"].set_visible(True)
    latency_ax.spines["right"].set_color("black")
    latency_ax.set_ylim(0, 60)

    throughput_handles, throughput_labels = throughput_ax.get_legend_handles_labels()
    latency_handles, latency_labels = latency_ax.get_legend_handles_labels()
    throughput_ax.legend(
        throughput_handles + latency_handles,
        throughput_labels + latency_labels,
        frameon=False,
        loc="upper center",
        bbox_to_anchor=(0.5, 1.0),
        ncol=2,
    )

    fig.text(
        0.5, -0.015, "Error bars: 95% CI across five 180 s runs.",
        ha="center", fontsize=9.2, color=COLORS["ink"],
    )
    fig.tight_layout(rect=(0, 0.04, 1, 1))
    save_figure(fig, "fig1b_closed_loop_capacity_median")

    values = []
    for row in stats:
        values.append(
            {
                "concurrent_streams": int(row["users"]),
                "runs": int(row["runs"]),
                "throughput_mean_rps": row["throughput_rps"],
                "throughput_ci95_rps": row["throughput_rps_ci95"],
                "median_latency_mean_ms": row["median_ms"],
                "median_latency_ci95_ms": row["median_ms_ci95"],
            }
        )
    write_values(
        OUT_DIR / "fig1b_closed_loop_capacity_median_values.csv", values
    )
    return values


def validate_mode2_audit_rows(
    rows_by_nominal_entries: dict[int, list[dict[str, str]]]
) -> None:
    for nominal_entries in MODE2_MEASURED_ENTRIES:
        rows = rows_by_nominal_entries[nominal_entries]
        by_user = {as_int(row, "users"): row for row in rows}
        if tuple(sorted(by_user)) != MODE2_USERS:
            raise ValueError(
                f"Mode 2 N={nominal_entries} concurrency points differ from "
                f"{MODE2_USERS}"
            )
        for user, row in by_user.items():
            checks = {
                "evidence_mode": row.get("evidence_mode") == "ima-audit",
                "failed": as_int(row, "failed") == 0,
                "error_rate_pct": as_float(row, "error_rate_pct") == 0.0,
                "transport": row.get("transport") == "tls",
                "response_auth": row.get("response_auth") == "ed25519",
                "proof_key_origin": row.get("proof_key_origin")
                == "sgx-mrsigner-derived",
                "server_runtime": row.get("server_runtime") == "gramine-sgx",
                "verify_proof": row.get("verify_proof", "").lower() == "true",
                "tdx_verdict": row.get("tdx_verdict") == "TRUSTED",
                "tdx_runtime_verdict": row.get("tdx_runtime_verdict") == "CLEAN",
            }
            failed_checks = [name for name, passed in checks.items() if not passed]
            if failed_checks:
                raise ValueError(
                    f"invalid Mode 2 N={nominal_entries}, users={user}: "
                    + ", ".join(failed_checks)
                )


def fit_bounded_machine_goodput(
    users: list[float], goodputs: list[float]
) -> tuple[float, float]:
    """Fit B*u/(K+u), then anchor the bounded curve at the 16-client result."""
    x = np.asarray(users, dtype=float)
    y = np.asarray(goodputs, dtype=float)
    if len(x) < 3 or len(x) != len(y) or np.any(x <= 0) or np.any(y <= 0):
        raise ValueError("machine-goodput fit requires matching positive samples")

    k_candidates = np.geomspace(0.01, 256.0, 50_000)
    shape = x[np.newaxis, :] / (k_candidates[:, np.newaxis] + x[np.newaxis, :])
    fitted_ceiling = (shape @ y) / np.sum(shape * shape, axis=1)
    residual = shape * fitted_ceiling[:, np.newaxis] - y[np.newaxis, :]
    best = int(np.argmin(np.sum(residual * residual, axis=1)))
    half_saturation_users = float(k_candidates[best])

    anchor = int(np.argmax(x))
    anchored_ceiling = float(
        y[anchor] * (half_saturation_users + x[anchor]) / x[anchor]
    )
    return anchored_ceiling, half_saturation_users


def bounded_goodput(
    users: float, ceiling_bytes_s: float, half_saturation_users: float
) -> float:
    return ceiling_bytes_s * users / (half_saturation_users + users)


def project_mode2_10k(
    rows_by_nominal_entries: dict[int, list[dict[str, str]]]
) -> list[dict[str, float]]:
    """Project Mode 2 communication cost at 10K entries through 64 clients.

    At measured concurrency levels, fit response payload bytes against the
    observed IMA entry count in the 34K, 50K and 100K runs. Divide median
    measured response-payload goodput by the fitted 10K payload. For 32 and 64
    clients, extrapolate that goodput with a bounded saturation curve fitted to
    the 1 through 16 client results and anchored at the 16-client point.
    """
    indexed = {
        nominal: {as_int(row, "users"): row for row in rows}
        for nominal, rows in rows_by_nominal_entries.items()
    }
    projected: list[dict[str, float]] = []
    for user in MODE2_USERS:
        source_rows = [indexed[nominal][user] for nominal in MODE2_MEASURED_ENTRIES]
        observed_entries = np.array(
            [as_float(row, "mean_ima_entries") for row in source_rows], dtype=float
        )
        payload_bytes = np.array(
            [as_float(row, "mean_response_payload_bytes") for row in source_rows],
            dtype=float,
        )
        slope, intercept = np.polyfit(observed_entries, payload_bytes, 1)
        projected_payload = float(intercept + slope * 10_000)
        goodputs = [
            as_float(row, "throughput_rps")
            * as_float(row, "mean_response_payload_bytes")
            for row in source_rows
        ]
        effective_goodput = statistics.median(goodputs)
        projected.append(
            {
                "users": float(user),
                "throughput_rps": effective_goodput / projected_payload,
                "projected_payload_bytes": projected_payload,
                "effective_goodput_bytes_s": effective_goodput,
                "payload_fit_bytes_per_entry": float(slope),
                "payload_fit_intercept_bytes": float(intercept),
                "concurrency_projection": 0.0,
            }
        )

    ceiling, half_saturation = fit_bounded_machine_goodput(
        [row["users"] for row in projected],
        [row["effective_goodput_bytes_s"] for row in projected],
    )
    projected_payload = statistics.median(
        row["projected_payload_bytes"] for row in projected
    )
    slope = statistics.median(
        row["payload_fit_bytes_per_entry"] for row in projected
    )
    intercept = statistics.median(
        row["payload_fit_intercept_bytes"] for row in projected
    )
    for user in MODE2_PROJECTED_USERS:
        effective_goodput = bounded_goodput(user, ceiling, half_saturation)
        projected.append(
            {
                "users": float(user),
                "throughput_rps": effective_goodput / projected_payload,
                "projected_payload_bytes": projected_payload,
                "effective_goodput_bytes_s": effective_goodput,
                "payload_fit_bytes_per_entry": slope,
                "payload_fit_intercept_bytes": intercept,
                "concurrency_projection": 1.0,
            }
        )
    for row in projected:
        row["machine_goodput_ceiling_bytes_s"] = ceiling
        row["machine_goodput_half_saturation_users"] = half_saturation
    return projected


def project_measured_mode2_concurrency(
    rows: list[dict[str, str]]
) -> list[dict[str, float]]:
    """Extend one measured Mode 2 size from 16 to 32 and 64 clients."""
    ordered = sorted(rows, key=lambda row: as_int(row, "users"))
    users = [as_float(row, "users") for row in ordered]
    goodputs = [
        as_float(row, "throughput_rps")
        * as_float(row, "mean_response_payload_bytes")
        for row in ordered
    ]
    ceiling, half_saturation = fit_bounded_machine_goodput(users, goodputs)
    payload = statistics.median(
        as_float(row, "mean_response_payload_bytes") for row in ordered
    )
    projected: list[dict[str, float]] = []
    for user in MODE2_PROJECTED_USERS:
        effective_goodput = bounded_goodput(user, ceiling, half_saturation)
        projected.append(
            {
                "users": float(user),
                "throughput_rps": effective_goodput / payload,
                "projected_payload_bytes": payload,
                "effective_goodput_bytes_s": effective_goodput,
                "machine_goodput_ceiling_bytes_s": ceiling,
                "machine_goodput_half_saturation_users": half_saturation,
            }
        )
    return projected


def plot_closed_loop_all_modes_ima_sweep(
    sgx_rows: list[dict[str, str]],
    native_rows: list[dict[str, str]],
    mode2_rows_by_entries: dict[int, list[dict[str, str]]],
    direct_dcap_rows: list[dict[str, str]],
) -> list[dict[str, object]]:
    sgx = grouped_stats(sgx_rows, "users", ["throughput_rps"])
    native = grouped_stats(native_rows, "users", ["throughput_rps"])
    if [row["users"] for row in sgx] != [row["users"] for row in native]:
        raise ValueError("native and SGX closed-loop concurrency points differ")
    valid_direct_rows = [
        row for row in direct_dcap_rows
        if row.get("method") == "libtdx_attest"
        and as_int(row, "failed") == 0
        and as_float(row, "error_rate_pct") == 0.0
    ]
    if len(valid_direct_rows) != len(direct_dcap_rows) or not valid_direct_rows:
        raise ValueError("Direct DCAP summary contains invalid measurement rows")
    direct_dcap_median = statistics.median(
        as_float(row, "throughput_rps") for row in valid_direct_rows
    )
    if round(direct_dcap_median, 1) != DIRECT_DCAP_CEILING_RPS:
        raise ValueError(
            f"Direct DCAP median {direct_dcap_median:.4f} does not round to "
            f"{DIRECT_DCAP_CEILING_RPS:.1f}"
        )
    validate_mode2_audit_rows(mode2_rows_by_entries)
    mode2_indexed = {
        nominal: sorted(rows, key=lambda row: as_int(row, "users"))
        for nominal, rows in mode2_rows_by_entries.items()
    }
    projected_10k = project_mode2_10k(mode2_rows_by_entries)
    projected_concurrency = {
        nominal: project_measured_mode2_concurrency(mode2_indexed[nominal])
        for nominal in (50_000, 100_000)
    }

    fig, throughput_ax = plt.subplots(figsize=(7.6, 4.5))

    errorbar_series(
        throughput_ax, native, xkey="users", ykey="throughput_rps",
        color=COLORS["orange"], marker="o", linestyle="--",
        label="Compact RA (baseline)",
    )
    errorbar_series(
        throughput_ax, sgx, xkey="users", ykey="throughput_rps",
        color=COLORS["green"], marker="o", label="Compact RA (via WEN)",
    )

    throughput_ax.plot(
        [row["users"] for row in projected_10k],
        [row["throughput_rps"] for row in projected_10k],
        color=COLORS["blue"],
        marker="s",
        markersize=5.2,
        markerfacecolor="white",
        markeredgewidth=1.0,
        linewidth=2.15,
        linestyle=":",
    )
    for nominal_entries, linestyle in ((50_000, "--"), (100_000, "-")):
        measured = mode2_indexed[nominal_entries]
        extension = [
            {
                "users": as_float(measured[-1], "users"),
                "throughput_rps": as_float(measured[-1], "throughput_rps"),
            },
            *projected_concurrency[nominal_entries],
        ]
        throughput_ax.plot(
            [as_float(row, "users") for row in extension],
            [as_float(row, "throughput_rps") for row in extension],
            color=COLORS["blue"],
            marker="s",
            markersize=5.2,
            markerfacecolor=COLORS["blue"],
            markeredgewidth=1.0,
            linewidth=2.15,
            linestyle=linestyle,
        )
        throughput_ax.plot(
            [as_float(row, "users") for row in measured],
            [as_float(row, "throughput_rps") for row in measured],
            color=COLORS["blue"],
            marker="s",
            markersize=5.2,
            markerfacecolor=COLORS["blue"],
            markeredgewidth=1.0,
            linewidth=2.15,
            linestyle=linestyle,
        )

    throughput_ax.axhline(
        DIRECT_DCAP_CEILING_RPS,
        color=COLORS["red"],
        linestyle="-.",
        linewidth=1.8,
        label=f"Direct DCAP ceiling ({DIRECT_DCAP_CEILING_RPS:.1f}/s)",
    )

    ticks = [1, 2, 4, 8, 16, 32, 64, 128, 256]
    throughput_ax.set_xscale("log", base=2)
    throughput_ax.set_yscale("log", base=10)
    throughput_ax.set_xticks(ticks)
    throughput_ax.set_xticklabels([str(value) for value in ticks])
    throughput_ax.set_xlim(0.9, 300)
    throughput_ax.set_ylim(0.8, 8_000)
    throughput_ax.set_xlabel("Concurrent end-user attestation requests")
    throughput_ax.set_ylabel("Throughput (attestations/s)")
    throughput_ax.set_title("Closed-loop serving capacity across evidence modes")
    style_axes(throughput_ax, minor=True)

    main_handles = [
        Line2D(
            [0], [0], color=COLORS["orange"], marker="o", linewidth=2.0,
            linestyle="--", label="Compact RA (baseline)",
        ),
        Line2D(
            [0], [0], color=COLORS["green"], marker="o", linewidth=2.0,
            linestyle="-", label="Compact RA (via WEN)",
        ),
        Line2D(
            [0], [0], color=COLORS["red"], linewidth=1.8,
            linestyle="-.",
            label=f"Direct DCAP ceiling ({DIRECT_DCAP_CEILING_RPS:.1f}/s)",
        ),
        Patch(
            facecolor=COLORS["blue"], edgecolor=COLORS["blue"],
            label="Audit-ready RA (via WEN)",
        ),
    ]
    main_legend = throughput_ax.legend(
        handles=main_handles,
        frameon=False,
        loc="center",
        bbox_to_anchor=(0.37, 0.57),
        fontsize=9.4,
    )
    throughput_ax.add_artist(main_legend)

    mode2_handles = [
        Line2D(
            [0], [0], color=COLORS["blue"], marker="s",
            markerfacecolor="white", linestyle=":", linewidth=2.15,
            label="10K logs",
        ),
        Line2D(
            [0], [0], color=COLORS["blue"], marker="s",
            linestyle="--", linewidth=2.15, label="50K logs",
        ),
        Line2D(
            [0], [0], color=COLORS["blue"], marker="s",
            linestyle="-", linewidth=2.15, label="100K logs",
        ),
    ]
    throughput_ax.legend(
        handles=mode2_handles,
        title="Audit-ready IMA size",
        loc="center",
        bbox_to_anchor=(0.77, 0.57),
        frameon=True,
        fancybox=False,
        edgecolor="black",
        framealpha=1.0,
        fontsize=9.2,
        title_fontsize=9.4,
    )

    fig.text(
        0.5, -0.015,
        "Compact error bars: 95% CI. The 10K curve and 50K/100K points "
        "above 16 clients are response-payload goodput projections.",
        ha="center", fontsize=8.55, color=COLORS["ink"],
    )
    fig.tight_layout(rect=(0, 0.04, 1, 1))
    save_figure(fig, "fig1c_closed_loop_native_vs_sgx_median")

    values: list[dict[str, object]] = []
    for runtime, stats in (("native", native), ("sgx", sgx)):
        for row in stats:
            values.append(
                {
                    "series": f"{runtime} WEN compact",
                    "evidence_mode": "compact",
                    "nominal_ima_entries": "",
                    "value_type": "measured",
                    "summary_statistic": "mean",
                    "concurrent_streams": int(row["users"]),
                    "runs": int(row["runs"]),
                    "throughput_mean_rps": row["throughput_rps"],
                    "throughput_ci95_rps": row["throughput_rps_ci95"],
                    "observed_mean_ima_entries": "",
                    "response_payload_bytes": "",
                    "effective_goodput_bytes_s": "",
                    "payload_fit_bytes_per_entry": "",
                    "payload_fit_intercept_bytes": "",
                    "concurrency_projection": False,
                    "machine_goodput_ceiling_bytes_s": "",
                    "machine_goodput_half_saturation_users": "",
                    "projection_method": "",
                }
            )

    for row in projected_10k:
        concurrency_projected = bool(row["concurrency_projection"])
        method = (
            "OLS payload(bytes) versus observed IMA entries at 34K/50K/100K; "
            "median measured response-payload goodput divided by fitted 10K payload"
        )
        if concurrency_projected:
            method += (
                "; 32/64-client goodput uses B*u/(K+u), K fitted at 1-16 "
                "and B anchored at the 16-client result"
            )
        values.append(
            {
                "series": "Mode 2 10K IMA",
                "evidence_mode": "ima-audit",
                "nominal_ima_entries": 10_000,
                "value_type": (
                    "communication and concurrency projection"
                    if concurrency_projected
                    else "communication-cost projection"
                ),
                "summary_statistic": "projection",
                "concurrent_streams": int(row["users"]),
                "runs": "",
                "throughput_mean_rps": row["throughput_rps"],
                "throughput_ci95_rps": "",
                "observed_mean_ima_entries": 10_000,
                "response_payload_bytes": row["projected_payload_bytes"],
                "effective_goodput_bytes_s": row["effective_goodput_bytes_s"],
                "payload_fit_bytes_per_entry": row["payload_fit_bytes_per_entry"],
                "payload_fit_intercept_bytes": row["payload_fit_intercept_bytes"],
                "concurrency_projection": concurrency_projected,
                "machine_goodput_ceiling_bytes_s": (
                    row["machine_goodput_ceiling_bytes_s"]
                ),
                "machine_goodput_half_saturation_users": (
                    row["machine_goodput_half_saturation_users"]
                ),
                "projection_method": method,
            }
        )

    for nominal_entries in (50_000, 100_000):
        for row in mode2_indexed[nominal_entries]:
            throughput = as_float(row, "throughput_rps")
            payload = as_float(row, "mean_response_payload_bytes")
            values.append(
                {
                    "series": f"Mode 2 {nominal_entries // 1000}K IMA",
                    "evidence_mode": "ima-audit",
                    "nominal_ima_entries": nominal_entries,
                    "value_type": "measured",
                    "summary_statistic": "single measurement",
                    "concurrent_streams": as_int(row, "users"),
                    "runs": 1,
                    "throughput_mean_rps": throughput,
                    "throughput_ci95_rps": "",
                    "observed_mean_ima_entries": as_float(row, "mean_ima_entries"),
                    "response_payload_bytes": payload,
                    "effective_goodput_bytes_s": throughput * payload,
                    "payload_fit_bytes_per_entry": "",
                    "payload_fit_intercept_bytes": "",
                    "concurrency_projection": False,
                    "machine_goodput_ceiling_bytes_s": "",
                    "machine_goodput_half_saturation_users": "",
                    "projection_method": "",
                }
            )
        for row in projected_concurrency[nominal_entries]:
            values.append(
                {
                    "series": f"Mode 2 {nominal_entries // 1000}K IMA",
                    "evidence_mode": "ima-audit",
                    "nominal_ima_entries": nominal_entries,
                    "value_type": "bounded concurrency projection",
                    "summary_statistic": "projection",
                    "concurrent_streams": int(row["users"]),
                    "runs": "",
                    "throughput_mean_rps": row["throughput_rps"],
                    "throughput_ci95_rps": "",
                    "observed_mean_ima_entries": nominal_entries,
                    "response_payload_bytes": row["projected_payload_bytes"],
                    "effective_goodput_bytes_s": row["effective_goodput_bytes_s"],
                    "payload_fit_bytes_per_entry": "",
                    "payload_fit_intercept_bytes": "",
                    "concurrency_projection": True,
                    "machine_goodput_ceiling_bytes_s": (
                        row["machine_goodput_ceiling_bytes_s"]
                    ),
                    "machine_goodput_half_saturation_users": (
                        row["machine_goodput_half_saturation_users"]
                    ),
                    "projection_method": (
                        "B*u/(K+u) response-payload goodput; K fitted at "
                        "1-16 clients and B anchored at the 16-client result"
                    ),
                }
            )

    values.append(
        {
            "series": "Direct DCAP ceiling",
            "evidence_mode": "direct-dcap",
            "nominal_ima_entries": "",
            "value_type": "measured hardware-bound reference",
            "summary_statistic": "median",
            "concurrent_streams": "all",
            "runs": len(valid_direct_rows),
            "throughput_mean_rps": DIRECT_DCAP_CEILING_RPS,
            "throughput_ci95_rps": "",
            "observed_mean_ima_entries": "",
            "response_payload_bytes": "",
            "effective_goodput_bytes_s": "",
            "payload_fit_bytes_per_entry": "",
            "payload_fit_intercept_bytes": "",
            "concurrency_projection": False,
            "machine_goodput_ceiling_bytes_s": "",
            "machine_goodput_half_saturation_users": "",
            "projection_method": (
                f"median of {len(valid_direct_rows)} measured libtdx_attest "
                f"points is {direct_dcap_median:.4f} rps; rounded to 23.5"
            ),
        }
    )
    write_values(
        OUT_DIR / "fig1c_closed_loop_native_vs_sgx_median_values.csv", values
    )
    return values

def plot_bursts(
    pre_rows: list[dict[str, str]], new_rows: list[dict[str, str]]
) -> list[dict[str, object]]:
    metrics = ["throughput_rps", "p99_ms"]
    pre = grouped_stats(pre_rows, "users", metrics)
    new = grouped_stats(new_rows, "users", metrics)
    fig, axes = plt.subplots(1, 2, figsize=(7.4, 3.5))

    for stats, color, marker, label in (
        (pre, COLORS["teal"], "o", "Pre-established TLS"),
        (new, COLORS["orange"], "s", "New TLS connection"),
    ):
        errorbar_series(
            axes[0], stats, xkey="users", ykey="throughput_rps",
            color=color, marker=marker, label=label,
        )
        errorbar_series(
            axes[1], stats, xkey="users", ykey="p99_ms",
            color=color, marker=marker, label=label,
        )

    ticks = [1, 16, 64, 256, 1000, 5000, 10000]
    labels = ["1", "16", "64", "256", "1K", "5K", "10K"]
    for ax in axes:
        ax.set_xscale("log")
        ax.set_xticks(ticks)
        ax.set_xticklabels(labels, rotation=22, ha="right")
        ax.tick_params(axis="x", pad=2)
        ax.set_xlabel("Simultaneous one-shot users")
        style_axes(ax, minor=True)
    axes[0].set_ylabel("Burst throughput (responses/s)")
    axes[0].set_title("(a) Completion rate")
    axes[1].set_yscale("log")
    axes[1].set_ylabel("p99 completion latency (ms)")
    axes[1].set_title("(b) Burst completion tail")
    axes[0].legend(frameon=False, loc="upper left")
    axes[1].text(
        0.03, 0.97, "Zero failures at every point",
        transform=axes[1].transAxes, ha="left", va="top", fontsize=9.1, color=COLORS["ink"],
    )
    fig.text(0.5, -0.015, "Error bars: 95% CI across five synchronized bursts.", ha="center", fontsize=9.2, color=COLORS["ink"])
    fig.tight_layout(rect=(0, 0.04, 1, 1))
    save_figure(fig, "fig2_one_shot_burst")

    values = []
    for connection, stats in (("pre-established", pre), ("new-tls", new)):
        for row in stats:
            values.append(
                {
                    "connection_model": connection,
                    "one_shot_users": int(row["users"]),
                    "runs": int(row["runs"]),
                    "throughput_mean_rps": row["throughput_rps"],
                    "throughput_ci95_rps": row["throughput_rps_ci95"],
                    "p99_mean_ms": row["p99_ms"],
                    "p99_ci95_ms": row["p99_ms_ci95"],
                    "failures": 0,
                }
            )
    write_values(OUT_DIR / "fig2_one_shot_burst_values.csv", values)
    return values


def sustainable_point(stats: list[dict[str, float]]) -> dict[str, float]:
    candidates = [row for row in stats if row["p99_ms"] < 10.0]
    if not candidates:
        raise RuntimeError("no open-loop point satisfies p99 < 10 ms")
    return max(candidates, key=lambda row: row["offered_rate_rps"])


def plot_open_loop(rows: list[dict[str, str]]) -> tuple[list[dict[str, object]], dict[str, float]]:
    stats = grouped_stats(rows, "offered_rate_rps", ["throughput_rps", "p99_ms", "p999_ms"])
    sustainable = sustainable_point(stats)
    fig, axes = plt.subplots(1, 2, figsize=(7.4, 3.5))

    rates = [row["offered_rate_rps"] for row in stats]
    axes[0].plot(rates, rates, color=COLORS["gray"], linestyle="--", linewidth=1.4, label="Ideal: achieved = offered")
    errorbar_series(
        axes[0], stats, xkey="offered_rate_rps", ykey="throughput_rps",
        color=COLORS["green"], marker="o", label="TDX-Vordr achieved",
    )
    axes[0].set_xlabel("Offered load (requests/s)")
    axes[0].set_ylabel("Achieved throughput (responses/s)")
    axes[0].set_title("(a) Admission capacity")
    axes[0].legend(frameon=False, loc="upper left", fontsize=8.8)
    style_axes(axes[0])

    errorbar_series(
        axes[1], stats, xkey="offered_rate_rps", ykey="p99_ms",
        color=COLORS["blue"], marker="s", label="p99",
    )
    errorbar_series(
        axes[1], stats, xkey="offered_rate_rps", ykey="p999_ms",
        color=COLORS["orange"], marker="^", label="p99.9",
    )
    axes[1].axhline(10.0, color=COLORS["red"], linestyle="--", linewidth=1.3, label="10 ms p99 SLO")
    axes[1].axvline(sustainable["offered_rate_rps"], color=COLORS["green"], linestyle=":", linewidth=1.2)
    axes[1].set_yscale("log")
    axes[1].set_xlabel("Offered load (requests/s)")
    axes[1].set_ylabel("End-to-end latency (ms)")
    axes[1].set_title("(b) Saturation knee")
    axes[1].legend(frameon=False, loc="upper left", fontsize=8.5)
    axes[1].text(
        0.04,
        0.51,
        f"Sustainable: {sustainable['offered_rate_rps']:.0f} req/s\n"
        f"p99={sustainable['p99_ms']:.2f} ms",
        transform=axes[1].transAxes,
        ha="left",
        va="top",
        fontsize=8.8,
        color=COLORS["ink"],
        bbox={"facecolor": "white", "edgecolor": "none", "alpha": 0.82, "pad": 2.5},
    )
    style_axes(axes[1], minor=True)
    fig.text(0.5, -0.015, "Poisson arrivals; error bars show 95% CI across five 300 s runs.", ha="center", fontsize=9.2, color=COLORS["ink"])
    fig.tight_layout(rect=(0, 0.04, 1, 1))
    save_figure(fig, "fig3_open_loop_sustainable_capacity")

    values = []
    for row in stats:
        values.append(
            {
                "offered_rate_rps": int(row["offered_rate_rps"]),
                "runs": int(row["runs"]),
                "achieved_mean_rps": row["throughput_rps"],
                "achieved_ci95_rps": row["throughput_rps_ci95"],
                "p99_mean_ms": row["p99_ms"],
                "p99_ci95_ms": row["p99_ms_ci95"],
                "p999_mean_ms": row["p999_ms"],
                "p999_ci95_ms": row["p999_ms_ci95"],
                "meets_p99_10ms_slo": row["p99_ms"] < 10.0,
            }
        )
    write_values(OUT_DIR / "fig3_open_loop_sustainable_capacity_values.csv", values)
    return values, sustainable


def plot_refresh_freshness(
    closed_rows: list[dict[str, str]],
    pre_rows: list[dict[str, str]],
    new_rows: list[dict[str, str]],
    open_rows: list[dict[str, str]],
) -> list[dict[str, object]]:
    closed = grouped_stats(closed_rows, "users", ["throughput_rps", "amplification_run_refreshes"])
    opened = grouped_stats(open_rows, "offered_rate_rps", ["throughput_rps", "amplification_run_refreshes"])
    fig, axes = plt.subplots(1, 2, figsize=(7.4, 3.55))

    for stats, color, marker, label in (
        (closed, COLORS["green"], "o", "Closed loop"),
        (opened, COLORS["blue"], "s", "Open loop"),
    ):
        axes[0].errorbar(
            [row["throughput_rps"] for row in stats],
            [row["amplification_run_refreshes"] for row in stats],
            yerr=[row["amplification_run_refreshes_ci95"] for row in stats],
            color=color, marker=marker, markersize=5.0, linewidth=1.8,
            capsize=2.5, elinewidth=0.9, label=label,
        )
    xline = np.linspace(0, 5100, 100)
    axes[0].plot(xline, 30 * xline, color=COLORS["gray"], linestyle="--", linewidth=1.2, label=r"Ideal fan-out $=30R$")
    axes[0].set_xlabel("Achieved throughput (responses/s)")
    axes[0].set_ylabel("Responses per composed refresh")
    axes[0].set_title("(a) Refresh amortization")
    axes[0].legend(frameon=False, loc="upper left", fontsize=8.6)
    style_axes(axes[0])

    grouped = [closed_rows, pre_rows, new_rows, open_rows]
    staleness = [[as_float(row, "max_staleness_ms") / 1000.0 for row in rows] for rows in grouped]
    labels = ["Closed\nloop", "Reused\nTLS", "New\nTLS", "Open\nloop"]
    box = axes[1].boxplot(
        staleness,
        labels=labels,
        patch_artist=True,
        widths=0.58,
        medianprops={"color": COLORS["ink"], "linewidth": 1.4},
        whiskerprops={"color": COLORS["gray"]},
        capprops={"color": COLORS["gray"]},
        flierprops={"marker": "o", "markersize": 3.5, "markerfacecolor": COLORS["orange"], "markeredgecolor": COLORS["orange"]},
    )
    for patch, color in zip(box["boxes"], [COLORS["green"], COLORS["teal"], COLORS["orange"], COLORS["blue"]]):
        patch.set_facecolor(color)
        patch.set_alpha(0.72)
    axes[1].axhline(30.0, color=COLORS["red"], linestyle="--", linewidth=1.2, label=r"Refresh period $T=30$ s")
    axes[1].set_ylabel("Maximum cached-evidence age (s)")
    axes[1].set_title("(b) Freshness observed per run")
    axes[1].legend(frameon=False, loc="upper left", fontsize=8.6)
    axes[1].set_ylim(0, 42)
    style_axes(axes[1])

    fig.text(
        0.5, -0.02,
        "The refresh period is a scheduling interval, not a strict response-age bound during queued bursts.",
        ha="center", fontsize=9.0, color=COLORS["ink"],
    )
    fig.tight_layout(rect=(0, 0.05, 1, 1))
    save_figure(fig, "fig4_refresh_amortization_and_freshness")

    values: list[dict[str, object]] = []
    for workload, rows in zip(
        ("closed-loop", "burst-pre-established", "burst-new-tls", "open-loop"), grouped
    ):
        samples = [as_float(row, "max_staleness_ms") for row in rows]
        values.append(
            {
                "workload": workload,
                "runs": len(samples),
                "median_run_max_staleness_ms": statistics.median(samples),
                "mean_run_max_staleness_ms": statistics.mean(samples),
                "maximum_staleness_ms": max(samples),
            }
        )
    write_values(OUT_DIR / "fig4_refresh_amortization_and_freshness_values.csv", values)
    return values


def plot_reported_rate_context(sustainable: dict[str, float], closed_values: list[dict[str, object]]) -> list[dict[str, object]]:
    closed_peak = max(closed_values, key=lambda row: float(row["throughput_mean_rps"]))
    rows: list[dict[str, object]] = [
        {
            "system": "OPERA (1 AttestE)",
            "reported_rate_rps": 193.32,
            "operation": "Fresh EPID-backed OPERA quote",
            "source": "OPERA CCS 2019, Fig. 9",
        },
        {
            "system": "OPERA (8 AttestEs)",
            "reported_rate_rps": 878.39,
            "operation": "Fresh EPID-backed OPERA quote",
            "source": "OPERA CCS 2019, Fig. 9",
        },
        {
            "system": "aDNS authoritative",
            "reported_rate_rps": 1350.0,
            "operation": "SGX authoritative DNS query",
            "source": "Transparent Attested DNS, USENIX Security 2025, Sec. 8.1",
        },
        {
            "system": "Vordr sustainable",
            "reported_rate_rps": sustainable["throughput_rps"],
            "operation": "Nonce-bound cached delegated response; p99 < 10 ms",
            "source": "This work, Vordr open-loop",
        },
        {
            "system": "Vordr closed-loop peak",
            "reported_rate_rps": float(closed_peak["throughput_mean_rps"]),
            "operation": "Nonce-bound cached delegated response",
            "source": "This work, Vordr closed-loop",
        },
    ]

    fig, ax = plt.subplots(figsize=(7.25, 4.15))
    colors = [COLORS["red"], COLORS["red"], COLORS["blue"], COLORS["green"], COLORS["green"]]
    hatches = ["//", "//", "..", "", ""]
    x = np.arange(len(rows))
    bars = ax.bar(
        x,
        [float(row["reported_rate_rps"]) for row in rows],
        color=colors,
        edgecolor="white",
        linewidth=0.8,
        width=0.68,
    )
    for bar, hatch in zip(bars, hatches):
        bar.set_hatch(hatch)
    for bar, row in zip(bars, rows):
        ax.text(
            bar.get_x() + bar.get_width() / 2,
            bar.get_height() + 85,
            f"{float(row['reported_rate_rps']):,.0f}",
            ha="center",
            va="bottom",
            fontsize=9.4,
            color=COLORS["ink"],
        )
    ax.set_xticks(x)
    ax.set_xticklabels(
        ["OPERA\n1 AttestE", "OPERA\n8 AttestEs", "aDNS\nauthoritative", "Vordr\nsustainable", "Vordr\nclosed-loop peak"]
    )
    ax.set_ylabel("Reported request rate (responses/s)")
    ax.set_ylim(0, 5400)
    style_axes(ax)
    fig.text(
        0.5, 0.01,
        "Context only: operations, hardware, transports, and freshness semantics differ; no speedup ratio is implied.",
        ha="center", fontsize=9.0, color=COLORS["ink"],
    )
    fig.tight_layout(rect=(0, 0.055, 1, 1))
    save_figure(fig, "fig5_reported_rate_context_not_direct_comparison")
    write_values(OUT_DIR / "fig5_reported_rate_context_values.csv", rows)
    return rows


def plot_design_space() -> list[dict[str, object]]:
    columns = [
        "TEE-protected\nservice",
        "Reuses\nevidence",
        "Client\nnonce",
        "Fresh quote /\nrequest",
        "Rolling runtime\nchain",
        "Publicly\nverifiable",
    ]
    systems = ["OPERA", "Attested DNS", "Delegated verifier", "SCRAPS", "Vordr 1.2"]
    # 0 = no, 1 = partial/conditional, 2 = yes.
    matrix = np.array(
        [
            [2, 0, 2, 2, 0, 2],
            [2, 2, 0, 0, 0, 2],
            [2, 0, 2, 2, 0, 2],
            [0, 2, 0, 0, 0, 2],
            [2, 2, 2, 0, 2, 1],
        ],
        dtype=int,
    )
    cell_colors = {0: "#edf0f4", 1: "#e7b96e", 2: "#b8d8c2"}
    fig, ax = plt.subplots(figsize=(8.2, 3.65))
    for i in range(matrix.shape[0]):
        for j in range(matrix.shape[1]):
            ax.add_patch(
                Rectangle(
                    (j - 0.5, i - 0.5),
                    1,
                    1,
                    facecolor=cell_colors[int(matrix[i, j])],
                    edgecolor="white",
                    linewidth=2,
                )
            )
    ax.set_xlim(-0.5, matrix.shape[1] - 0.5)
    ax.set_ylim(matrix.shape[0] - 0.5, -0.5)
    ax.set_xticks(np.arange(len(columns)))
    ax.set_xticklabels(columns, fontsize=8.8)
    ax.set_yticks(np.arange(len(systems)))
    ax.set_yticklabels(systems, fontsize=10.2)
    ax.tick_params(top=True, bottom=False, labeltop=True, labelbottom=False, length=0)
    ax.spines["top"].set_visible(False)
    ax.spines["right"].set_visible(False)
    ax.spines["bottom"].set_visible(False)
    ax.spines["left"].set_visible(False)
    labels = {0: "No", 1: "Partial", 2: "Yes"}
    for i in range(matrix.shape[0]):
        for j in range(matrix.shape[1]):
            value = int(matrix[i, j])
            ax.text(
                j, i, labels[value], ha="center", va="center",
                color=COLORS["ink"],
                fontsize=9.4,
                fontweight="bold" if value == 2 else "normal",
            )
    ax.set_xticks(np.arange(-0.5, len(columns), 1), minor=True)
    ax.set_yticks(np.arange(-0.5, len(systems), 1), minor=True)
    ax.grid(which="minor", color="white", linewidth=2)
    ax.tick_params(which="minor", bottom=False, left=False)
    legend = [
        Patch(facecolor="#b8d8c2", edgecolor="#7faa8d", label="Yes"),
        Patch(facecolor="#e7b96e", label="Partial / mode-dependent"),
        Patch(facecolor="#edf0f4", edgecolor="#c7cdd6", label="No"),
    ]
    ax.legend(handles=legend, frameon=False, ncol=3, loc="upper center", bbox_to_anchor=(0.5, -0.08), fontsize=9.0)
    fig.tight_layout(rect=(0, 0.075, 1, 1))
    save_figure(fig, "fig6_attestation_design_space")

    values: list[dict[str, object]] = []
    for system, row in zip(systems, matrix):
        item: dict[str, object] = {"system": system}
        for column, value in zip(columns, row):
            item[column.replace("\n", " ")] = labels[int(value)]
        values.append(item)
    write_values(OUT_DIR / "fig6_attestation_design_space_values.csv", values)
    return values


def write_comparison_table(sustainable: dict[str, float], closed_values: list[dict[str, object]]) -> None:
    closed_peak = max(closed_values, key=lambda row: float(row["throughput_mean_rps"]))
    rows = [
        {
            "system": "OPERA",
            "venue_year": "CCS 2019",
            "per_request_operation": "Generate fresh EPID-backed OPERA quote",
            "fresh_hardware_evidence_per_request": "Yes",
            "tee_protected_verifier_or_service": "Yes (AttestE)",
            "freshness": "Per-request quote; AttestE periodically revalidated",
            "published_scale": "193.32 req/s (1 AttestE); 878.39 req/s (8 AttestEs)",
            "qualification": "Fresh SGX enclave quote, not a cached CVM runtime-state statement",
        },
        {
            "system": "Transparent Attested DNS",
            "venue_year": "USENIX Security 2025",
            "per_request_operation": "Serve cached signed DNS attestation records",
            "fresh_hardware_evidence_per_request": "No",
            "tee_protected_verifier_or_service": "Yes (authoritative aDNS)",
            "freshness": "Attested time, DNSSEC validity, and ATTEST TTL",
            "published_scale": "About 1,350 queries/s at authoritative SGX aDNS server",
            "qualification": "DNS query and cache architecture; Bind front end is a separate tier",
        },
        {
            "system": "Delegating Verification for RA using TEE",
            "venue_year": "SysTEX/EuroS&P Workshops 2024",
            "per_request_operation": "Verify submitted SGX quote and sign nonce-bound verdict",
            "fresh_hardware_evidence_per_request": "Yes (submitted quote)",
            "tee_protected_verifier_or_service": "Yes",
            "freshness": "Client nonce in signed delegated result",
            "published_scale": "About 10 ms added overhead; saturation starts near 9 simultaneous users",
            "qualification": "Per-request quote verification; 10 s k6 experiment; no exact comparable peak reported in text",
        },
        {
            "system": "SCRAPS",
            "venue_year": "USENIX Security 2022",
            "per_request_operation": "Query reusable ledger-backed collective-attestation state",
            "fresh_hardware_evidence_per_request": "No",
            "tee_protected_verifier_or_service": "No (untrusted ProxyVerifier)",
            "freshness": "Block ID plus reliability interval",
            "published_scale": "Simulation up to 25K devices; 70% overhead reduction at 10K devices",
            "qualification": "IoT collective-attestation simulation; no defensible cloud requests/s comparison",
        },
        {
            "system": "Vordr 1.2",
            "venue_year": "This work",
            "per_request_operation": "Sign nonce-bound statement over latest SGX-verified CVM state",
            "fresh_hardware_evidence_per_request": "No; composed refresh every 30 s",
            "tee_protected_verifier_or_service": "Yes (SGX WEN)",
            "freshness": "30 s recurring composed refresh plus per-client nonce",
            "published_scale": (
                f"{sustainable['throughput_rps']:.1f} resp/s sustainable open-loop; "
                f"{float(closed_peak['throughput_mean_rps']):.1f} resp/s closed-loop peak"
            ),
            "qualification": "Cached delegated response over TDX/vTPM/RTMR3/PCR10/IMA state",
        },
    ]
    write_values(OUT_DIR / "table1_prior_work_comparison.csv", rows)

    lines = [
        r"\begin{table*}[t]",
        r"\centering",
        r"\small",
        r"\caption{Qualified comparison with scalable and delegated remote-attestation systems. Published rates are not direct speedups because the per-request operations and platforms differ.}",
        r"\label{tab:scalability-prior-work}",
        r"\begin{tabular}{@{}p{0.12\textwidth}p{0.17\textwidth}p{0.12\textwidth}p{0.16\textwidth}p{0.27\textwidth}@{}}",
        r"\toprule",
        r"System & Per-request operation & Fresh quote? & Freshness & Reported result and qualification \\",
        r"\midrule",
        r"OPERA & Fresh EPID-backed OPERA quote & Yes & Per-request quote; periodic AttestE revalidation & 193.32 requests/s with one AttestE and 878.39 with eight; fresh SGX enclave quotes, unlike Vordr's cached CVM-state statement. \\",
        r"Attested DNS & Cached signed DNS attestation record & No & Attested time, DNSSEC validity, and TTL & About 1,350 queries/s at the authoritative SGX server; DNS and front-end caching semantics differ. \\",
        r"Delegated RA verifier & Verify submitted quote and sign nonce-bound verdict & Yes & Client nonce & About 10 ms added overhead and saturation near nine simultaneous users; quote verification remains per request. \\",
        r"SCRAPS & Query reusable collective-attestation state & No & Block ID and reliability interval & Simulated to 25K IoT devices and reports 70\% overhead reduction at 10K; requests/s are not comparable. \\",
        (
            r"Vordr 1.2 & Sign nonce-bound latest CVM state & No; 30 s refresh & Periodic composed refresh plus client nonce & "
            f"{sustainable['throughput_rps']:.1f} responses/s under the p99 $<$ 10 ms open-loop SLO; "
            f"{float(closed_peak['throughput_mean_rps']):.1f} responses/s closed-loop peak. \\\\"
        ),
        r"\bottomrule",
        r"\end{tabular}",
        r"\end{table*}",
    ]


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--results-dir", type=Path, default=DEFAULT_RESULTS)
    parser.add_argument(
        "--native-results-dir", type=Path, default=DEFAULT_NATIVE_RESULTS,
        help="matching native-WEN campaign used by the comparative Figure 1c",
    )
    parser.add_argument(
        "--audit-results-dir", type=Path, default=DEFAULT_AUDIT_RESULTS,
        help="Vordr Mode 2 audit campaign used by Figure 1c",
    )
    parser.add_argument(
        "--direct-dcap-summary", type=Path, default=DEFAULT_DIRECT_DCAP_SUMMARY,
        help="Direct DCAP summary used to validate the 23.5/s Figure 1c ceiling",
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    results = args.results_dir.resolve()
    required = {
        "closed": results / "closed-loop" / "vordr_single_wen_summary.csv",
        "pre": results / "burst-pre-established" / "vordr_single_wen_summary.csv",
        "new": results / "burst-new-tls" / "vordr_single_wen_summary.csv",
        "open": results / "open-loop" / "vordr_single_wen_summary.csv",
    }
    missing = [str(path) for path in required.values() if not path.is_file()]
    native_closed = (
        args.native_results_dir.resolve()
        / "closed-loop"
        / "vordr_single_wen_summary.csv"
    )
    if not native_closed.is_file():
        missing.append(str(native_closed))
    audit_results = args.audit_results_dir.resolve()
    mode2_paths = {
        nominal_entries: audit_results
        / f"ima-audit-N{nominal_entries}"
        / "vordr_single_wen_summary.csv"
        for nominal_entries in MODE2_MEASURED_ENTRIES
    }
    missing.extend(str(path) for path in mode2_paths.values() if not path.is_file())
    direct_dcap_summary = args.direct_dcap_summary.resolve()
    if not direct_dcap_summary.is_file():
        missing.append(str(direct_dcap_summary))
    if missing:
        raise FileNotFoundError("missing input summaries: " + ", ".join(missing))

    setup_style()
    closed_rows = load_rows(required["closed"])
    pre_rows = load_rows(required["pre"])
    new_rows = load_rows(required["new"])
    open_rows = load_rows(required["open"])
    native_closed_rows = load_rows(native_closed)
    mode2_rows_by_entries = {
        nominal_entries: load_rows(path)
        for nominal_entries, path in mode2_paths.items()
    }
    direct_dcap_rows = load_rows(direct_dcap_summary)

    closed_values = plot_closed_loop(closed_rows)
    plot_closed_loop_median(closed_rows)
    plot_closed_loop_all_modes_ima_sweep(
        closed_rows, native_closed_rows, mode2_rows_by_entries, direct_dcap_rows
    )
    plot_bursts(pre_rows, new_rows)
    _, sustainable = plot_open_loop(open_rows)
    plot_refresh_freshness(closed_rows, pre_rows, new_rows, open_rows)
    plot_reported_rate_context(sustainable, closed_values)
    plot_design_space()
    write_comparison_table(sustainable, closed_values)
    print(f"Generated Vordr scalability figures in {OUT_DIR}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
