#!/usr/bin/env python3
"""Prepare the measured Vordr bundle and pinned gotpm artifact."""

import argparse
import gzip
import hashlib
import json
import os
from pathlib import Path
import shutil
import tarfile
from datetime import datetime, timezone


REQUIRED_PROTOCOL_FILES = (
    "setup_cvm_protocol.sh",
    "tdx-server/tdx_attestation_server.py",
    "common/__init__.py",
    "common/protocol.py",
    "common/ima_rtmr3.py",
    "common/ima_stream.py",
    "common/vtpm_quote.py",
    "common/runtime_agent.py",
)


def sha256_file(path):
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def repository_revision(_root):
    """Return an explicit revision without exposing a local Git identity."""
    return os.environ.get("VORDR_ARTIFACT_REVISION", "anonymous-artifact-snapshot")


def add_deterministic_file(archive, source, arcname):
    info = archive.gettarinfo(str(source), arcname=arcname)
    info.uid = 0
    info.gid = 0
    info.uname = "root"
    info.gname = "root"
    info.mtime = 0
    if source.name == "setup_cvm_protocol.sh":
        info.mode = 0o755
    with source.open("rb") as handle:
        archive.addfile(info, handle)


def build_protocol_archive(protocol_root, output):
    members = {}
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("wb") as raw:
        with gzip.GzipFile(filename="", mode="wb", fileobj=raw, mtime=0) as zipped:
            with tarfile.open(fileobj=zipped, mode="w") as archive:
                for relative in REQUIRED_PROTOCOL_FILES:
                    source = protocol_root / relative
                    if not source.is_file():
                        raise FileNotFoundError(f"missing protocol source: {source}")
                    arcname = f"vordr-protocol/{relative}"
                    add_deterministic_file(archive, source, arcname)
                    members[relative] = sha256_file(source)
    return members


def parse_args():
    root = Path(__file__).resolve().parents[1]
    parser = argparse.ArgumentParser(
        description=(
            "Create a deterministic Vordr archive and install a "
            "caller-pinned, SHA-256-verified prebuilt gotpm artifact."
        )
    )
    parser.add_argument("--gotpm-binary", required=True, type=Path)
    parser.add_argument("--gotpm-sha256", required=True)
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=root / "commissioning_phase" / "artifacts",
    )
    return parser.parse_args()


def main():
    args = parse_args()
    expected = args.gotpm_sha256.lower()
    if len(expected) != 64 or any(ch not in "0123456789abcdef" for ch in expected):
        raise SystemExit("--gotpm-sha256 must be exactly 64 hexadecimal characters")

    source_gotpm = args.gotpm_binary.resolve()
    if not source_gotpm.is_file():
        raise SystemExit(f"gotpm binary does not exist: {source_gotpm}")
    actual = sha256_file(source_gotpm)
    if actual != expected:
        raise SystemExit(
            f"gotpm SHA-256 mismatch: expected={expected}, actual={actual}"
        )

    repo_root = Path(__file__).resolve().parents[1]
    protocol_root = repo_root / "research" / "sgx-tdx-attestation"
    output_dir = args.output_dir.resolve()
    output_dir.mkdir(parents=True, exist_ok=True)
    gotpm_output = output_dir / "gotpm"
    archive_output = output_dir / "vordr-protocol.tar.gz"
    manifest_output = output_dir / "manifest.json"

    if source_gotpm != gotpm_output:
        shutil.copyfile(source_gotpm, gotpm_output)
    os.chmod(gotpm_output, 0o755)
    members = build_protocol_archive(protocol_root, archive_output)

    manifest = {
        "schema_version": 1,
        "created_utc": datetime.now(timezone.utc).isoformat(),
        "repository_commit": repository_revision(repo_root),
        "gotpm": {
            "filename": gotpm_output.name,
            "sha256": sha256_file(gotpm_output),
            "source_path": source_gotpm.name,
        },
        "protocol_archive": {
            "filename": archive_output.name,
            "sha256": sha256_file(archive_output),
            "members": members,
        },
    }
    with manifest_output.open("w", encoding="utf-8") as handle:
        json.dump(manifest, handle, indent=2, sort_keys=True)
        handle.write("\n")

    print(f"gotpm:   {gotpm_output}")
    print(f"sha256:  {manifest['gotpm']['sha256']}")
    print(f"bundle:  {archive_output}")
    print(f"sha256:  {manifest['protocol_archive']['sha256']}")
    print(f"manifest:{manifest_output}")


if __name__ == "__main__":
    main()
