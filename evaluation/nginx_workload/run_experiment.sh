#!/usr/bin/env bash
# One-cell orchestrator for the NGINX-workload evaluation. Mirrors the
# LLM workload's run_experiment.sh — same t0 alignment, same staged
# helpers, same teardown — but swaps:
#   * §1 server launch:  vLLM   → nginx (Docker, host net)
#   * §7 load generator: vLLM bench → wrk2 (two-phase: warmup then measure)
#
# The reusable target/driver helpers (vm_sampler.py, attestation_driver.py,
# update_injector.py, provision_vms.sh) are taken from ../llm_workload/
# unchanged.
#
# Usage:
#   ./run_experiment.sh \
#       --condition tdx-vordr \
#       --payload 1kb \
#       --epoch-sec 30 \
#       --log-size warm --interleave with-updates \
#       --target-host 10.0.0.5 --target-user artifact-user \
#       --ssh-key ~/.ssh/vordr_id_rsa \
#       --rps 5000 --warmup-sec 30 --duration-sec 300 \
#       --out-dir ../results/nginx/2026-04-25/tdx-vordr/30s_warm_updates_1kb

set -euo pipefail

CONDITION=""
PAYLOAD=""
EPOCH_SEC=""
LOG_SIZE="cold"
INTERLEAVE="no-updates"
TARGET_HOST=""
TARGET_USER=""
SSH_KEY=""
RPS=""
WARMUP_SEC=30
DURATION_SEC=300
THREADS="${THREADS:-4}"
CONNECTIONS="${CONNECTIONS:-200}"
OUT_DIR=""
NGINX_PORT=8000
TDX_AGENT_PORT=8443
CA_CERT=""
AGENT_DIR="/home/\$USER/vordr-artifact/research/incremental_attestation"
TDX_SERVER_DIR="/home/\$USER/vordr-artifact/research/sgx-tdx-attestation/tdx-server"
LLM_DIR=""
SYNC_REPO=1

while [[ $# -gt 0 ]]; do
    case "$1" in
        --condition) CONDITION="$2"; shift 2 ;;
        --payload) PAYLOAD="$2"; shift 2 ;;
        --epoch-sec) EPOCH_SEC="$2"; shift 2 ;;
        --log-size) LOG_SIZE="$2"; shift 2 ;;
        --interleave) INTERLEAVE="$2"; shift 2 ;;
        --target-host) TARGET_HOST="$2"; shift 2 ;;
        --target-user) TARGET_USER="$2"; shift 2 ;;
        --ssh-key) SSH_KEY="$2"; shift 2 ;;
        --rps) RPS="$2"; shift 2 ;;
        --warmup-sec) WARMUP_SEC="$2"; shift 2 ;;
        --duration-sec) DURATION_SEC="$2"; shift 2 ;;
        --threads) THREADS="$2"; shift 2 ;;
        --connections) CONNECTIONS="$2"; shift 2 ;;
        --out-dir) OUT_DIR="$2"; shift 2 ;;
        --nginx-port) NGINX_PORT="$2"; shift 2 ;;
        --tdx-agent-port) TDX_AGENT_PORT="$2"; shift 2 ;;
        --ca-cert) CA_CERT="$2"; shift 2 ;;
        --agent-dir) AGENT_DIR="$2"; shift 2 ;;
        --tdx-server-dir) TDX_SERVER_DIR="$2"; shift 2 ;;
        --llm-dir) LLM_DIR="$2"; shift 2 ;;
        --no-sync-repo) SYNC_REPO=0; shift ;;
        *) echo "unknown arg: $1" >&2; exit 2 ;;
    esac
done

for v in CONDITION PAYLOAD TARGET_HOST TARGET_USER SSH_KEY RPS OUT_DIR; do
    [[ -z "${!v}" ]] && { echo "missing --${v,,}" >&2; exit 2; }
done
if [[ "$CONDITION" == "tdx-vordr" && -z "$EPOCH_SEC" ]]; then
    echo "--epoch-sec required for tdx-vordr" >&2; exit 2
fi
case "$INTERLEAVE" in
    no-updates|with-updates) ;;
    *) echo "--interleave must be no-updates|with-updates" >&2; exit 2 ;;
esac
case "$PAYLOAD" in 1kb|100kb) ;; *) echo "--payload must be 1kb|100kb" >&2; exit 2 ;; esac

mkdir -p "$OUT_DIR"
REPO_ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
EVAL_DIR="$REPO_ROOT/evaluation/nginx_workload"
[[ -z "$LLM_DIR" ]] && LLM_DIR="$REPO_ROOT/evaluation/llm_workload"

SSH_OPTS=(-o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null
          -o BatchMode=yes -i "$SSH_KEY")

ssh_exec() { ssh "${SSH_OPTS[@]}" "${TARGET_USER}@${TARGET_HOST}" "$@"; }
scp_to()   { scp "${SSH_OPTS[@]}" "$@" "${TARGET_USER}@${TARGET_HOST}:/tmp/"; }
scp_from() { scp "${SSH_OPTS[@]}" "${TARGET_USER}@${TARGET_HOST}:$1" "$2"; }

# ─── 0a. SSH preflight ─────────────────────────────────────────────────
echo "[orch] probing ssh to ${TARGET_USER}@${TARGET_HOST}"
PROBE_DEADLINE=$(( $(date +%s) + 180 ))
while : ; do
    if ssh -o ConnectTimeout=5 "${SSH_OPTS[@]}" \
            "${TARGET_USER}@${TARGET_HOST}" true 2>/dev/null; then
        echo "[orch] ssh reachable"
        break
    fi
    if [[ $(date +%s) -ge $PROBE_DEADLINE ]]; then
        echo "[orch] ssh probe timed out after 180s — aborting" >&2
        exit 1
    fi
    sleep 5
done

# ─── 0a2. Wait for cloud-init + passwordless sudo (fixes SIGPIPE race) ──
# On GCP snapshot-booted VMs, sshd starts BEFORE cloud-init finishes
# propagating sudoers changes, so the previous SSH probe can pass while
# `sudo -n` still fails. That racy state killed ~30% of matrix cells with
# rc=141 SIGPIPE at the first `sudo -n sysctl -w` in nginx_server_launch.sh.
# Wait for cloud-init to report done AND for `sudo -n true` to succeed
# before handing off to the rest of the harness.
echo "[orch] waiting for cloud-init + passwordless sudo"
READY_DEADLINE=$(( $(date +%s) + 300 ))
while : ; do
    ci_done=$(ssh_exec 'cloud-init status 2>/dev/null | grep -c "status: done"' \
                  2>/dev/null || echo 0)
    sudo_ok=$(ssh_exec 'sudo -n true >/dev/null 2>&1 && echo 1 || echo 0' \
                  2>/dev/null | tr -d '\r' || echo 0)
    if [[ "$ci_done" == "1" && "$sudo_ok" == "1" ]]; then
        echo "[orch] cloud-init done, sudo -n works — VM fully ready"
        break
    fi
    if [[ $(date +%s) -ge $READY_DEADLINE ]]; then
        echo "[orch] VM readiness timed out after 300s (ci_done=$ci_done sudo_ok=$sudo_ok)" >&2
        exit 1
    fi
    sleep 5
done

# ─── 0a3. For tdx-vordr, force tdx_guest init + wait for RTMR3 sysfs ────
# Observed 2026-08-07 on snapshot-booted TDX VMs: tdx_guest.ko loads
# early (module visible in lsmod, /sys/devices/virtual/misc/tdx_guest/
# base dir exists with uevent/subsystem/dev/power) but the
# measurements/ subdirectory that holds rtmr{0..3}:sha384 is populated
# LAZILY — on the earlier working probe VM it appeared ~13 min after
# boot; on fresh matrix cells it hadn't appeared within 180 s of ssh
# readiness. Populating measurements/ appears to require the tdx_guest
# driver to actually issue a TDX ioctl. Force it by re-loading the
# module and issuing a synthetic get-report via libtdx_attest through
# a tiny Python script, then poll.
if [[ "$CONDITION" == "tdx-vordr" ]]; then
    # First: quick check. If measurements/rtmr3 already exists (typical
    # on a persistent target that's been up a while), skip the kick.
    already_ok=$(ssh_exec \
        'test -r /sys/devices/virtual/misc/tdx_guest/measurements/rtmr3:sha384 \
         && echo 1 || echo 0' 2>/dev/null | tr -d '\r' || echo 0)

    if [[ "$already_ok" == "1" ]]; then
        echo "[orch] RTMR3 sysfs already present — skipping kick"
    else
        # Only kick when we KNOW measurements/ isn't there yet. Never do
        # modprobe -r (broke cell 2 on 2026-08-07 when tdx-server had refs).
        # Just try the ioctl — it's harmless if the device is missing.
        echo "[orch] measurements/ missing — attempting TDX ioctl to trigger populate"
        ssh_exec 'sudo -n python3 -c "
import ctypes, fcntl, os
try:
    fd = os.open(\"/dev/tdx_guest\", os.O_RDWR)
    buf = ctypes.create_string_buffer(64 + 1024)
    TDX_CMD_GET_REPORT0 = 0xc4405401
    try: fcntl.ioctl(fd, TDX_CMD_GET_REPORT0, buf)
    except Exception as e: print(f\"ioctl: {e}\")
    os.close(fd)
except Exception as e: print(f\"open: {e}\")
" 2>&1 || true'
    fi

    echo "[orch] waiting for TDX RTMR3 sysfs to populate (up to 300 s)"
    RTMR_DEADLINE=$(( $(date +%s) + 300 ))
    while : ; do
        rtmr_ok=$(ssh_exec \
            'test -r /sys/devices/virtual/misc/tdx_guest/measurements/rtmr3:sha384 \
             && echo 1 || echo 0' 2>/dev/null | tr -d '\r' || echo 0)
        if [[ "$rtmr_ok" == "1" ]]; then
            echo "[orch] RTMR3 sysfs ready"
            break
        fi
        if [[ $(date +%s) -ge $RTMR_DEADLINE ]]; then
            echo "[orch] RTMR3 sysfs did not appear within 300s — aborting cell" >&2
            ssh_exec 'echo === tdx_guest module ===
                      lsmod | grep -i tdx
                      echo === tdx_guest dir ===
                      ls -la /sys/devices/virtual/misc/tdx_guest/ 2>&1
                      echo === dmesg tdx recent ===
                      sudo dmesg | grep -iE "tdx|rtmr" | tail -20' >&2 || true
            exit 1
        fi
        sleep 3
    done
fi

# ─── 0b. Sync latest agent code WEN → TDX ─────────────────────────────
# The snapshot freezes repo state at creation time. Anything modified in
# research/incremental_attestation/ (agent + helpers) or in
# research/sgx-tdx-attestation/{common,certs}/ since the snapshot was
# baked would otherwise leave TDX running stale code — most dangerous
# is a cert rotation where the agent's server.crt no longer chains to
# the CA the attestation_driver on WEN trusts. Light rsync of just
# those subtrees keeps every cell consistent with WEN's working tree.
if [[ "$SYNC_REPO" == "1" ]]; then
    echo "[orch] syncing agent code WEN → TDX"
    RSYNC_SSH="ssh -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null \
                   -o BatchMode=yes -i $SSH_KEY"
    rsync -az --no-owner --no-group \
        --exclude='__pycache__/' --exclude='*.pyc' \
        --exclude='charts*/' --exclude='prior_csvs/' --exclude='*.csv' \
        --exclude='*.tex' --exclude='*.pdf' --exclude='results_*.csv' \
        -e "$RSYNC_SSH" \
        "$REPO_ROOT/research/incremental_attestation/" \
        "${TARGET_USER}@${TARGET_HOST}:vordr-artifact/research/incremental_attestation/"
    rsync -az --no-owner --no-group \
        --exclude='__pycache__/' --exclude='*.pyc' \
        --exclude='sgx-verifier/' --exclude='*.csv' --exclude='*.pdf' \
        -e "$RSYNC_SSH" \
        "$REPO_ROOT/research/sgx-tdx-attestation/" \
        "${TARGET_USER}@${TARGET_HOST}:vordr-artifact/research/sgx-tdx-attestation/"
fi

# ─── 0c. Stage helper scripts on target ────────────────────────────────
scp_to "$EVAL_DIR/nginx_server_launch.sh" \
       "$EVAL_DIR/nginx.conf" \
       "$LLM_DIR/vm_sampler.py"
ssh_exec "chmod +x /tmp/nginx_server_launch.sh"

# Capture NIC offload state for forensics — TDX may disable offloads,
# which would partially explain native↔tdx-only deltas if not noted.
ssh_exec "ethtool -k eth0 2>/dev/null || ethtool -k ens4 2>/dev/null || true" \
    > "$OUT_DIR/ethtool_offloads.txt" 2>&1 || true

# ─── 1. Launch nginx on target ─────────────────────────────────────────
echo "[orch] launching nginx on $TARGET_HOST:$NGINX_PORT"
ssh_exec "/tmp/nginx_server_launch.sh --port $NGINX_PORT --config /tmp/nginx.conf"

# ─── 2. Launch attestation server (tdx-vordr only) ─────────────────────
# Vordr composed runtime evidence (TDX quote + vTPM PCR-10 + IMA-into-
# RTMR3 anchor). This is the same server + flag set validated against the
# LLM Phi-3/Llama ablation campaigns (see analysis/pets2027_report.tex §7).
# The banner must show: Vordr, ima-rtmr3-vtpm-v2, persistent-fd,
# RTMR3 AK bound, RTMR3 startup anchored — if any are missing, exit 1.
if [[ "$CONDITION" == "tdx-vordr" ]]; then
    # Kill any lingering server FIRST, in its own ssh — pkill's regex would
    # otherwise match the launcher bash's cmdline (which contains the bare
    # 'tdx_attestation_server.py' string from the sudo/setsid/nohup line) and
    # SIGTERM the launcher before it can execute the launch. The character-
    # class trick '[t]...' only protects pkill from matching itself, not
    # the surrounding shell.
    ssh_exec "sudo -n pkill -f '[t]dx_attestation_server.py' || true"
    sleep 3

    # Clear the log in a separate ssh (still no launcher cmdline in this bash)
    ssh_exec "sudo -n rm -f /tmp/tdx_attestation_server.log"

    # Launch in a fresh ssh using ssh -f -n. Plain 'ssh "cmd &"' can hang
    # because ssh waits for the remote bash to close its stdio, and the
    # backgrounded child's redirects don't always convince bash it's safe
    # to exit (observed 2026-08-05 in this harness — ssh stuck for 20+
    # minutes even after the server bound and banner completed).
    # ssh -f puts SSH itself into background right after auth, decoupling
    # completely from the remote process lifecycle. -n redirects stdin
    # from /dev/null (required by -f). Same fix used in
    # ../llm_workload/run_tdx_only_cell.sh:restart_tdx_server().
    echo "[orch] launching TDX attestation server from $TDX_SERVER_DIR"
    ssh -f -n "${SSH_OPTS[@]}" "${TARGET_USER}@${TARGET_HOST}" \
        "cd $TDX_SERVER_DIR && \
         sudo setsid nohup python3 -u tdx_attestation_server.py \
             --method dcap --port $TDX_AGENT_PORT \
             >/tmp/tdx_attestation_server.log 2>&1 </dev/null" \
        || echo "[orch] server launch ssh -f returned non-zero (probing)"

    # Wait for LISTEN + Vordr banner. The server only binds :$TDX_AGENT_PORT
    # AFTER anchoring the entire IMA log into RTMR3, which scales with log size:
    # a fresh-boot 2k-entry log takes ~500 ms, a warm 100k-entry log ~15 s, and
    # a very warm ~500k-entry log can approach a minute. Poll for up to 120 s.
    for i in $(seq 1 60); do
        if ssh_exec "sudo -n ss -tlnp 2>/dev/null | grep -q ':${TDX_AGENT_PORT} '"; then
            echo "[orch] server bound :$TDX_AGENT_PORT after ${i}×2s"
            break
        fi
        if [[ $i == 60 ]]; then
            echo "[orch] server did not bind :$TDX_AGENT_PORT within 120s — see /tmp/tdx_attestation_server.log on CVM" >&2
            ssh_exec "tail -80 /tmp/tdx_attestation_server.log" >&2 || true
            exit 1
        fi
        sleep 2
    done

    # Validate Vordr markers in the startup banner. These are the actual
    # strings printed by tdx_attestation_server.py after --method dcap init:
    #   [RTMR3] AK bound               → gotpm vTPM AK sealed to RTMR3
    #   [RTMR3] startup anchored       → full IMA log replayed into RTMR3
    #   [IMA-FD] persistent descriptors → persistent-fd optimisation active
    #   [RTMR3] current                → final RTMR3 chain value after anchor
    # (--method dcap itself is what Vordr refers to — the composed
    # runtime evidence TDX-quote + vTPM-quote + IMA-RTMR3 anchor.)
    BANNER=$(ssh_exec "cat /tmp/tdx_attestation_server.log")
    for marker in '\[RTMR3\] AK bound' \
                  '\[RTMR3\] startup anchored' \
                  '\[IMA-FD\] persistent descriptors' \
                  '\[RTMR3\] current'; do
        if ! grep -q "$marker" <<<"$BANNER"; then
            echo "[orch] ERROR: Vordr banner marker missing: '$marker'" >&2
            echo "--- banner (last 60 lines) ---" >&2
            echo "$BANNER" | tail -60 >&2
            exit 1
        fi
    done
    echo "[orch] Vordr banner OK"
fi

# ─── 3. Warm IMA log if requested ──────────────────────────────────────
if [[ "$LOG_SIZE" == "warm" ]]; then
    echo "[orch] warming IMA log to 100K entries"
    ssh_exec "cd $AGENT_DIR && sudo -n python3 generate_ima_baseline.py --target 100000 </dev/null" || \
        echo "[orch] WARN: warm failed — continuing with current log size" >&2
fi

IMA_START=$(ssh_exec "sudo -n cat /sys/kernel/security/ima/runtime_measurements_count 2>/dev/null || echo -1" | tr -d '\r')
echo "[orch] IMA entry count at t0: $IMA_START"

# ─── 4. Vordr attestation driver — baseline BEFORE t0 alignment ──
# Flow mirrors run_vtpm_smoke.sh (validated against 40+ LLM tdx-vordr cells):
#   a) Driver launched in background. --baseline-before-measurement makes it
#      do a full-replay + AK-bind baseline attestation first.
#   b) When the baseline completes, driver writes $READY_FILE.
#   c) Orchestrator waits for $READY_FILE, then computes t0.
#   d) Orchestrator writes t0 into $START_SIGNAL. Driver reads it, waits
#      until t0, then runs measurement rounds every $EPOCH_SEC.
DRIVER_PID=""
if [[ "$CONDITION" == "tdx-vordr" ]]; then
    LLM_DRIVER="$REPO_ROOT/research/sgx-tdx-attestation/sgx-verifier/llm_attestation_driver.py"
    READY_FILE="$OUT_DIR/ready.json"
    START_SIGNAL="$OUT_DIR/start.json"
    CHECKPOINT_FILE="$OUT_DIR/checkpoint.unused"
    CAMPAIGN_ID="${CAMPAIGN_ID:-nginx-$(date -u +%Y%m%dT%H%M%SZ)}"
    RUN_ID="${RUN_ID:-nginx-tdx-vordr-${PAYLOAD}-${LOG_SIZE}-${INTERLEAVE}-T${EPOCH_SEC}}"
    # Driver duration must cover warmup + measurement + a small tail so late
    # rounds complete cleanly; the driver itself exits after this window.
    ATTEST_DURATION=$(python3 -c "print($WARMUP_SEC + $DURATION_SEC + 15)")
    CA_FLAG=""
    [[ -n "$CA_CERT" ]] && CA_FLAG="--ca-cert $CA_CERT"

    echo "[orch] launching Vordr driver (baseline first, then measurement)"
    # shellcheck disable=SC2086
    nohup python3 "$LLM_DRIVER" \
        --tdx-host "$TARGET_HOST" --tdx-port "$TDX_AGENT_PORT" \
        --epoch-sec "$EPOCH_SEC" --duration-sec "$ATTEST_DURATION" \
        --campaign-id "$CAMPAIGN_ID" --run-id "$RUN_ID" \
        --output-dir "$OUT_DIR" \
        --checkpoint-file "$CHECKPOINT_FILE" \
        --checkpoint-namespace "nginx|$CAMPAIGN_ID|$RUN_ID" \
        --start-signal "$START_SIGNAL" \
        --ready-file "$READY_FILE" \
        --baseline-before-measurement \
        --reset-checkpoint --reset-cvm-stream \
        --fail-fast --expected-rtmr3-base auto \
        --no-verify $CA_FLAG \
        > "$OUT_DIR/attest.log" 2>&1 &
    DRIVER_PID=$!
    echo "[orch] driver pid=$DRIVER_PID; waiting for baseline (ready.json)"

    # Baseline can take 10–30 s on a warm 100k-entry IMA log
    BASE_DEADLINE=$(( $(date +%s) + 600 ))
    while [[ ! -f "$READY_FILE" ]]; do
        if ! kill -0 "$DRIVER_PID" 2>/dev/null; then
            echo "[orch] driver exited during baseline (rc=$?)" >&2
            tail -60 "$OUT_DIR/attest.log" >&2 || true
            exit 1
        fi
        if [[ $(date +%s) -ge $BASE_DEADLINE ]]; then
            echo "[orch] baseline timed out after 600s" >&2
            tail -60 "$OUT_DIR/attest.log" >&2 || true
            exit 1
        fi
        sleep 1
    done
    echo "[orch] baseline complete"
fi

# ─── Coordinate t0 across all components ───────────────────────────────
T0=$(python3 -c "import time; print(time.time() + 10)")
echo "[orch] aligning all components at t0=$T0"

# Signal the driver to start measurement at t0 (mirrors run_vtpm_smoke.sh:200-201)
if [[ "$CONDITION" == "tdx-vordr" ]]; then
    printf '{"start_at_epoch": %.6f}\n' "$T0" > "$START_SIGNAL"
fi

cat > "$OUT_DIR/run.json" <<EOF
{
  "condition": "$CONDITION",
  "payload": "$PAYLOAD",
  "epoch_sec": "${EPOCH_SEC:-null}",
  "log_size": "$LOG_SIZE",
  "interleave": "$INTERLEAVE",
  "rps": $RPS,
  "warmup_sec": $WARMUP_SEC,
  "duration_sec": $DURATION_SEC,
  "threads": $THREADS,
  "connections": $CONNECTIONS,
  "t0_epoch": $T0,
  "target_host": "$TARGET_HOST",
  "ima_count_start": $IMA_START,
  "ima_count_end": null,
  "protocol_version": "1.2",
  "campaign_id": "${CAMPAIGN_ID:-null}",
  "run_id": "${RUN_ID:-null}"
}
EOF

# ─── 5. Sampler on target (background) ─────────────────────────────────
SAMPLER_DURATION=$(python3 -c "print($WARMUP_SEC + $DURATION_SEC + 15)")
ssh_exec "sudo -n nohup python3 -u /tmp/vm_sampler.py \
            --interval 5 --duration $SAMPLER_DURATION \
            --start-at-epoch $T0 \
            --out /tmp/sampler.csv </dev/null >/tmp/sampler.out 2>&1 &"

# ─── 6. Update injector (background, with-updates only) ────────────────
if [[ "$INTERLEAVE" == "with-updates" ]]; then
    T_APT=$(python3 -c "print($WARMUP_SEC + 120)")
    T_PIP=$(python3 -c "print($WARMUP_SEC + 300)")
    nohup python3 "$LLM_DIR/update_injector.py" \
        --start-at-epoch "$T0" \
        --t-apt-sec "$T_APT" --t-pip-sec "$T_PIP" \
        --via-ssh --ssh-host "$TARGET_HOST" \
        --ssh-user "$TARGET_USER" --ssh-key-file "$SSH_KEY" \
        --out "$OUT_DIR/updates.csv" \
        > "$OUT_DIR/updates.log" 2>&1 &
    INJECT_PID=$!
    echo "[orch] update injector pid=$INJECT_PID"
fi

# ─── 7. Align to t0, then run wrk2 (foreground) ────────────────────────
python3 -c "import time; d=$T0 - time.time(); time.sleep(max(0, d))"

echo "[orch] launching wrk2 (rps=$RPS warmup=${WARMUP_SEC}s dur=${DURATION_SEC}s payload=$PAYLOAD)"
"$EVAL_DIR/wrk2_wrapper.sh" \
    --host "$TARGET_HOST" --port "$NGINX_PORT" \
    --payload "$PAYLOAD" \
    --rps "$RPS" \
    --warmup-sec "$WARMUP_SEC" --duration-sec "$DURATION_SEC" \
    --threads "$THREADS" --connections "$CONNECTIONS" \
    --out "$OUT_DIR/wrk.json" \
    > "$OUT_DIR/wrk.log" 2>&1

# ─── 8. Wait for background jobs and collect artifacts ─────────────────
if [[ "$CONDITION" == "tdx-vordr" && -n "$DRIVER_PID" ]]; then
    wait "$DRIVER_PID" || true
    # Translate Vordr attestations.csv → old-schema attest.csv so
    # collect_results.py and the existing figure scripts work unchanged.
    if [[ -f "$OUT_DIR/attestations.csv" ]]; then
        python3 - "$OUT_DIR/attestations.csv" "$OUT_DIR/attest.csv" <<'PY'
import csv, sys
inp, outp = sys.argv[1], sys.argv[2]
with open(inp) as fin, open(outp, "w", newline="") as fout:
    r = csv.DictReader(fin)
    w = csv.writer(fout)
    w.writerow(["phase","round_idx","t_total_ms","delta_n",
                "t_server_ima_read_ms","ima_data_kb",
                "pcr_match","runtime_verdict","boot_verdict",
                "environment","overall_ok","ima_total_count"])
    for row in r:
        try:
            wall  = float(row.get("wall_ms") or 0)
            dn    = int(float(row.get("ima_agent_delta_entries") or 0))
            srvr  = float(row.get("t_server_ima_extract_ms") or 0)
            bytes_ = float(row.get("ima_binary_bytes") or 0)
        except ValueError:
            continue
        w.writerow([
            row.get("phase",""), row.get("round_idx",""),
            round(wall,3), dn, round(srvr,3), round(bytes_/1024.0,3),
            "True" if row.get("overall_ok") == "True" else "False",
            row.get("runtime_verdict",""), row.get("boot_verdict",""),
            row.get("environment",""), row.get("overall_ok",""),
            row.get("ima_total_count",""),
        ])
PY
        echo "[orch] wrote schema-shim attest.csv ($(wc -l < "$OUT_DIR/attest.csv") rows)"
    fi
fi
if [[ "$INTERLEAVE" == "with-updates" ]]; then
    wait "$INJECT_PID" || true
fi

scp_from "/tmp/sampler.csv"        "$OUT_DIR/sampler.csv"     || true
scp_from "/tmp/nginx_${NGINX_PORT}.log" "$OUT_DIR/nginx_server.log" || true
[[ "$CONDITION" == "tdx-vordr" ]] && \
    scp_from "/tmp/tdx_attestation_server.log" "$OUT_DIR/tdx_attestation_server.log" || true

IMA_END=$(ssh_exec "sudo -n cat /sys/kernel/security/ima/runtime_measurements_count 2>/dev/null || echo -1" | tr -d '\r')

# Tear down nginx via the marker file (matches LLM teardown convention).
ssh_exec "bash -c 'f=/tmp/nginx_${NGINX_PORT}.pid; [[ -f \$f ]] || exit 0; \
    v=\$(cat \$f); \
    if [[ \$v == docker:* ]]; then docker rm -f \"\${v#docker:}\" >/dev/null 2>&1 || true; \
    else kill \"\$v\" 2>/dev/null || true; fi'"
[[ "$CONDITION" == "tdx-vordr" ]] && \
    ssh_exec "sudo -n pkill -f '[t]dx_attestation_server.py' || true"

# ─── 9. Final per-run manifest ─────────────────────────────────────────
cat > "$OUT_DIR/run.json" <<EOF
{
  "condition": "$CONDITION",
  "payload": "$PAYLOAD",
  "epoch_sec": "${EPOCH_SEC:-null}",
  "log_size": "$LOG_SIZE",
  "interleave": "$INTERLEAVE",
  "rps": $RPS,
  "warmup_sec": $WARMUP_SEC,
  "duration_sec": $DURATION_SEC,
  "threads": $THREADS,
  "connections": $CONNECTIONS,
  "t0_epoch": $T0,
  "target_host": "$TARGET_HOST",
  "ima_count_start": $IMA_START,
  "ima_count_end": $IMA_END
}
EOF

echo "[orch] done → $OUT_DIR"
