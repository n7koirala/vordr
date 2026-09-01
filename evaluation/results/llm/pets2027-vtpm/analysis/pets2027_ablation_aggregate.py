#!/usr/bin/env python3
"""
PETS 2027 ablation aggregation.

Reads the two Aug 3 2026 ablation campaigns (Phi-3 + Llama), keyed on the
new (log_size, interleave) dimensions, and folds in the pre-existing
cold-noupd cells from the initial matrix so the 2x2 grid is complete.

Emits
  - ablation_all_runs.csv  — one row per (model, condition, log_size, interleave, repeat)
  - ablation_summary.json  — per (model, condition, log_size, interleave) mean+std of key metrics
  - ablation_round_stats.csv — per-cell per-round timing + IMA growth (long form)
"""
from __future__ import annotations

import csv
import json
import statistics
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

# Ablation campaign roots (Aug 3 2026, one per wave)
ABLATION = {
    "phi3-mini":  ROOT / "ablation-20260803T014721Z" / "phi3-mini",
    "llama31-8b": ROOT / "ablation-llama-20260803T234325Z" / "llama31-8b",
}

# Pre-existing cold-noupd cells (Aug 1-2 2026) — folded in so the 2x2 grid is complete
PRIOR_TDX = {
    "phi3-mini":  ROOT / "overnight-phi3-20260731T235829Z"          / "phi3-mini",
    "llama31-8b": ROOT / "phi3-completed-llama31-20260801T212420Z"  / "llama31-8b",
}
PRIOR_NATIVE = ROOT / "native-20260802T175843Z"
PRIOR_NATIVE_BASES = {
    "phi3-mini":  PRIOR_NATIVE / "phi3-mini",
    "llama31-8b": PRIOR_NATIVE / "llama31-8b",
}
PRIOR_REPEATS = (1, 2, 3)

COMBOS = [
    ("cold", "no-updates",   "cold-no-updates"),
    ("cold", "with-updates", "cold-with-updates"),
    ("warm", "no-updates",   "warm-no-updates"),
    ("warm", "with-updates", "warm-with-updates"),
]
AB_REPEATS = (1, 2)
AB_EPOCH_S = 30      # tdx-vordr ablation uses only T=30s / SGX mode
AB_MODE = "sgx"


def fnum(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


def load_attest(path: Path):
    with path.open() as fh:
        return list(csv.DictReader(fh))


def load_json(path: Path) -> dict:
    return json.load(path.open())


def cell_median(rows, key: str, phase: str = "measurement"):
    vals = [fnum(r[key]) for r in rows if r["phase"] == phase and fnum(r[key]) is not None]
    return statistics.median(vals) if vals else None


def mean_std(xs):
    xs = [x for x in xs if x is not None]
    if not xs:
        return None, None, 0
    m = statistics.mean(xs)
    s = statistics.pstdev(xs) if len(xs) > 1 else 0.0
    return m, s, len(xs)


def ablation_cell_dir(model: str, condition: str, log_size: str, interleave: str, repeat: int) -> Path:
    base = ABLATION[model]
    combo_dir = f"{log_size}-{interleave}"
    if condition == "native":
        return base / "native" / combo_dir / "T-inf" / f"repeat-{repeat}"
    if condition == "tdx-only":
        return base / "tdx-only" / combo_dir / "T-inf" / f"repeat-{repeat}"
    if condition == "tdx-vordr":
        return base / "tdx-vordr" / combo_dir / f"T-{AB_EPOCH_S}s-{AB_MODE}" / f"repeat-{repeat}"
    raise ValueError(condition)


def prior_cell_dir(model: str, condition: str, mode: str | None, epoch: int | None, repeat: int) -> Path:
    """Pre-ablation (cold, no-updates) cells. Kept in the original layout."""
    if condition == "native":
        return PRIOR_NATIVE_BASES[model] / "native" / "T-inf" / f"repeat-{repeat}"
    base = PRIOR_TDX[model]
    if condition == "tdx-only":
        return base / "tdx-only" / "T-inf" / f"repeat-{repeat}"
    return base / "tdx-vordr" / mode / f"T-{epoch}s" / f"repeat-{repeat}"


def load_vllm_from(cell: Path) -> dict:
    return load_json(cell / "vllm.json")


def load_updates(cell: Path):
    p = cell / "updates.csv"
    if not p.exists():
        return []
    with p.open() as fh:
        return list(csv.DictReader(fh))


VLLM_KEYS = (
    "completed", "output_throughput", "request_throughput",
    "median_ttft_ms", "median_tpot_ms", "p99_ttft_ms", "p99_tpot_ms",
    "total_input_tokens", "total_output_tokens",
)

TIMING_KEYS = (
    "wall_ms", "t_response_receive_ms",
    "t_server_ima_extract_ms", "t_server_rtmr_extend_ms",
    "t_server_vtpm_quote_ms", "t_server_tdx_quote_ms",
    "t_wen_dcap_verify_ms", "t_wen_runtime_verify_ms",
    "t_wen_checkpoint_commit_ms",
)


def build_all_runs(out_path: Path):
    fieldnames = [
        "model", "condition", "log_size", "interleave", "repeat",
        "campaign_id", "epoch_sec", "mode", "duration_sec",
        "baseline_wall_ms", "measured_rounds",
        "med_wall_ms", "med_response_receive_ms",
        "med_server_ima_extract_ms", "med_server_rtmr_extend_ms",
        "med_server_vtpm_quote_ms", "med_server_tdx_quote_ms",
        "med_wen_dcap_verify_ms", "med_wen_runtime_verify_ms",
        "med_wen_checkpoint_commit_ms",
        "final_ima_total", "sum_ima_delta_entries",
        "n_update_events", "n_update_events_ok",
    ] + [f"vllm_{k}" for k in VLLM_KEYS]

    rows = []
    for model in ABLATION:
        # --- new ablation cells ---
        for log_size, interleave, _ in COMBOS:
            if log_size == "cold" and interleave == "no-updates":
                continue      # not produced in the ablation campaign; folded in below
            for cond in ("native", "tdx-only", "tdx-vordr"):
                if cond == "native" and log_size == "warm":
                    continue   # native skips warm (§13.2 decision)
                for r in AB_REPEATS:
                    cell = ablation_cell_dir(model, cond, log_size, interleave, r)
                    if not (cell / "run.json").exists():
                        continue
                    run = load_json(cell / "run.json")
                    row = {
                        "model": model,
                        "condition": cond,
                        "log_size": log_size,
                        "interleave": interleave,
                        "repeat": r,
                        "campaign_id": run.get("campaign_id"),
                        "epoch_sec": run.get("epoch_sec"),
                        "mode": run.get("verifier_environment"),
                        "duration_sec": run.get("duration_sec"),
                    }
                    vll = load_vllm_from(cell)
                    for k in VLLM_KEYS:
                        row[f"vllm_{k}"] = vll.get(k)
                    ups = load_updates(cell)
                    row["n_update_events"] = len(ups)
                    row["n_update_events_ok"] = sum(1 for u in ups if u.get("ok") == "True")
                    if cond == "tdx-vordr":
                        att = load_attest(cell / "attestations.csv")
                        baseline = [fnum(x["wall_ms"]) for x in att if x["phase"] == "baseline"]
                        row["baseline_wall_ms"] = baseline[0] if baseline else None
                        summ = load_json(cell / "attestation_summary.json")
                        row["measured_rounds"] = summ.get("measured_rounds") or summ.get("measured_rounds")
                        for k in TIMING_KEYS:
                            key = f"med_{k[2:] if k.startswith('t_') else k}"
                            row[key] = cell_median(att, k)
                        meas = [x for x in att if x["phase"] == "measurement"]
                        totals = [fnum(x.get("ima_total_count")) for x in meas]
                        totals = [t for t in totals if t is not None]
                        row["final_ima_total"] = totals[-1] if totals else None
                        deltas = [fnum(x.get("ima_agent_delta_entries")) for x in meas]
                        row["sum_ima_delta_entries"] = sum(d for d in deltas if d is not None) or None
                    rows.append(row)

        # --- fold in pre-existing cold-noupd cells ---
        for cond in ("native", "tdx-only", "tdx-vordr"):
            if cond == "tdx-vordr":
                for r in PRIOR_REPEATS:
                    cell = prior_cell_dir(model, "tdx-vordr", AB_MODE, AB_EPOCH_S, r)
                    if not (cell / "run.json").exists():
                        continue
                    run = load_json(cell / "run.json")
                    row = {
                        "model": model,
                        "condition": cond,
                        "log_size": "cold",
                        "interleave": "no-updates",
                        "repeat": r,
                        "campaign_id": run.get("campaign_id"),
                        "epoch_sec": run.get("epoch_sec"),
                        "mode": run.get("verifier_environment"),
                        "duration_sec": run.get("duration_sec"),
                    }
                    vll = load_vllm_from(cell)
                    for k in VLLM_KEYS:
                        row[f"vllm_{k}"] = vll.get(k)
                    att = load_attest(cell / "attestations.csv")
                    baseline = [fnum(x["wall_ms"]) for x in att if x["phase"] == "baseline"]
                    row["baseline_wall_ms"] = baseline[0] if baseline else None
                    for k in TIMING_KEYS:
                        key = f"med_{k[2:] if k.startswith('t_') else k}"
                        row[key] = cell_median(att, k)
                    meas = [x for x in att if x["phase"] == "measurement"]
                    totals = [fnum(x.get("ima_total_count")) for x in meas]
                    totals = [t for t in totals if t is not None]
                    row["final_ima_total"] = totals[-1] if totals else None
                    deltas = [fnum(x.get("ima_agent_delta_entries")) for x in meas]
                    row["sum_ima_delta_entries"] = sum(d for d in deltas if d is not None) or None
                    row["n_update_events"] = 0
                    row["n_update_events_ok"] = 0
                    rows.append(row)
            else:
                for r in PRIOR_REPEATS:
                    cell = prior_cell_dir(model, cond, None, None, r)
                    if not (cell / "run.json").exists():
                        continue
                    run = load_json(cell / "run.json")
                    row = {
                        "model": model,
                        "condition": cond,
                        "log_size": "cold",
                        "interleave": "no-updates",
                        "repeat": r,
                        "campaign_id": run.get("campaign_id"),
                        "epoch_sec": None,
                        "mode": None,
                        "duration_sec": run.get("duration_sec"),
                    }
                    vll = load_vllm_from(cell)
                    for k in VLLM_KEYS:
                        row[f"vllm_{k}"] = vll.get(k)
                    row["n_update_events"] = 0
                    row["n_update_events_ok"] = 0
                    rows.append(row)

    with out_path.open("w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=fieldnames, extrasaction="ignore")
        w.writeheader()
        for r in rows:
            w.writerow(r)
    print(f"wrote {out_path}  ({len(rows)} rows)")
    return rows


def build_summary(rows, out_path: Path):
    """Per (model, condition, log_size, interleave) mean+std of key metrics."""
    grouped: dict = {}
    for row in rows:
        k = (row["model"], row["condition"], row["log_size"], row["interleave"])
        grouped.setdefault(k, []).append(row)

    summary: dict = {}
    for (model, cond, ls, iv), cell_rows in grouped.items():
        m_block = summary.setdefault(model, {}).setdefault(cond, {}).setdefault(ls, {})
        entry = {"n_cells": len(cell_rows), "repeats": [r["repeat"] for r in cell_rows]}
        for k in VLLM_KEYS:
            vals = [r[f"vllm_{k}"] for r in cell_rows]
            m, s, n = mean_std(vals)
            entry[f"vllm_{k}"] = {"mean": m, "std": s, "n": n, "values": vals}
        # tdx-vordr-only extras
        if cond == "tdx-vordr":
            for k in TIMING_KEYS:
                key = f"med_{k[2:] if k.startswith('t_') else k}"
                vals = [r.get(key) for r in cell_rows]
                m, s, n = mean_std(vals)
                entry[key] = {"mean": m, "std": s, "n": n, "values": vals}
            for k in ("baseline_wall_ms", "final_ima_total", "sum_ima_delta_entries"):
                vals = [r.get(k) for r in cell_rows]
                m, s, n = mean_std(vals)
                entry[k] = {"mean": m, "std": s, "n": n, "values": vals}
        m_block[iv] = entry

    out_path.write_text(json.dumps(summary, indent=2, default=str))
    print(f"wrote {out_path}")
    return summary


def build_round_stats(out_path: Path):
    """Long-form per-round table for tdx-vordr ablation cells + prior cold-noupd."""
    fieldnames = ["model", "condition", "log_size", "interleave", "repeat",
                  "round_idx", "phase", "wall_ms",
                  "ima_total_count", "ima_agent_delta_entries",
                  "t_wen_runtime_verify_ms", "t_wen_checkpoint_commit_ms",
                  "t_server_ima_extract_ms", "t_response_receive_ms"]
    rows = []
    for model in ABLATION:
        # New ablation tdx-vordr cells
        for log_size, interleave, _ in COMBOS:
            if log_size == "cold" and interleave == "no-updates":
                continue
            for r in AB_REPEATS:
                cell = ablation_cell_dir(model, "tdx-vordr", log_size, interleave, r)
                p = cell / "attestations.csv"
                if not p.exists():
                    continue
                for a in load_attest(p):
                    rows.append({
                        "model": model, "condition": "tdx-vordr",
                        "log_size": log_size, "interleave": interleave, "repeat": r,
                        "round_idx": a.get("round_idx"),
                        "phase": a.get("phase"),
                        "wall_ms": a.get("wall_ms"),
                        "ima_total_count": a.get("ima_total_count"),
                        "ima_agent_delta_entries": a.get("ima_agent_delta_entries"),
                        "t_wen_runtime_verify_ms": a.get("t_wen_runtime_verify_ms"),
                        "t_wen_checkpoint_commit_ms": a.get("t_wen_checkpoint_commit_ms"),
                        "t_server_ima_extract_ms": a.get("t_server_ima_extract_ms"),
                        "t_response_receive_ms": a.get("t_response_receive_ms"),
                    })
        # Prior cold-noupd tdx-vordr cells
        for r in PRIOR_REPEATS:
            cell = prior_cell_dir(model, "tdx-vordr", AB_MODE, AB_EPOCH_S, r)
            p = cell / "attestations.csv"
            if not p.exists():
                continue
            for a in load_attest(p):
                rows.append({
                    "model": model, "condition": "tdx-vordr",
                    "log_size": "cold", "interleave": "no-updates", "repeat": r,
                    "round_idx": a.get("round_idx"),
                    "phase": a.get("phase"),
                    "wall_ms": a.get("wall_ms"),
                    "ima_total_count": a.get("ima_total_count"),
                    "ima_agent_delta_entries": a.get("ima_agent_delta_entries"),
                    "t_wen_runtime_verify_ms": a.get("t_wen_runtime_verify_ms"),
                    "t_wen_checkpoint_commit_ms": a.get("t_wen_checkpoint_commit_ms"),
                    "t_server_ima_extract_ms": a.get("t_server_ima_extract_ms"),
                    "t_response_receive_ms": a.get("t_response_receive_ms"),
                })

    with out_path.open("w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=fieldnames)
        w.writeheader()
        for row in rows:
            w.writerow(row)
    print(f"wrote {out_path}  ({len(rows)} rows)")


def main():
    analysis_dir = Path(__file__).parent
    rows = build_all_runs(analysis_dir / "ablation_all_runs.csv")
    build_summary(rows, analysis_dir / "ablation_summary.json")
    build_round_stats(analysis_dir / "ablation_round_stats.csv")


if __name__ == "__main__":
    main()
