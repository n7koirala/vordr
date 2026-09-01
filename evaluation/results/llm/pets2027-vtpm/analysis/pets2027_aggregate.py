#!/usr/bin/env python3
"""
PETS 2027 aggregation — Phi-3 Mini + Llama 3.1 8B AWQ campaigns.

Reads per-cell attestation + vLLM artifacts, computes per-cell medians of
per-round timings and per-condition mean+std across repeats (n=3), and emits:

  - all_runs.csv       one row per (model, condition, mode, epoch, repeat)
  - summary.json       aggregated per-condition mean+std for all key metrics
  - cross_model.csv    SGX enclave tax per epoch per model
  - phase_breakdown_T30.csv   per-phase mean+std at T=30 s for both modes/models
"""
from __future__ import annotations

import csv
import json
import os
import statistics
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

# tdx-vordr + tdx-only cells live in the per-model TDX campaigns
CAMPAIGNS = {
    "phi3-mini":  ROOT / "overnight-phi3-20260731T235829Z"     / "phi3-mini",
    "llama31-8b": ROOT / "phi3-completed-llama31-20260801T212420Z" / "llama31-8b",
}
# native cells live under a single native campaign
NATIVE_CAMPAIGN = ROOT / "native-20260802T175843Z"
NATIVE_BASES = {
    "phi3-mini":  NATIVE_CAMPAIGN / "phi3-mini",
    "llama31-8b": NATIVE_CAMPAIGN / "llama31-8b",
}
EPOCHS = (15, 30, 60, 300)
REPEATS = (1, 2, 3)
MODES = ("sgx", "python")

TIMING_KEYS = (
    "wall_ms",
    "t_response_receive_ms",
    "t_server_ima_extract_ms",
    "t_server_rtmr_extend_ms",
    "t_server_vtpm_quote_ms",
    "t_server_tdx_quote_ms",
    "t_wen_dcap_verify_ms",
    "t_wen_runtime_verify_ms",
    "t_wen_checkpoint_commit_ms",
)


def fnum(x: str):
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


def load_attest(base: Path, mode: str, epoch: int, repeat: int):
    p = base / "tdx-vordr" / mode / f"T-{epoch}s" / f"repeat-{repeat}" / "attestations.csv"
    with p.open() as fh:
        return list(csv.DictReader(fh))


def load_summary(base: Path, mode: str, epoch: int, repeat: int) -> dict:
    p = base / "tdx-vordr" / mode / f"T-{epoch}s" / f"repeat-{repeat}" / "attestation_summary.json"
    return json.load(p.open())


def load_vllm(base: Path, condition: str, mode: str | None, epoch: int | None, repeat: int) -> dict:
    if condition == "tdx-only":
        p = base / "tdx-only" / "T-inf" / f"repeat-{repeat}" / "vllm.json"
    elif condition == "native":
        p = base / "native" / "T-inf" / f"repeat-{repeat}" / "vllm.json"
    else:
        p = base / "tdx-vordr" / mode / f"T-{epoch}s" / f"repeat-{repeat}" / "vllm.json"
    return json.load(p.open())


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


# --------------------------------------------------------------------------- #
# Build all_runs.csv — one row per run
# --------------------------------------------------------------------------- #
def build_all_runs(out_path: Path):
    fieldnames = [
        "model", "condition", "mode", "epoch_sec", "repeat",
        "measured_rounds", "baseline_wall_ms",
        "med_wall_ms", "med_response_receive_ms",
        "med_server_ima_extract_ms", "med_server_rtmr_extend_ms",
        "med_server_vtpm_quote_ms", "med_server_tdx_quote_ms",
        "med_wen_dcap_verify_ms", "med_wen_runtime_verify_ms",
        "med_wen_checkpoint_commit_ms",
        "vllm_completed", "vllm_output_throughput", "vllm_request_throughput",
        "vllm_median_ttft_ms", "vllm_median_tpot_ms",
        "vllm_p99_ttft_ms", "vllm_p99_tpot_ms",
        "vllm_total_input_tokens", "vllm_total_output_tokens",
    ]

    rows_out = []
    for model, base in CAMPAIGNS.items():
        # tdx-vordr rows
        for mode in MODES:
            for T in EPOCHS:
                for r in REPEATS:
                    att = load_attest(base, mode, T, r)
                    summ = load_summary(base, mode, T, r)
                    vll = load_vllm(base, "tdx-vordr", mode, T, r)
                    baseline = [fnum(row["wall_ms"]) for row in att if row["phase"] == "baseline"]
                    row = {
                        "model": model,
                        "condition": "tdx-vordr",
                        "mode": mode,
                        "epoch_sec": T,
                        "repeat": r,
                        "measured_rounds": summ.get("measured_rounds"),
                        "baseline_wall_ms": baseline[0] if baseline else None,
                        "vllm_completed": vll.get("completed"),
                        "vllm_output_throughput": vll.get("output_throughput"),
                        "vllm_request_throughput": vll.get("request_throughput"),
                        "vllm_median_ttft_ms": vll.get("median_ttft_ms"),
                        "vllm_median_tpot_ms": vll.get("median_tpot_ms"),
                        "vllm_p99_ttft_ms": vll.get("p99_ttft_ms"),
                        "vllm_p99_tpot_ms": vll.get("p99_tpot_ms"),
                        "vllm_total_input_tokens": vll.get("total_input_tokens"),
                        "vllm_total_output_tokens": vll.get("total_output_tokens"),
                    }
                    for k in TIMING_KEYS:
                        row[f"med_{k[2:] if k.startswith('t_') else k}"] = cell_median(att, k)
                    rows_out.append(row)

        # tdx-only rows
        for r in REPEATS:
            vll = load_vllm(base, "tdx-only", None, None, r)
            rows_out.append({
                "model": model,
                "condition": "tdx-only",
                "mode": None,
                "epoch_sec": None,
                "repeat": r,
                "vllm_completed": vll.get("completed"),
                "vllm_output_throughput": vll.get("output_throughput"),
                "vllm_request_throughput": vll.get("request_throughput"),
                "vllm_median_ttft_ms": vll.get("median_ttft_ms"),
                "vllm_median_tpot_ms": vll.get("median_tpot_ms"),
                "vllm_p99_ttft_ms": vll.get("p99_ttft_ms"),
                "vllm_p99_tpot_ms": vll.get("p99_tpot_ms"),
                "vllm_total_input_tokens": vll.get("total_input_tokens"),
                "vllm_total_output_tokens": vll.get("total_output_tokens"),
            })

        # native rows (from separate native campaign)
        native_base = NATIVE_BASES.get(model)
        if native_base and native_base.exists():
            for r in REPEATS:
                vll = load_vllm(native_base, "native", None, None, r)
                rows_out.append({
                    "model": model,
                    "condition": "native",
                    "mode": None,
                    "epoch_sec": None,
                    "repeat": r,
                    "vllm_completed": vll.get("completed"),
                    "vllm_output_throughput": vll.get("output_throughput"),
                    "vllm_request_throughput": vll.get("request_throughput"),
                    "vllm_median_ttft_ms": vll.get("median_ttft_ms"),
                    "vllm_median_tpot_ms": vll.get("median_tpot_ms"),
                    "vllm_p99_ttft_ms": vll.get("p99_ttft_ms"),
                    "vllm_p99_tpot_ms": vll.get("p99_tpot_ms"),
                    "vllm_total_input_tokens": vll.get("total_input_tokens"),
                    "vllm_total_output_tokens": vll.get("total_output_tokens"),
                })

    with out_path.open("w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=fieldnames, extrasaction="ignore")
        w.writeheader()
        for row in rows_out:
            w.writerow(row)
    print(f"wrote {out_path}  ({len(rows_out)} rows)")


# --------------------------------------------------------------------------- #
# summary.json — per-condition mean+std across repeats
# --------------------------------------------------------------------------- #
def build_summary(out_path: Path):
    summary: dict = {}
    for model, base in CAMPAIGNS.items():
        model_block: dict = {"tdx-vordr": {}, "tdx-only": {}}

        for mode in MODES:
            model_block["tdx-vordr"][mode] = {}
            for T in EPOCHS:
                per_key: dict = {}
                for key in TIMING_KEYS:
                    cell_meds = [cell_median(load_attest(base, mode, T, r), key)
                                 for r in REPEATS]
                    m, s, n = mean_std(cell_meds)
                    per_key[key] = {"mean": m, "std": s, "n": n, "values": cell_meds}
                # baselines
                baseline_vals = []
                for r in REPEATS:
                    rows = load_attest(base, mode, T, r)
                    b = [fnum(row["wall_ms"]) for row in rows if row["phase"] == "baseline"]
                    if b:
                        baseline_vals.append(b[0])
                bm, bs, bn = mean_std(baseline_vals)
                per_key["baseline_wall_ms"] = {"mean": bm, "std": bs, "n": bn, "values": baseline_vals}

                # vllm
                for vk in ("output_throughput", "request_throughput",
                           "median_ttft_ms", "median_tpot_ms",
                           "p99_ttft_ms", "p99_tpot_ms"):
                    vals = [load_vllm(base, "tdx-vordr", mode, T, r).get(vk) for r in REPEATS]
                    m, s, n = mean_std(vals)
                    per_key[f"vllm_{vk}"] = {"mean": m, "std": s, "n": n, "values": vals}

                model_block["tdx-vordr"][mode][f"T{T}"] = per_key

        # tdx-only
        tdx_only: dict = {}
        for vk in ("output_throughput", "request_throughput",
                   "median_ttft_ms", "median_tpot_ms",
                   "p99_ttft_ms", "p99_tpot_ms"):
            vals = [load_vllm(base, "tdx-only", None, None, r).get(vk) for r in REPEATS]
            m, s, n = mean_std(vals)
            tdx_only[f"vllm_{vk}"] = {"mean": m, "std": s, "n": n, "values": vals}
        model_block["tdx-only"] = tdx_only

        # native (from separate native campaign)
        native_base = NATIVE_BASES.get(model)
        if native_base and native_base.exists():
            native: dict = {}
            for vk in ("output_throughput", "request_throughput",
                       "median_ttft_ms", "median_tpot_ms",
                       "p99_ttft_ms", "p99_tpot_ms"):
                vals = [load_vllm(native_base, "native", None, None, r).get(vk) for r in REPEATS]
                m, s, n = mean_std(vals)
                native[f"vllm_{vk}"] = {"mean": m, "std": s, "n": n, "values": vals}
            model_block["native"] = native

            # Cost-of-confidential-execution deltas (native vs tdx-only)
            deltas: dict = {}
            for vk in ("output_throughput", "median_ttft_ms", "median_tpot_ms"):
                n_mean = native[f"vllm_{vk}"]["mean"]
                t_mean = tdx_only[f"vllm_{vk}"]["mean"]
                deltas[vk] = {
                    "native_mean": n_mean,
                    "tdx_only_mean": t_mean,
                    "abs_delta": t_mean - n_mean,          # negative for throughput = TDX slower
                    "pct_delta": 100.0 * (t_mean - n_mean) / n_mean if n_mean else None,
                }
            model_block["tdx_vs_native_deltas"] = deltas

        summary[model] = model_block

    out_path.write_text(json.dumps(summary, indent=2))
    print(f"wrote {out_path}")


# --------------------------------------------------------------------------- #
# cross_model.csv — SGX enclave tax per epoch per model
# --------------------------------------------------------------------------- #
def build_cross_model(out_path: Path):
    fieldnames = [
        "model", "epoch_sec",
        "sgx_runtime_verify_ms_mean", "sgx_runtime_verify_ms_std",
        "python_runtime_verify_ms_mean", "python_runtime_verify_ms_std",
        "runtime_verify_tax_ms",
        "sgx_checkpoint_commit_ms_mean", "sgx_checkpoint_commit_ms_std",
        "python_checkpoint_commit_ms_mean", "python_checkpoint_commit_ms_std",
        "checkpoint_commit_tax_ms",
        "sgx_wall_ms_mean", "sgx_wall_ms_std",
        "python_wall_ms_mean", "python_wall_ms_std",
        "wall_ms_delta",
        "total_enclave_tax_ms",
    ]
    rows = []
    for model, base in CAMPAIGNS.items():
        for T in EPOCHS:
            def series(mode, key):
                return [cell_median(load_attest(base, mode, T, r), key) for r in REPEATS]

            def ms(mode, key):
                m, s, _ = mean_std(series(mode, key))
                return m, s

            srv_s, srv_s_sd = ms("sgx", "t_wen_runtime_verify_ms")
            srv_p, srv_p_sd = ms("python", "t_wen_runtime_verify_ms")
            cc_s,  cc_s_sd  = ms("sgx", "t_wen_checkpoint_commit_ms")
            cc_p,  cc_p_sd  = ms("python", "t_wen_checkpoint_commit_ms")
            ws,    ws_sd    = ms("sgx", "wall_ms")
            wp,    wp_sd    = ms("python", "wall_ms")

            rows.append({
                "model": model,
                "epoch_sec": T,
                "sgx_runtime_verify_ms_mean": srv_s,
                "sgx_runtime_verify_ms_std":  srv_s_sd,
                "python_runtime_verify_ms_mean": srv_p,
                "python_runtime_verify_ms_std":  srv_p_sd,
                "runtime_verify_tax_ms": srv_s - srv_p,
                "sgx_checkpoint_commit_ms_mean": cc_s,
                "sgx_checkpoint_commit_ms_std":  cc_s_sd,
                "python_checkpoint_commit_ms_mean": cc_p,
                "python_checkpoint_commit_ms_std":  cc_p_sd,
                "checkpoint_commit_tax_ms": cc_s - cc_p,
                "sgx_wall_ms_mean": ws, "sgx_wall_ms_std": ws_sd,
                "python_wall_ms_mean": wp, "python_wall_ms_std": wp_sd,
                "wall_ms_delta": ws - wp,
                "total_enclave_tax_ms": (srv_s - srv_p) + (cc_s - cc_p),
            })

    with out_path.open("w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=fieldnames)
        w.writeheader()
        for r in rows:
            w.writerow(r)
    print(f"wrote {out_path}  ({len(rows)} rows)")


# --------------------------------------------------------------------------- #
# phase_breakdown_T30.csv
# --------------------------------------------------------------------------- #
def build_phase_breakdown(out_path: Path):
    phases = [
        ("Response transfer",     "t_response_receive_ms"),
        ("CVM IMA extract",       "t_server_ima_extract_ms"),
        ("CVM vTPM quote",        "t_server_vtpm_quote_ms"),
        ("CVM TDX quote",         "t_server_tdx_quote_ms"),
        ("CVM RTMR3 extend",      "t_server_rtmr_extend_ms"),
        ("WEN DCAP verify",       "t_wen_dcap_verify_ms"),
        ("WEN runtime verify",    "t_wen_runtime_verify_ms"),
        ("WEN checkpoint commit", "t_wen_checkpoint_commit_ms"),
    ]
    fieldnames = ["model", "mode", "phase", "phase_key", "mean_ms", "std_ms", "n"]
    rows = []
    for model, base in CAMPAIGNS.items():
        for mode in MODES:
            for label, key in phases:
                vals = [cell_median(load_attest(base, mode, 30, r), key) for r in REPEATS]
                m, s, n = mean_std(vals)
                rows.append({
                    "model": model, "mode": mode, "phase": label,
                    "phase_key": key, "mean_ms": m, "std_ms": s, "n": n,
                })
    with out_path.open("w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=fieldnames)
        w.writeheader()
        for r in rows:
            w.writerow(r)
    print(f"wrote {out_path}  ({len(rows)} rows)")


def build_native_vs_tdx(out_path: Path):
    fieldnames = [
        "model", "metric",
        "native_mean", "native_std", "native_n",
        "tdx_only_mean", "tdx_only_std", "tdx_only_n",
        "abs_delta", "pct_delta",
    ]
    rows = []
    for model, native_base in NATIVE_BASES.items():
        if not native_base.exists():
            continue
        tdx_base = CAMPAIGNS[model]
        for vk in ("output_throughput", "median_ttft_ms", "median_tpot_ms",
                   "p99_ttft_ms"):
            n_vals = [load_vllm(native_base, "native", None, None, r).get(vk) for r in REPEATS]
            t_vals = [load_vllm(tdx_base, "tdx-only", None, None, r).get(vk) for r in REPEATS]
            nm, ns, nn = mean_std(n_vals)
            tm, ts, tn = mean_std(t_vals)
            rows.append({
                "model": model, "metric": vk,
                "native_mean": nm, "native_std": ns, "native_n": nn,
                "tdx_only_mean": tm, "tdx_only_std": ts, "tdx_only_n": tn,
                "abs_delta": tm - nm,
                "pct_delta": 100.0 * (tm - nm) / nm if nm else None,
            })
    with out_path.open("w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=fieldnames)
        w.writeheader()
        for r in rows:
            w.writerow(r)
    print(f"wrote {out_path}  ({len(rows)} rows)")


def main():
    outdir = Path(__file__).parent
    build_all_runs(outdir / "all_runs.csv")
    build_summary(outdir / "summary.json")
    build_cross_model(outdir / "cross_model.csv")
    build_phase_breakdown(outdir / "phase_breakdown_T30.csv")
    build_native_vs_tdx(outdir / "native_vs_tdx.csv")


if __name__ == "__main__":
    main()
