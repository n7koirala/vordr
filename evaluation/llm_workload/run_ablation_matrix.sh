#!/usr/bin/env bash
# PETS 2027 ablation driver — sweeps (log_size × interleave) for one condition.
# Cell shapes are:
#   native     : bench_serving only (no TDX, no attestation)
#   tdx-only   : TDX VM, attestation server stopped for the run
#   tdx-vordr  : TDX VM, full Vordr attestation running
# Combos (fixed by --combos, default = all four): cold-noupd, cold-upd, warm-noupd, warm-upd
#
# The recommended workflow is to launch two instances of this script in parallel,
# one against a native VM and one against a TDX CVM, both writing to the same
# --result-root (each cell lands under its own condition/log_size-interleave path).

set -euo pipefail

CONDITION=""              # native | tdx-only | tdx-vordr
TDX_HOST=""
VLLM_HOST=""
MODELS="phi3-mini,llama31-8b"
COMBOS="cold-noupd,cold-upd,warm-noupd,warm-upd"
REPEATS="2"
CAMPAIGN_ID=""
RESULT_ROOT=""
SSH_USER=""
SSH_KEY=""
CA_CERT=""
RPS="0.15"
DURATION_SEC="600"
NUM_PROMPTS=""
WARM_TARGET="100000"
UPDATE_OFFSET_FRACTIONS="0.2,0.5,0.8"
UPDATE_EVENTS="apt,pip,apt"
# tdx-only server lifecycle
TDX_SERVER_UNIT=""
TDX_SERVER_START_CMD=""
# tdx-vordr WEN options
EPOCH_SEC="30"
MODE="sgx"
TDX_PORT="8443"
VLLM_PORT="8000"

while [[ $# -gt 0 ]]; do
    case "$1" in
        --condition) CONDITION="$2"; shift 2 ;;
        --tdx-host) TDX_HOST="$2"; shift 2 ;;
        --vllm-host) VLLM_HOST="$2"; shift 2 ;;
        --models) MODELS="$2"; shift 2 ;;
        --combos) COMBOS="$2"; shift 2 ;;
        --repeats) REPEATS="$2"; shift 2 ;;
        --campaign-id) CAMPAIGN_ID="$2"; shift 2 ;;
        --result-root) RESULT_ROOT="$2"; shift 2 ;;
        --ssh-user) SSH_USER="$2"; shift 2 ;;
        --ssh-key) SSH_KEY="$2"; shift 2 ;;
        --ca-cert) CA_CERT="$2"; shift 2 ;;
        --rps) RPS="$2"; shift 2 ;;
        --duration-sec) DURATION_SEC="$2"; shift 2 ;;
        --num-prompts) NUM_PROMPTS="$2"; shift 2 ;;
        --warm-target) WARM_TARGET="$2"; shift 2 ;;
        --update-offset-fractions) UPDATE_OFFSET_FRACTIONS="$2"; shift 2 ;;
        --update-events) UPDATE_EVENTS="$2"; shift 2 ;;
        --tdx-server-unit) TDX_SERVER_UNIT="$2"; shift 2 ;;
        --tdx-server-start-cmd) TDX_SERVER_START_CMD="$2"; shift 2 ;;
        --epoch-sec) EPOCH_SEC="$2"; shift 2 ;;
        --mode) MODE="$2"; shift 2 ;;
        --tdx-port) TDX_PORT="$2"; shift 2 ;;
        --vllm-port) VLLM_PORT="$2"; shift 2 ;;
        *) echo "unknown argument: $1" >&2; exit 2 ;;
    esac
done

case "$CONDITION" in
    native|tdx-only|tdx-vordr) ;;
    *) echo "--condition must be native, tdx-only, or tdx-vordr" >&2; exit 2 ;;
esac
[[ -n "$TDX_HOST" ]] || { echo "--tdx-host is required" >&2; exit 2; }

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/../.." && pwd)"
RESULT_ROOT="${RESULT_ROOT:-$REPO_ROOT/evaluation/results/llm/pets2027-vtpm}"
CAMPAIGN_ID="${CAMPAIGN_ID:-ablation-${CONDITION}-$(date -u +%Y%m%dT%H%M%SZ)}"

# Parse comma-separated lists into arrays
IFS=',' read -r -a MODEL_LIST <<<"$MODELS"
IFS=',' read -r -a COMBO_LIST <<<"$COMBOS"

parse_combo() {
    # Sets globals LS (log_size) and IV (interleave) based on shorthand
    case "$1" in
        cold-noupd) LS=cold; IV=no-updates ;;
        cold-upd)   LS=cold; IV=with-updates ;;
        warm-noupd) LS=warm; IV=no-updates ;;
        warm-upd)   LS=warm; IV=with-updates ;;
        *) echo "unknown combo: $1 (use cold-noupd|cold-upd|warm-noupd|warm-upd)" >&2; exit 2 ;;
    esac
}

TOTAL=$(( ${#MODEL_LIST[@]} * ${#COMBO_LIST[@]} * REPEATS ))
IDX=0
FAILED=()

echo "[ablation] condition=$CONDITION campaign=$CAMPAIGN_ID"
echo "[ablation] models=[${MODELS}] combos=[${COMBOS}] repeats=$REPEATS total=$TOTAL"
echo "[ablation] result_root=$RESULT_ROOT"

for MODEL in "${MODEL_LIST[@]}"; do
    for COMBO in "${COMBO_LIST[@]}"; do
        parse_combo "$COMBO"
        for R in $(seq 1 "$REPEATS"); do
            IDX=$((IDX + 1))
            echo ""
            echo "[ablation] ($IDX/$TOTAL) $CONDITION $MODEL $COMBO repeat=$R"

            case "$CONDITION" in
                native)
                    "$SCRIPT_DIR/run_native_cell.sh" \
                        --tdx-host "$TDX_HOST" \
                        --vllm-host "${VLLM_HOST:-$TDX_HOST}" \
                        --vllm-port "$VLLM_PORT" \
                        --model-key "$MODEL" \
                        --log-size "$LS" \
                        --interleave "$IV" \
                        --warm-target "$WARM_TARGET" \
                        --update-offset-fractions "$UPDATE_OFFSET_FRACTIONS" \
                        --update-events "$UPDATE_EVENTS" \
                        --rps "$RPS" \
                        --duration-sec "$DURATION_SEC" \
                        ${NUM_PROMPTS:+--num-prompts "$NUM_PROMPTS"} \
                        --campaign-id "$CAMPAIGN_ID" \
                        --repeat "$R" \
                        --result-root "$RESULT_ROOT" \
                        ${SSH_USER:+--ssh-user "$SSH_USER"} \
                        ${SSH_KEY:+--ssh-key "$SSH_KEY"} \
                        || { FAILED+=("$CONDITION/$MODEL/$COMBO/r$R"); continue; }
                    ;;
                tdx-only)
                    "$SCRIPT_DIR/run_tdx_only_cell.sh" \
                        --tdx-host "$TDX_HOST" \
                        --vllm-host "${VLLM_HOST:-$TDX_HOST}" \
                        --vllm-port "$VLLM_PORT" \
                        --model-key "$MODEL" \
                        --log-size "$LS" \
                        --interleave "$IV" \
                        --warm-target "$WARM_TARGET" \
                        --update-offset-fractions "$UPDATE_OFFSET_FRACTIONS" \
                        --update-events "$UPDATE_EVENTS" \
                        --rps "$RPS" \
                        --duration-sec "$DURATION_SEC" \
                        ${NUM_PROMPTS:+--num-prompts "$NUM_PROMPTS"} \
                        --campaign-id "$CAMPAIGN_ID" \
                        --repeat "$R" \
                        --result-root "$RESULT_ROOT" \
                        --ssh-user "$SSH_USER" \
                        --ssh-key "$SSH_KEY" \
                        ${TDX_SERVER_UNIT:+--tdx-server-unit "$TDX_SERVER_UNIT"} \
                        ${TDX_SERVER_START_CMD:+--tdx-server-start-cmd "$TDX_SERVER_START_CMD"} \
                        || { FAILED+=("$CONDITION/$MODEL/$COMBO/r$R"); continue; }
                    ;;
                tdx-vordr)
                    RUN_ID_ARG="${MODEL}-tdx-vordr-${MODE}-${LS}-${IV}-T${EPOCH_SEC}-r${R}"
                    # Skip if this cell's canonical destination already has data
                    DST_CHECK="$RESULT_ROOT/$CAMPAIGN_ID/$MODEL/tdx-vordr/${LS}-${IV}/T-${EPOCH_SEC}s-${MODE}/repeat-${R}"
                    if [[ -f "$DST_CHECK/run.json" ]]; then
                        echo "[ablation] SKIP (already exists): $DST_CHECK"
                        continue
                    fi
                    # For tdx-vordr, run_vtpm_smoke.sh hardcodes repeat-1 in its path;
                    # feed it a distinct RESULT_ROOT-per-repeat so runs don't collide.
                    PER_REPEAT_ROOT="$RESULT_ROOT/${CAMPAIGN_ID}/_stage_r${R}"
                    mkdir -p "$PER_REPEAT_ROOT"
                    # Also clean STAGE_HOST — smoke's driver-side staging path is fixed at
                    # runtime-state/llm-results/{campaign}/{model}/tdx-vordr/{mode}/T-{epoch}s/repeat-1
                    # regardless of repeat, so leftovers from a previous repeat block the next.
                    STAGE_HOST_PATH="$REPO_ROOT/research/sgx-tdx-attestation/runtime-state/llm-results/$CAMPAIGN_ID/$MODEL/tdx-vordr/$MODE/T-${EPOCH_SEC}s/repeat-1"
                    rm -rf "$STAGE_HOST_PATH"
                    "$SCRIPT_DIR/run_vtpm_smoke.sh" \
                        --mode "$MODE" \
                        --tdx-host "$TDX_HOST" \
                        --vllm-host "${VLLM_HOST:-$TDX_HOST}" \
                        --tdx-port "$TDX_PORT" \
                        --vllm-port "$VLLM_PORT" \
                        --model-key "$MODEL" \
                        --epoch-sec "$EPOCH_SEC" \
                        --duration-sec "$DURATION_SEC" \
                        --rps "$RPS" \
                        ${NUM_PROMPTS:+--num-prompts "$NUM_PROMPTS"} \
                        --log-size "$LS" \
                        --warm-target "$WARM_TARGET" \
                        --interleave "$IV" \
                        --update-offset-fractions "$UPDATE_OFFSET_FRACTIONS" \
                        --update-events "$UPDATE_EVENTS" \
                        --campaign-id "$CAMPAIGN_ID" \
                        --run-id "$RUN_ID_ARG" \
                        --result-root "$PER_REPEAT_ROOT" \
                        --ssh-user "$SSH_USER" \
                        --ssh-key "$SSH_KEY" \
                        ${CA_CERT:+--ca-cert "$CA_CERT"} \
                        || { FAILED+=("$CONDITION/$MODEL/$COMBO/r$R"); continue; }
                    # Relocate: run_vtpm_smoke wrote to
                    #   $PER_REPEAT_ROOT/$CAMPAIGN_ID/$MODEL/tdx-vordr/$MODE/T-${EPOCH_SEC}s/repeat-1
                    # Move to canonical:
                    #   $RESULT_ROOT/$CAMPAIGN_ID/$MODEL/tdx-vordr/${LS}-${IV}/T-${EPOCH_SEC}s-${MODE}/repeat-${R}
                    SRC="$PER_REPEAT_ROOT/$CAMPAIGN_ID/$MODEL/tdx-vordr/$MODE/T-${EPOCH_SEC}s/repeat-1"
                    DST="$RESULT_ROOT/$CAMPAIGN_ID/$MODEL/tdx-vordr/${LS}-${IV}/T-${EPOCH_SEC}s-${MODE}/repeat-${R}"
                    mkdir -p "$(dirname "$DST")"
                    mv "$SRC" "$DST"
                    rm -rf "$PER_REPEAT_ROOT"
                    ;;
            esac
        done
    done
done

echo ""
echo "[ablation] done. total=$TOTAL failed=${#FAILED[@]}"
if [[ ${#FAILED[@]} -gt 0 ]]; then
    printf '  FAIL %s\n' "${FAILED[@]}"
    exit 1
fi
