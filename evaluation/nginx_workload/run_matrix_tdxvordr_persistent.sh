#!/usr/bin/env bash
# Runs the 32 tdx-vordr cells of the nginx matrix serially against a
# single persistent TDX VM (vordr-eval-base), bypassing per-cell VM
# provisioning. Used after 2026-08-07 when fresh snapshot-booted TDX
# c3-standard-8 VMs in us-central1-a intermittently landed on host
# hardware / TDX firmware states where /sys/devices/virtual/misc/tdx_guest/
# measurements/ never populated, killing every tdx-vordr matrix cell.
#
# Strategy: cold cells run first from a fresh boot (IMA log grows
# organically from ~2k to ~15k across the 16 cold cells — still well
# below the 100k warm threshold, so cold-state semantics are preserved).
# Then a single warm re-burn brings the log to 100k for the 16 warm cells.
#
# Usage on nginx-driver:
#   ./run_matrix_tdxvordr_persistent.sh \
#       --target-host 10.128.0.5 \
#       --root ../results/nginx/matrix-1kb-vordr-20260805 \
#       --payload 1kb --rps 80000
set -euo pipefail

TARGET_HOST=""
PAYLOAD="1kb"
RPS="80000"
ROOT=""
SSH_KEY="${HOME}/.ssh/vordr_id_rsa"
TARGET_USER="${USER}"
REPS_NOUPD=3
REPS_UPD=1
WARMUP_SEC=30
DURATION_SEC=300
# Reboot the persistent TDX VM between cells so each cell starts with a
# clean cold IMA log + fresh RTMR3 chain (avoids ordering pollution).
# Turn off with --no-reboot if you want faster (~1 h saved) at the cost
# of shared IMA/RTMR3 state across cells.
REBOOT_BETWEEN=1

while [[ $# -gt 0 ]]; do
    case "$1" in
        --target-host) TARGET_HOST="$2"; shift 2 ;;
        --payload) PAYLOAD="$2"; shift 2 ;;
        --rps) RPS="$2"; shift 2 ;;
        --root) ROOT="$2"; shift 2 ;;
        --ssh-key) SSH_KEY="$2"; shift 2 ;;
        --target-user) TARGET_USER="$2"; shift 2 ;;
        --warmup-sec) WARMUP_SEC="$2"; shift 2 ;;
        --duration-sec) DURATION_SEC="$2"; shift 2 ;;
        --no-reboot) REBOOT_BETWEEN=0; shift ;;
        *) echo "unknown arg: $1" >&2; exit 2 ;;
    esac
done

for v in TARGET_HOST ROOT; do
    [[ -z "${!v}" ]] && { echo "missing --${v,,}" >&2; exit 2; }
done

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
mkdir -p "$ROOT/tdx-vordr"

EPOCHS=(15 30 60 300)
LOG_SIZES=(cold warm)
INTERLEAVES=(no-updates with-updates)

# Cell name = matches run_matrix.sh's naming
cell_name() {
    local epoch=$1 log_size=$2 interleave=$3 rep=$4
    echo "${epoch}s_${log_size}_${interleave}_${PAYLOAD}_rep${rep}"
}

SSH_OPTS=(-o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null
          -o BatchMode=yes -i "$SSH_KEY")

# Reboot the persistent TDX target and PROVE the reboot happened by
# writing a marker file in tmpfs (/dev/shm) BEFORE reboot and checking
# it's GONE after. tmpfs is wiped on every reboot, so:
#   - marker present after "reboot" → no reboot happened
#   - marker missing after "reboot" → reboot definitely completed
# Previous version used "ssh true succeeds" as the up signal, which false-
# positived when sshd was briefly still responsive right after `sudo reboot`
# but before the kernel actually shut down (observed 2026-08-07: "reboot"
# reported success in ~15 s, way faster than a real GCP reboot which is
# 45-90 s). marker-based check eliminates that race.
reboot_target() {
    local marker="/dev/shm/vordr_reboot_marker"
    # Step 1: place marker so we can prove tmpfs was wiped
    ssh "${SSH_OPTS[@]}" -o ConnectTimeout=10 \
        "${TARGET_USER}@${TARGET_HOST}" "touch $marker && test -e $marker && echo MARKER_SET" \
        2>/dev/null | grep -q MARKER_SET || {
        echo "[persist] ERROR: could not set pre-reboot marker on $TARGET_HOST" >&2
        return 1
    }

    echo "[persist] rebooting $TARGET_HOST (marker set in /dev/shm)"
    # `sudo -n reboot` schedules the reboot; ssh may or may not return
    # cleanly. Ignore its exit status.
    ssh "${SSH_OPTS[@]}" -o ConnectTimeout=10 \
        "${TARGET_USER}@${TARGET_HOST}" 'sudo -n reboot' 2>/dev/null || true

    # Give the kernel plenty of time to actually reboot (30 s minimum
    # covers the pre-shutdown sshd-alive window that fooled the old check)
    sleep 30

    # Poll: keep trying to check the marker. When ssh succeeds AND marker
    # is gone → real reboot completed.
    local deadline=$(( $(date +%s) + 420 ))    # 7 min max
    while : ; do
        local marker_state
        marker_state=$(ssh "${SSH_OPTS[@]}" -o ConnectTimeout=5 \
            "${TARGET_USER}@${TARGET_HOST}" \
            "test -e $marker && echo STILL_HERE || echo REBOOTED" \
            2>/dev/null | tr -d '\r' || echo "")
        if [[ "$marker_state" == "REBOOTED" ]]; then
            echo "[persist] $TARGET_HOST rebooted (tmpfs wiped, marker gone)"
            break
        fi
        if [[ "$marker_state" == "STILL_HERE" ]]; then
            # sshd is up but no reboot happened — keep polling; maybe the
            # reboot is delayed. If we exhaust the deadline, we abort.
            :
        fi
        if [[ $(date +%s) -ge $deadline ]]; then
            echo "[persist] ERROR: $TARGET_HOST did not reboot within 420s (marker=$marker_state)" >&2
            return 1
        fi
        sleep 5
    done

    # Extra grace for udev / systemd / cloud-init to settle after the
    # kernel is back. run_experiment.sh's cloud-init wait also runs, so
    # this is just insurance against races.
    sleep 30
}

run_one_cell() {
    local epoch=$1 log_size=$2 interleave=$3 rep=$4
    local name; name=$(cell_name "$epoch" "$log_size" "$interleave" "$rep")
    local out_dir="$ROOT/tdx-vordr/$name"

    if [[ -f "$out_dir/wrk.json" ]]; then
        echo "[persist] SKIP $name (wrk.json exists)"
        return 0
    fi

    # Reboot BEFORE the cell so each cell starts from a fresh cold
    # IMA log + zero RTMR3 chain. Skips the reboot for cells that
    # would SKIP (checked above).
    if [[ "$REBOOT_BETWEEN" == "1" ]]; then
        if ! reboot_target; then
            echo "[persist] FAIL $name (reboot failed)" >&2
            return 1
        fi
    fi

    echo "[persist] RUN  $name → $TARGET_HOST"
    local t0; t0=$(date +%s)
    if "$SCRIPT_DIR/run_experiment.sh" \
        --condition tdx-vordr \
        --payload "$PAYLOAD" \
        --epoch-sec "$epoch" \
        --log-size "$log_size" \
        --interleave "$interleave" \
        --target-host "$TARGET_HOST" \
        --target-user "$TARGET_USER" \
        --ssh-key "$SSH_KEY" \
        --rps "$RPS" \
        --warmup-sec "$WARMUP_SEC" --duration-sec "$DURATION_SEC" \
        --out-dir "$out_dir"; then
        local dt=$(( $(date +%s) - t0 ))
        echo "[persist] OK   $name in ${dt}s"
    else
        local rc=$?
        local dt=$(( $(date +%s) - t0 ))
        echo "[persist] FAIL $name after ${dt}s (rc=$rc)" >&2
    fi
}

# Explicit order: run ALL cold cells before ANY warm cell so cold state
# is preserved (IMA log grows only organically until the first warm
# re-burn). Within cold/warm, iterate over epoch then interleave then rep
# — same order run_matrix.sh uses.
echo "[persist] === PHASE 1: all cold cells (16 cells) ==="
for epoch in "${EPOCHS[@]}"; do
    for interleave in "${INTERLEAVES[@]}"; do
        n_reps=$([[ "$interleave" == "with-updates" ]] && echo "$REPS_UPD" || echo "$REPS_NOUPD")
        for rep in $(seq 1 "$n_reps"); do
            run_one_cell "$epoch" cold "$interleave" "$rep"
        done
    done
done

echo "[persist] === PHASE 2: all warm cells (16 cells) ==="
for epoch in "${EPOCHS[@]}"; do
    for interleave in "${INTERLEAVES[@]}"; do
        n_reps=$([[ "$interleave" == "with-updates" ]] && echo "$REPS_UPD" || echo "$REPS_NOUPD")
        for rep in $(seq 1 "$n_reps"); do
            run_one_cell "$epoch" warm "$interleave" "$rep"
        done
    done
done

echo "[persist] all done → $ROOT/tdx-vordr/"
find "$ROOT/tdx-vordr" -name run.json | wc -l | xargs -I{} echo "[persist] cells with run.json: {}"
