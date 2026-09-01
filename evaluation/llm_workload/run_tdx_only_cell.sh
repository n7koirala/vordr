#!/usr/bin/env bash
# Run one tdx-only LLM cell for the PETS 2027 ablation.
# TDX protection is on but there is NO Vordr attestation: the tdx_attestation_server
# is stopped before the run and restarted after, so vLLM sees a pure TDX baseline.

set -euo pipefail

TDX_HOST=""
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
TDX_SERVER_UNIT=""     # if set, use systemctl; else use pgrep/pkill by pattern
TDX_SERVER_PATTERN="tdx_attestation_server.py"
TDX_SERVER_START_CMD=""  # remote shell command to restart the server; required if not using systemctl
RESTART_AFTER=1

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
        --tdx-server-unit) TDX_SERVER_UNIT="$2"; shift 2 ;;
        --tdx-server-pattern) TDX_SERVER_PATTERN="$2"; shift 2 ;;
        --tdx-server-start-cmd) TDX_SERVER_START_CMD="$2"; shift 2 ;;
        --no-restart-after) RESTART_AFTER=0; shift ;;
        *) echo "unknown argument: $1" >&2; exit 2 ;;
    esac
done

[[ "$LOG_SIZE" == "cold" || "$LOG_SIZE" == "warm" ]] || {
    echo "--log-size must be cold or warm" >&2; exit 2; }
[[ "$INTERLEAVE" == "no-updates" || "$INTERLEAVE" == "with-updates" ]] || {
    echo "--interleave must be no-updates or with-updates" >&2; exit 2; }
[[ -n "$TDX_HOST" ]] || { echo "--tdx-host is required" >&2; exit 2; }
[[ -n "$SSH_USER" && -n "$SSH_KEY" ]] || {
    echo "--ssh-user + --ssh-key are required (tdx-only needs to touch the server)" >&2; exit 2; }
VLLM_HOST="${VLLM_HOST:-$TDX_HOST}"

if [[ "$RESTART_AFTER" == "1" && -z "$TDX_SERVER_UNIT" && -z "$TDX_SERVER_START_CMD" ]]; then
    echo "either --tdx-server-unit or --tdx-server-start-cmd is required (or pass --no-restart-after)" >&2
    exit 2
fi

SSH_OPTS=(
    -o StrictHostKeyChecking=no
    -o UserKnownHostsFile=/dev/null
    -o BatchMode=yes
    -i "$SSH_KEY"
)

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/../.." && pwd)"
RESULT_ROOT="${RESULT_ROOT:-$REPO_ROOT/evaluation/results/llm/pets2027-vtpm}"
CAMPAIGN_ID="${CAMPAIGN_ID:-ablation-$(date -u +%Y%m%dT%H%M%SZ)}"
RUN_ID="${RUN_ID:-${MODEL_KEY}-tdx-only-${LOG_SIZE}-${INTERLEAVE}-T-inf-r${REPEAT}}"
RUN_DIR="$RESULT_ROOT/$CAMPAIGN_ID/$MODEL_KEY/tdx-only/${LOG_SIZE}-${INTERLEAVE}/T-inf/repeat-${REPEAT}"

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
        print(f"[tdx-only] vLLM reachable at {host}:{port}")
except OSError as exc:
    raise SystemExit(f"[tdx-only] vLLM not reachable: {exc}")
PY

if [[ -z "$NUM_PROMPTS" ]]; then
    NUM_PROMPTS=$(python3 -c \
        "import math; print(max(3, int(math.ceil(float('$RPS') * float('$DURATION_SEC')))))")
fi

echo "[tdx-only] campaign=$CAMPAIGN_ID run=$RUN_ID"
echo "[tdx-only] results=$RUN_DIR"

TDX_PGREP_PATTERN="[${TDX_SERVER_PATTERN:0:1}]${TDX_SERVER_PATTERN:1}"

stop_tdx_server() {
    if [[ -n "$TDX_SERVER_UNIT" ]]; then
        echo "[tdx-only] stopping systemd unit $TDX_SERVER_UNIT on $TDX_HOST"
        ssh "${SSH_OPTS[@]}" "${SSH_USER}@${TDX_HOST}" \
            "sudo -n systemctl stop $TDX_SERVER_UNIT" \
            >>"$RUN_DIR/tdx_server_lifecycle.log" 2>&1
    else
        # Use the character-class trick so pkill never matches its own shell
        echo "[tdx-only] pkill -f '$TDX_PGREP_PATTERN' on $TDX_HOST"
        ssh "${SSH_OPTS[@]}" "${SSH_USER}@${TDX_HOST}" \
            "sudo -n pkill -f '$TDX_PGREP_PATTERN' || true" \
            >>"$RUN_DIR/tdx_server_lifecycle.log" 2>&1
        # SIGTERM may take a moment on a busy server; escalate to KILL if needed
        for i in 1 2 3 4 5; do
            sleep 1
            ssh "${SSH_OPTS[@]}" "${SSH_USER}@${TDX_HOST}" \
                "pgrep -f '$TDX_PGREP_PATTERN' >/dev/null" 2>>"$RUN_DIR/tdx_server_lifecycle.log" \
                || { echo "[tdx-only] attestation server stopped (after ${i}s)" >>"$RUN_DIR/tdx_server_lifecycle.log"; return 0; }
        done
        echo "[tdx-only] SIGTERM did not clear the server; escalating to SIGKILL" >>"$RUN_DIR/tdx_server_lifecycle.log"
        ssh "${SSH_OPTS[@]}" "${SSH_USER}@${TDX_HOST}" \
            "sudo -n pkill -KILL -f '$TDX_PGREP_PATTERN' || true" \
            >>"$RUN_DIR/tdx_server_lifecycle.log" 2>&1
        sleep 2
        if ssh "${SSH_OPTS[@]}" "${SSH_USER}@${TDX_HOST}" \
                "pgrep -f '$TDX_PGREP_PATTERN' >/dev/null" 2>>"$RUN_DIR/tdx_server_lifecycle.log"; then
            echo "[tdx-only] ERROR: attestation server survived SIGKILL" >&2
            exit 1
        fi
    fi
    echo "[tdx-only] attestation server stopped" >>"$RUN_DIR/tdx_server_lifecycle.log"
}

restart_tdx_server() {
    [[ "$RESTART_AFTER" == "1" ]] || return 0
    # Use ssh -f so the local ssh returns immediately after auth, and the remote
    # command is orphaned to init. This avoids the classic "ssh hangs because a
    # backgrounded child still holds stderr" problem.
    if [[ -n "$TDX_SERVER_UNIT" ]]; then
        echo "[tdx-only] restarting systemd unit $TDX_SERVER_UNIT on $TDX_HOST"
        ssh -f -n "${SSH_OPTS[@]}" "${SSH_USER}@${TDX_HOST}" \
            "sudo -n systemctl start $TDX_SERVER_UNIT" \
            >>"$RUN_DIR/tdx_server_lifecycle.log" 2>&1 || \
            echo "[tdx-only] WARN: ssh -f systemctl start failed" >&2
    else
        echo "[tdx-only] restarting server via user command on $TDX_HOST (ssh -f)"
        ssh -f -n "${SSH_OPTS[@]}" "${SSH_USER}@${TDX_HOST}" \
            "$TDX_SERVER_START_CMD" \
            >>"$RUN_DIR/tdx_server_lifecycle.log" 2>&1 || \
            echo "[tdx-only] WARN: ssh -f server restart command failed" >&2
    fi
    # Give the server a moment to bind the port
    sleep 3
    if ! ssh "${SSH_OPTS[@]}" "${SSH_USER}@${TDX_HOST}" \
            "pgrep -f '$TDX_PGREP_PATTERN' >/dev/null" 2>>"$RUN_DIR/tdx_server_lifecycle.log"; then
        echo "[tdx-only] WARN: attestation server did not come up within 3 s after restart" >&2
    fi
}

# Register cleanup BEFORE stopping the server, so any early failure still
# restarts the attestation server (otherwise the next cell finds it dead).
UPDATE_INJECTOR_PID=""
UPDATE_INJECTOR_RC=0
early_cleanup() {
    if [[ -n "${UPDATE_INJECTOR_PID:-}" ]] && kill -0 "$UPDATE_INJECTOR_PID" 2>/dev/null; then
        kill "$UPDATE_INJECTOR_PID" 2>/dev/null || true
        wait "$UPDATE_INJECTOR_PID" 2>/dev/null || true
    fi
    restart_tdx_server
}
trap early_cleanup EXIT

# Stop the attestation server first so vLLM sees a pure TDX baseline
stop_tdx_server

# Warm the IMA log if requested (attestation server is already down, so this is a
# clean state mutation)
if [[ "$LOG_SIZE" == "warm" ]]; then
    echo "[tdx-only] re-burning IMA log on $TDX_HOST to exactly $WARM_TARGET entries"
    ssh "${SSH_OPTS[@]}" "${SSH_USER}@${TDX_HOST}" \
        "sudo -n python3 ~/vordr-artifact/research/incremental_attestation/generate_ima_baseline.py --target $WARM_TARGET </dev/null" \
        >"$RUN_DIR/warm_reburn.log" 2>&1 || {
            echo "[tdx-only] ERROR: warm re-burn to $WARM_TARGET failed" >&2
            tail -n 40 "$RUN_DIR/warm_reburn.log" >&2 || true
            exit 1
        }
fi

T0=$(python3 -c "import time; print(time.time() + 10.0)")
echo "[tdx-only] measurement starts at $T0"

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

if [[ "$INTERLEAVE" == "with-updates" ]]; then
    echo "[tdx-only] scheduling update injector: fractions=$UPDATE_OFFSET_FRACTIONS events=$UPDATE_EVENTS"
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

echo "[tdx-only] running $MODEL_KEY load: rps=$RPS prompts=$NUM_PROMPTS"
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
        echo "[tdx-only] WARN: update injector exited rc=$UPDATE_INJECTOR_RC" >&2
        tail -n 40 "$RUN_DIR/update_injector.log" >&2 || true
    fi
fi

restart_tdx_server
trap - EXIT

scp "${SSH_OPTS[@]}" "${SSH_USER}@${VLLM_HOST}:$SAMPLER_REMOTE" \
    "$RUN_DIR/system_cvm.csv" || true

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
    "condition": "tdx-only",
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
    [[ -f tdx_server_lifecycle.log ]] && HASH_FILES+=(tdx_server_lifecycle.log)
    sha256sum "${HASH_FILES[@]}" >artifact_hashes.sha256
)

echo "[tdx-only] complete: $RUN_DIR"
