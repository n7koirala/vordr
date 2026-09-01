#!/usr/bin/env bash
# Run one native (non-TDX) LLM cell for the PETS 2027 ablation.
# Mirrors run_vtpm_smoke.sh's warm-log / with-updates mechanics but skips
# every attestation surface (no TDX server, no SGX/Python WEN driver).

set -euo pipefail

TDX_HOST=""            # kept named --tdx-host for CLI symmetry; here it's the native VM
VLLM_HOST=""
MODEL_KEY="phi3-mini"
INTERLEAVE="no-updates"
LOG_SIZE="cold"
WARM_TARGET="100000"
RPS="0.15"
DURATION_SEC="90"
VLLM_PORT="8000"
NUM_PROMPTS=""
CAMPAIGN_ID=""
RUN_ID=""
REPEAT="1"
RESULT_ROOT=""
SSH_USER=""
SSH_KEY=""
UPDATE_OFFSET_FRACTIONS="0.2,0.5,0.8"
UPDATE_EVENTS="apt,pip,apt"

while [[ $# -gt 0 ]]; do
    case "$1" in
        --tdx-host) TDX_HOST="$2"; shift 2 ;;
        --vllm-host) VLLM_HOST="$2"; shift 2 ;;
        --model-key) MODEL_KEY="$2"; shift 2 ;;
        --rps) RPS="$2"; shift 2 ;;
        --duration-sec) DURATION_SEC="$2"; shift 2 ;;
        --vllm-port) VLLM_PORT="$2"; shift 2 ;;
        --num-prompts) NUM_PROMPTS="$2"; shift 2 ;;
        --campaign-id) CAMPAIGN_ID="$2"; shift 2 ;;
        --run-id) RUN_ID="$2"; shift 2 ;;
        --repeat) REPEAT="$2"; shift 2 ;;
        --result-root) RESULT_ROOT="$2"; shift 2 ;;
        --ssh-user) SSH_USER="$2"; shift 2 ;;
        --ssh-key) SSH_KEY="$2"; shift 2 ;;
        --log-size) LOG_SIZE="$2"; shift 2 ;;
        --warm-target) WARM_TARGET="$2"; shift 2 ;;
        --interleave) INTERLEAVE="$2"; shift 2 ;;
        --update-offset-fractions) UPDATE_OFFSET_FRACTIONS="$2"; shift 2 ;;
        --update-events) UPDATE_EVENTS="$2"; shift 2 ;;
        *) echo "unknown argument: $1" >&2; exit 2 ;;
    esac
done

[[ "$LOG_SIZE" == "cold" || "$LOG_SIZE" == "warm" ]] || {
    echo "--log-size must be cold or warm" >&2; exit 2; }
[[ "$INTERLEAVE" == "no-updates" || "$INTERLEAVE" == "with-updates" ]] || {
    echo "--interleave must be no-updates or with-updates" >&2; exit 2; }
[[ -n "$TDX_HOST" ]] || { echo "--tdx-host (native VM host) is required" >&2; exit 2; }
VLLM_HOST="${VLLM_HOST:-$TDX_HOST}"

SSH_OPTS=()
if [[ -n "$SSH_USER" ]]; then
    [[ -n "$SSH_KEY" ]] || { echo "--ssh-user needs --ssh-key" >&2; exit 2; }
    SSH_OPTS=(
        -o StrictHostKeyChecking=no
        -o UserKnownHostsFile=/dev/null
        -o BatchMode=yes
        -i "$SSH_KEY"
    )
fi

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/../.." && pwd)"
RESULT_ROOT="${RESULT_ROOT:-$REPO_ROOT/evaluation/results/llm/pets2027-vtpm}"
CAMPAIGN_ID="${CAMPAIGN_ID:-ablation-$(date -u +%Y%m%dT%H%M%SZ)}"
RUN_ID="${RUN_ID:-${MODEL_KEY}-native-${LOG_SIZE}-${INTERLEAVE}-T-inf-r${REPEAT}}"
RUN_DIR="$RESULT_ROOT/$CAMPAIGN_ID/$MODEL_KEY/native/${LOG_SIZE}-${INTERLEAVE}/T-inf/repeat-${REPEAT}"

if [[ -e "$RUN_DIR" ]]; then
    echo "refusing to overwrite an existing run: $RUN_DIR" >&2
    exit 2
fi
mkdir -p "$RUN_DIR"

python3 - "$VLLM_HOST" "$VLLM_PORT" <<'PY'
import socket, sys
host, port = sys.argv[1], int(sys.argv[2])
try:
    with socket.create_connection((host, port), timeout=5):
        print(f"[native] vLLM reachable at {host}:{port}")
except OSError as exc:
    raise SystemExit(f"[native] vLLM not reachable: {exc}")
PY

if [[ -z "$NUM_PROMPTS" ]]; then
    NUM_PROMPTS=$(python3 -c \
        "import math; print(max(3, int(math.ceil(float('$RPS') * float('$DURATION_SEC')))))")
fi

echo "[native] campaign=$CAMPAIGN_ID run=$RUN_ID"
echo "[native] results=$RUN_DIR"

if [[ "$LOG_SIZE" == "warm" ]]; then
    if [[ -z "$SSH_USER" ]]; then
        echo "--log-size warm requires --ssh-user/--ssh-key to re-burn IMA" >&2
        exit 2
    fi
    echo "[native] re-burning IMA log on $TDX_HOST to exactly $WARM_TARGET entries"
    ssh "${SSH_OPTS[@]}" "${SSH_USER}@${TDX_HOST}" \
        "sudo -n python3 ~/vordr-artifact/research/incremental_attestation/generate_ima_baseline.py --target $WARM_TARGET </dev/null" \
        >"$RUN_DIR/warm_reburn.log" 2>&1 || {
            echo "[native] ERROR: warm re-burn to $WARM_TARGET failed" >&2
            tail -n 40 "$RUN_DIR/warm_reburn.log" >&2 || true
            exit 1
        }
fi

T0=$(python3 -c "import time; print(time.time() + 10.0)")
echo "[native] measurement starts at $T0"

SAMPLER_REMOTE=""
if [[ -n "$SSH_USER" ]]; then
    SAMPLER_REMOTE="/tmp/pets2027-${CAMPAIGN_ID}-${RUN_ID}-sampler.csv"
    SAMPLER_DURATION=$(python3 -c "print(float('$DURATION_SEC') + 15.0)")
    scp "${SSH_OPTS[@]}" "$SCRIPT_DIR/vm_sampler.py" \
        "${SSH_USER}@${VLLM_HOST}:/tmp/pets2027_vm_sampler.py"
    ssh "${SSH_OPTS[@]}" "${SSH_USER}@${VLLM_HOST}" \
        "sudo -n setsid --fork python3 -u /tmp/pets2027_vm_sampler.py \
        --interval 5 --duration $SAMPLER_DURATION \
        --start-at-epoch $T0 --skip-ima-bytes \
        --out $SAMPLER_REMOTE </dev/null \
        >/tmp/pets2027-sampler.log 2>&1"
fi

UPDATE_INJECTOR_PID=""
UPDATE_INJECTOR_RC=0
cleanup() {
    if [[ -n "$UPDATE_INJECTOR_PID" ]] && kill -0 "$UPDATE_INJECTOR_PID" 2>/dev/null; then
        kill "$UPDATE_INJECTOR_PID" 2>/dev/null || true
        wait "$UPDATE_INJECTOR_PID" 2>/dev/null || true
    fi
}
trap cleanup EXIT

if [[ "$INTERLEAVE" == "with-updates" ]]; then
    if [[ -z "$SSH_USER" ]]; then
        echo "--interleave with-updates requires --ssh-user/--ssh-key" >&2
        exit 2
    fi
    echo "[native] scheduling update injector: fractions=$UPDATE_OFFSET_FRACTIONS events=$UPDATE_EVENTS"
    python3 "$SCRIPT_DIR/update_injector.py" \
        --start-at-epoch "$T0" \
        --duration-sec "$DURATION_SEC" \
        --offset-fractions "$UPDATE_OFFSET_FRACTIONS" \
        --events "$UPDATE_EVENTS" \
        --via-ssh \
        --ssh-host "$TDX_HOST" \
        --ssh-user "$SSH_USER" \
        --ssh-key-file "$SSH_KEY" \
        --out "$RUN_DIR/updates.csv" \
        >"$RUN_DIR/update_injector.log" 2>&1 &
    UPDATE_INJECTOR_PID=$!
fi

python3 -c "import time; time.sleep(max(0.0, float('$T0') - time.time()))"

echo "[native] running $MODEL_KEY load: rps=$RPS prompts=$NUM_PROMPTS"
"$SCRIPT_DIR/bench_serving_wrapper.sh" \
    --host "$VLLM_HOST" \
    --port "$VLLM_PORT" \
    --model-key "$MODEL_KEY" \
    --rps "$RPS" \
    --warmup-sec 0 \
    --duration-sec "$DURATION_SEC" \
    --num-prompts "$NUM_PROMPTS" \
    --out "$RUN_DIR/vllm.json" \
    >"$RUN_DIR/benchmark.log" 2>&1

if [[ -n "$UPDATE_INJECTOR_PID" ]]; then
    set +e
    wait "$UPDATE_INJECTOR_PID"
    UPDATE_INJECTOR_RC=$?
    set -e
    UPDATE_INJECTOR_PID=""
    if [[ "$UPDATE_INJECTOR_RC" -ne 0 ]]; then
        echo "[native] WARN: update injector exited rc=$UPDATE_INJECTOR_RC" >&2
        tail -n 40 "$RUN_DIR/update_injector.log" >&2 || true
    fi
fi
trap - EXIT

if [[ -n "$SAMPLER_REMOTE" ]]; then
    scp "${SSH_OPTS[@]}" "${SSH_USER}@${VLLM_HOST}:$SAMPLER_REMOTE" \
        "$RUN_DIR/system_cvm.csv" || true
fi

GIT_COMMIT=$(git -C "$REPO_ROOT" rev-parse HEAD 2>/dev/null || echo unknown)
GIT_BRANCH=$(git -C "$REPO_ROOT" branch --show-current 2>/dev/null || echo unknown)
GIT_DIRTY=false
[[ -n "$(git -C "$REPO_ROOT" status --short 2>/dev/null)" ]] && GIT_DIRTY=true
END_EPOCH=$(date +%s)

python3 - "$RUN_DIR/run.json" <<PY
import json, sys
value = {
    "schema_version": "pets2027-llm-run-v1",
    "campaign_id": "$CAMPAIGN_ID",
    "run_id": "$RUN_ID",
    "condition": "native",
    "log_size": "$LOG_SIZE",
    "warm_target": int("$WARM_TARGET"),
    "interleave": "$INTERLEAVE",
    "update_offset_fractions": "$UPDATE_OFFSET_FRACTIONS",
    "update_events": "$UPDATE_EVENTS",
    "update_injector_exit_code": int("$UPDATE_INJECTOR_RC"),
    "verifier_environment": None,
    "model_key": "$MODEL_KEY",
    "rps": float("$RPS"),
    "num_prompts": int("$NUM_PROMPTS"),
    "epoch_sec": None,
    "duration_sec": float("$DURATION_SEC"),
    "measurement_start_epoch": float("$T0"),
    "run_end_epoch": float("$END_EPOCH"),
    "tdx_host": "$TDX_HOST",
    "vllm_host": "$VLLM_HOST",
    "vllm_port": int("$VLLM_PORT"),
    "git_commit": "$GIT_COMMIT",
    "git_branch": "$GIT_BRANCH",
    "git_dirty": bool("$GIT_DIRTY" == "true"),
}
with open(sys.argv[1], "w", encoding="utf-8") as fh:
    json.dump(value, fh, indent=2, sort_keys=True)
    fh.write("\n")
PY

(
    cd "$RUN_DIR"
    HASH_FILES=(run.json vllm.json)
    [[ -f updates.csv ]] && HASH_FILES+=(updates.csv)
    [[ -f warm_reburn.log ]] && HASH_FILES+=(warm_reburn.log)
    [[ -f system_cvm.csv ]] && HASH_FILES+=(system_cvm.csv)
    sha256sum "${HASH_FILES[@]}" >artifact_hashes.sha256
)

echo "[native] complete: $RUN_DIR"
