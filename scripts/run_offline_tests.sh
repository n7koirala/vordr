#!/usr/bin/env bash
set -Eeuo pipefail

ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
export PYTHONDONTWRITEBYTECODE=1
export PYTHONPATH="$ROOT:$ROOT/research/sgx-tdx-attestation:$ROOT/evaluation/scalability:$ROOT/evaluation/security_events"

echo "[1/6] Parsing Python source"
python3 - "$ROOT" <<'PY'
from pathlib import Path
import sys

root = Path(sys.argv[1])
count = 0
for path in root.rglob("*.py"):
    compile(path.read_bytes(), str(path), "exec")
    count += 1
print(f"parsed {count} Python files")
PY

echo "[2/6] Checking shell syntax"
while IFS= read -r -d '' path; do
    bash -n "$path"
done < <(find "$ROOT" -type f -name '*.sh' -print0)

echo "[3/6] Testing composed runtime verification"
python3 -m unittest discover \
  -s "$ROOT/research/sgx-tdx-attestation/common" \
  -p 'test_*.py'

echo "[4/6] Testing commissioning verification and result parser"
python3 "$ROOT/commissioning_phase/test_ima_verifier.py"
python3 "$ROOT/evaluation/commissioning_latency/test_harness_v2.py"

echo "[5/6] Testing scalability proof and audit modes"
python3 "$ROOT/evaluation/scalability/test_scale_common.py"
python3 "$ROOT/evaluation/scalability/test_audit_modes.py"

echo "[6/6] Testing security-event classification"
python3 "$ROOT/evaluation/security_events/test_security_events.py"

echo "Offline tests passed"
