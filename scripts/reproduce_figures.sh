#!/usr/bin/env bash
set -Eeuo pipefail

ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
export MPLBACKEND=Agg
export PYTHONDONTWRITEBYTECODE=1

echo "[1/5] Commissioning"
COMMISSIONING="$ROOT/evaluation/results/commissioning/vordr-paper-20260823T004809Z"
python3 "$ROOT/evaluation/commissioning_latency/parse_results_v2.py" --root "$COMMISSIONING"
python3 "$ROOT/evaluation/commissioning_latency/plot_commissioning_v2.py" --root "$COMMISSIONING"

echo "[2/5] Incremental attestation"
INCREMENTAL="$ROOT/research/sgx-tdx-attestation/runtime-state/benchmark-results"
python3 "$ROOT/research/incremental_attestation/charts_vtpm/generate_vtpm_charts.py" \
  --non-optimized "$INCREMENTAL/results_vtpm_non_optimized.csv" \
  --optimized-python "$INCREMENTAL/results_vtpm_optimized_python.csv" \
  --optimized-sgx "$INCREMENTAL/results_vtpm_optimized_sgx.csv" \
  --output-dir "$INCREMENTAL/vordr_vtpm_figures"

echo "[3/5] LLM"
LLM="$ROOT/evaluation/results/llm/pets2027-vtpm/analysis"
python3 "$LLM/pets2027_figures.py"
python3 "$LLM/pets2027_ablation_figures.py"
python3 "$LLM/paper_figures/make_paper_figures.py"
python3 "$LLM/paper_figures/main_paper_figures/make_main_paper_figures.py"

echo "[4/5] NGINX"
NGINX="$ROOT/evaluation/results/nginx/pets2027-vtpm/figures/scripts"
python3 "$NGINX/make_cross_payload_fig1_throughput.py"
python3 "$NGINX/make_cross_payload_fig2_latency_tail.py"
python3 "$NGINX/make_fig1_throughput_by_condition.py"
python3 "$NGINX/make_fig1b_corrected_throughput.py"
python3 "$NGINX/make_fig1c_corrected_throughput_logscale.py"
python3 "$NGINX/make_fig1d_corrected_throughput_bars.py"
python3 "$NGINX/make_fig2_latency_tail_by_condition.py"

echo "[5/5] Scalability"
python3 "$ROOT/evaluation/results/scalability/figures_vTPM/make_vtpm_scalability_figures.py"

echo "Figures regenerated"
