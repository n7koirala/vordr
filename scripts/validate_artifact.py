#!/usr/bin/env python3
"""Validate the submitted Vordr source artifact and required runtime data."""

from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
GOTPM_SHA256 = "9839ab7de3addbdaa9e5995202913b7920a46ae08698ce3afeb0ef33f363ad37"

REQUIRED = (
    "ARTIFACT_MANIFEST.json",
    "commissioning_phase/artifacts/gotpm",
    "commissioning_phase/artifacts/manifest.json",
    "commissioning_phase/artifacts/vordr-protocol.tar.gz",
    "commissioning_phase/reference_manifest.json",
    "research/tdx-dcap-attestation/collateral/00806F050000_tcb_info.json",
    "research/tdx-dcap-attestation/collateral/00806F050000_qe_identity.json",
    "research/sgx-tdx-attestation/common/runtime_agent.py",
    "research/sgx-tdx-attestation/common/runtime_verifier.py",
    "research/sgx-tdx-attestation/common/vtpm_quote.py",
    "research/sgx-tdx-attestation/tdx-server/tdx_attestation_server.py",
)

ALLOWED_JSON = frozenset(
    {
        "ARTIFACT_MANIFEST.json",
        "commissioning_phase/artifacts/manifest.json",
        "commissioning_phase/reference_manifest.json",
        "research/tdx-dcap-attestation/collateral/00806F050000_tcb_info.json",
        "research/tdx-dcap-attestation/collateral/00806F050000_qe_identity.json",
    }
)

FORBIDDEN_DATA_SUFFIXES = {".csv", ".jsonl", ".png", ".log", ".sha256"}

FORBIDDEN_EXACT = (
    "commissioning_phase/asp_private_key",
    "commissioning_phase/gcp_config.env",
    "evaluation/commissioning_latency/benchmark.env",
    "evaluation/commissioning_latency/run_bench.sh",
    "evaluation/commissioning_latency/time_native.sh",
    "evaluation/commissioning_latency/time_tdx_only.sh",
    "evaluation/commissioning_latency/time_tdx_vordr.sh",
    "evaluation/results/security-events/vordr-security-20260820T162502Z/authorization-private.pem",
    "research/incremental_attestation/benchmark_incremental.py",
    "research/incremental_attestation/cvm_attestation_agent.py",
)

# Folders whose recorded data is part of the artifact (co-location study,
# Appendix I). They skip the data-type checks but keep the key and cache checks.
DATA_EXEMPT_DIRS = frozenset({"co-location-tests"})

VM_BACKUP_SUFFIXES = {
    ".img",
    ".qcow",
    ".qcow2",
    ".vmdk",
    ".vdi",
    ".iso",
    ".ova",
    ".ovf",
    ".bak",
    ".backup",
    ".snapshot",
    ".snap",
}


def digest(path: Path) -> str:
    value = hashlib.sha256()
    with path.open("rb") as handle:
        while block := handle.read(1024 * 1024):
            value.update(block)
    return value.hexdigest()




def validate_checksums(path: Path) -> None:
    if not path.is_file():
        raise ValueError("SHA256SUMS is missing")
    failures: list[str] = []
    with path.open(encoding="utf-8") as handle:
        for line_number, line in enumerate(handle, 1):
            line = line.rstrip("\n")
            if not line:
                continue
            try:
                expected, relative = line.split("  ", 1)
            except ValueError as error:
                raise ValueError(f"invalid SHA256SUMS line {line_number}") from error
            target = ROOT / relative
            if not target.is_file() or digest(target) != expected:
                failures.append(relative)
    if failures:
        preview = ", ".join(failures[:5])
        raise ValueError(f"checksum mismatch for {preview}")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--checksums", action="store_true", help="verify SHA256SUMS")
    parser.add_argument("--gzip", action="store_true", help="read retained gzip archives")
    args = parser.parse_args()

    errors: list[str] = []
    files = [path for path in ROOT.rglob("*") if path.is_file()]

    for relative in REQUIRED:
        if not (ROOT / relative).exists():
            errors.append(f"missing required path: {relative}")

    for relative in FORBIDDEN_EXACT:
        if (ROOT / relative).exists():
            errors.append(f"forbidden path present: {relative}")

    for path in files:
        relative = path.relative_to(ROOT)
        lowered_parts = [part.lower() for part in relative.parts]
        if relative.parts[0] in DATA_EXEMPT_DIRS:
            if "__pycache__" in relative.parts or path.suffix == ".pyc":
                errors.append(f"Python cache present: {relative}")
            if path.name.endswith(".key"):
                errors.append(f"private-key file present: {relative}")
            continue
        if path.suffix.lower() == ".tex":
            errors.append(f"TeX source present: {relative}")
        if path.suffix.lower() == ".md" and relative != Path("README.md"):
            errors.append(f"nested Markdown file present: {relative}")
        if path.suffix.lower() == ".pdf":
            errors.append(f"generated PDF present: {relative}")
        if path.name.lower().endswith(".json.gz"):
            errors.append(f"bulk compressed result present: {relative}")
        if path.suffix.lower() in VM_BACKUP_SUFFIXES:
            errors.append(f"VM backup or disk image present: {relative}")
        if path.suffix.lower() in FORBIDDEN_DATA_SUFFIXES:
            errors.append(f"generated experiment data present: {relative}")
        if path.suffix.lower() == ".json" and relative.as_posix() not in ALLOWED_JSON:
            errors.append(f"unexpected JSON data present: {relative}")
        if relative.parts[:2] == ("evaluation", "results") and path.suffix.lower() not in {".py", ".sh"}:
            errors.append(f"non-code result artifact present: {relative}")
        if "__pycache__" in relative.parts or path.suffix == ".pyc":
            errors.append(f"Python cache present: {relative}")
        if relative.parts[:2] == ("evaluation", "results") and any(
            "smoke" in part for part in lowered_parts
        ):
            errors.append(f"smoke result present: {relative}")
        if path.name.endswith(".key"):
            errors.append(f"private-key file present: {relative}")

    gotpm = ROOT / "commissioning_phase/artifacts/gotpm"
    if gotpm.is_file() and digest(gotpm) != GOTPM_SHA256:
        errors.append("pinned gotpm SHA-256 mismatch")

    manifest_path = ROOT / "commissioning_phase/artifacts/manifest.json"
    if manifest_path.is_file():
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            if manifest["gotpm"]["sha256"] != GOTPM_SHA256:
                errors.append("gotpm digest in artifact manifest is incorrect")
            archive = ROOT / "commissioning_phase/artifacts/vordr-protocol.tar.gz"
            if archive.is_file() and digest(archive) != manifest["protocol_archive"]["sha256"]:
                errors.append("Vordr archive digest does not match its manifest")
        except (KeyError, json.JSONDecodeError) as error:
            errors.append(f"invalid protocol artifact manifest: {error}")


    if args.gzip:
        gzip_files = [path for path in files if path.suffix == ".gz"]
        for index, path in enumerate(gzip_files, 1):
            try:
                with gzip.open(path, "rb") as handle:
                    while handle.read(8 * 1024 * 1024):
                        pass
            except (OSError, EOFError) as error:
                errors.append(f"invalid gzip stream {path.relative_to(ROOT)}: {error}")
            if index % 25 == 0 or index == len(gzip_files):
                print(f"[gzip] checked {index}/{len(gzip_files)}")

    if args.checksums:
        try:
            validate_checksums(ROOT / "SHA256SUMS")
        except ValueError as error:
            errors.append(str(error))

    if errors:
        for error in errors:
            print(f"FAIL: {error}", file=sys.stderr)
        return 1

    total_bytes = sum(path.stat().st_size for path in files)
    print(f"Artifact validation passed: {len(files)} files, {total_bytes / 2**30:.2f} GiB")
    print("Pinned gotpm, required manifests, DCAP collateral and source exclusions are valid")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
