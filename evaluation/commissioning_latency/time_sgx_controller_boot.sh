#!/usr/bin/env bash
# Time one cold start of sgx_controller.py — the one-time overhead
# that amortises across every CVM the controller commissions.
#
# We start the controller process, poll /quote until the WEN answers, then
# stop it. The delta is a one-time WEN cost, outside all per-CVM bars.
#
# Usage:
#   ./time_sgx_controller_boot.sh --out <json> --sample-idx N [--mode direct|sgx]

set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="${REPO_ROOT:-$(cd -- "$SCRIPT_DIR/../.." && pwd)}"
PORT="${WEN_BOOT_PORT:-16037}"  # avoid the long-lived WEN's normal port
MODE="sgx"                  # paper-grade default; override with --mode direct for dev
OUT=""
SAMPLE_IDX=0
TIMEOUT_SEC=120              # SGX enclave init can take longer than direct mode

while [[ $# -gt 0 ]]; do
    case "$1" in
        --out)         OUT="$2"; shift 2 ;;
        --sample-idx)  SAMPLE_IDX="$2"; shift 2 ;;
        --mode)        MODE="$2"; shift 2 ;;
        --port)        PORT="$2"; shift 2 ;;
        --timeout)     TIMEOUT_SEC="$2"; shift 2 ;;
        *) echo "unknown arg: $1" >&2; exit 2 ;;
    esac
done

[[ -z "$OUT" ]] && { echo "missing --out <json>" >&2; exit 2; }
case "$MODE" in
    sgx|gramine-direct|direct) ;;
    *) echo "invalid --mode: $MODE" >&2; exit 2 ;;
esac

# Absolute OUT path BEFORE cd so we don't land in the wrong directory.
mkdir -p "$(dirname "$OUT")"
OUT=$(readlink -f "$OUT")

cd "$REPO_ROOT/commissioning_phase"

LOG=$(mktemp)
READY_RESPONSE=$(mktemp)
trap 'rm -f "$LOG" "$READY_RESPONSE"' EXIT

if [[ "$MODE" == "sgx" ]]; then
    if [[ ! -f controller.manifest.sgx || ! -f controller.sig ]]; then
        echo "[sgx-boot] controller.manifest.sgx / controller.sig missing." >&2
        echo "           Run once: cd commissioning_phase && make clean && make all" >&2
        exit 2
    fi
fi

T0_EPOCH=$(date +%s.%N)

if [[ "$MODE" == "sgx" ]]; then
    # Production: Gramine-SGX, MRENCLAVE init included in the timing.
    gramine-sgx ./controller \
        -m commissioning_phase.sgx_controller -t sgx -p "$PORT" \
        > "$LOG" 2>&1 &
elif [[ "$MODE" == "gramine-direct" ]]; then
    # Same manifest path, no SGX hardware — useful on dev machines.
    gramine-direct ./controller \
        -m commissioning_phase.sgx_controller -t sgx -p "$PORT" \
        > "$LOG" 2>&1 &
else
    # Plain Python, no Gramine — fastest iteration, unrepresentative timing.
    PYTHONPATH="$REPO_ROOT${PYTHONPATH:+:$PYTHONPATH}" \
    python3 -m commissioning_phase.sgx_controller -t direct -p "$PORT" \
        > "$LOG" 2>&1 &
fi
CTRL_PID=$!

SUCCESS=0
for _ in $(seq 1 $((TIMEOUT_SEC * 10))); do
    if curl -fsS --max-time 1 "http://127.0.0.1:$PORT/quote" \
        >"$READY_RESPONSE" 2>/dev/null \
        && grep -q '"public_key"' "$READY_RESPONSE"; then
        SUCCESS=1
        break
    fi
    if ! kill -0 "$CTRL_PID" 2>/dev/null; then
        break
    fi
    sleep 0.1
done
T_READY=$(date +%s.%N)

# Kill the controller cleanly
kill -TERM "$CTRL_PID" 2>/dev/null || true
wait "$CTRL_PID" 2>/dev/null || true

TOTAL_MS=$(python3 -c "print(int(($T_READY - $T0_EPOCH) * 1000))")

mkdir -p "$(dirname "$OUT")"
cat > "$OUT" <<EOF
{
  "condition": "wen-boot",
  "schema_version": 2,
  "sample_idx": $SAMPLE_IDX,
  "mode": "$MODE",
  "start_epoch": $T0_EPOCH,
  "end_epoch": $T_READY,
  "total_ms": $TOTAL_MS,
  "phases": {
    "wen_boot_ms": $TOTAL_MS
  },
  "success": $([ $SUCCESS -eq 1 ] && echo "true" || echo "false"),
  "ready_definition": "first successful WEN /quote response",
  "error": "$([ $SUCCESS -eq 1 ] && echo "" || echo "controller readiness timeout")"
}
EOF

if [[ $SUCCESS -eq 1 ]]; then
    echo "[sgx-boot] ($SAMPLE_IDX, $MODE) total=${TOTAL_MS}ms → $OUT" >&2
else
    echo "[sgx-boot] ($SAMPLE_IDX, $MODE) TIMEOUT after ${TIMEOUT_SEC}s — log tail:" >&2
    tail -40 "$LOG" >&2
fi

[[ $SUCCESS -eq 1 ]]
