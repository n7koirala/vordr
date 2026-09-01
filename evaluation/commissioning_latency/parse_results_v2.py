#!/usr/bin/env python3
"""Validate and aggregate Vordr commissioning samples."""

import argparse
import csv
import json
import math
from pathlib import Path
from statistics import fmean, stdev


PHASES = (
    "cloud_orchestration_ms",
    "boot_and_access_ms",
    "guest_security_ms",
    "protocol_dependencies_ms",
    "vtpm_gotpm_ms",
    "agent_bootstrap_ms",
    "wen_first_verification_ms",
    "wen_boot_ms",
)
REQUIRED = {
    "native": PHASES[:2],
    "tdx-only": PHASES[:2],
    "tdx-vordr": PHASES[:7],
    "wen-boot": ("wen_boot_ms",),
}
REQUIRED_RUNTIME_CHECKS = (
    "binary_ascii_count",
    "binary_ascii_hashes",
    "vtpm_signature",
    "vtpm_nonce",
    "vtpm_quote",
    "ak_bind_consistent",
    "ak_rtmr_step",
    "rtmr3_replay",
    "rtmr3_metadata",
    "pcr10_signed_prefix",
    "pcr10_prefix_count",
)
T95 = {
    1: 12.706,
    2: 4.303,
    3: 3.182,
    4: 2.776,
    5: 2.571,
    6: 2.447,
    7: 2.365,
    8: 2.306,
    9: 2.262,
    10: 2.228,
    11: 2.201,
    12: 2.179,
    13: 2.160,
    14: 2.145,
    15: 2.131,
    16: 2.120,
    17: 2.110,
    18: 2.101,
    19: 2.093,
    20: 2.086,
    24: 2.064,
    30: 2.042,
}


def critical95(degrees):
    if degrees in T95:
        return T95[degrees]
    if degrees < 24:
        return T95[max(key for key in T95 if key < degrees)]
    if degrees < 30:
        return T95[24]
    return 1.96


def confidence95(values):
    if len(values) < 2:
        return 0.0
    return critical95(len(values) - 1) * stdev(values) / math.sqrt(len(values))


def numeric(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def normalize_metadata(document):
    metadata = document.get("metadata", {})
    if document["condition"] == "tdx-vordr":
        metadata = metadata.get("gcp", {})
    return {
        "project": metadata.get("project", metadata.get("project_id")),
        "zone": metadata.get("zone"),
        "machine_type": metadata.get("machine_type"),
        "image_project": metadata.get("image_project"),
        "image": metadata.get("image"),
        "boot_disk_size_gb": metadata.get("boot_disk_size_gb"),
        "boot_disk_type": metadata.get("boot_disk_type"),
        "vtpm_enabled": metadata.get("vtpm_enabled"),
    }


def validate_success(document, path):
    condition = document.get("condition")
    if condition not in REQUIRED:
        raise ValueError(f"{path}: unknown condition {condition!r}")
    phases = document.get("phases") or {}
    missing = [name for name in REQUIRED[condition] if name not in phases]
    if missing:
        raise ValueError(f"{path}: successful sample lacks phases {missing}")
    for name in REQUIRED[condition]:
        value = phases[name]
        if not numeric(value) or value < 0:
            raise ValueError(f"{path}: invalid {name}={value!r}")
    total = document.get("total_ms")
    if not numeric(total) or total < 0:
        raise ValueError(f"{path}: invalid total_ms={total!r}")
    phase_sum = sum(float(phases[name]) for name in REQUIRED[condition])
    if abs(float(total) - phase_sum) > 0.05:
        raise ValueError(
            f"{path}: phases do not partition total: "
            f"total={total}, phase_sum={phase_sum}"
        )
    if condition == "tdx-vordr" and "TRUSTED" not in document.get(
        "ready_definition", ""
    ):
        raise ValueError(f"{path}: Vordr endpoint is not first TRUSTED result")
    if condition == "tdx-vordr":
        raw = document.get("raw") or {}
        for name in (
            "gotpm_install_ms",
            "gotpm_validation_ms",
            "provenance_capture_ms",
            "agent_ready_ms",
            "wen_first_full_verify_ms",
        ):
            if not numeric(raw.get(name)) or raw[name] < 0:
                raise ValueError(f"{path}: missing/invalid raw timer {name}")
        agent = raw.get("agent_internal") or {}
        if agent.get("ak_source") != "gotpm":
            raise ValueError(f"{path}: protocol agent did not use gotpm")
        verification = raw.get("wen_verification") or {}
        runtime = verification.get("runtime") or {}
        checks = runtime.get("checks") or {}
        failed = [
            name for name in REQUIRED_RUNTIME_CHECKS
            if checks.get(name) is not True
        ]
        if (
            verification.get("verdict") != "TRUSTED"
            or runtime.get("verdict") != "CLEAN"
            or runtime.get("ima_verified") is not True
            or failed
        ):
            raise ValueError(
                f"{path}: incomplete composed verification; failed={failed}"
            )
        protocol = (document.get("metadata") or {}).get("protocol") or {}
        manifest = protocol.get("artifact_manifest") or {}
        gotpm_sha = (manifest.get("gotpm") or {}).get("sha256", "")
        installed = "".join(raw.get("installed_versions") or [])
        if len(gotpm_sha) != 64 or (
            f"{gotpm_sha}  /usr/local/bin/gotpm" not in installed
        ):
            raise ValueError(
                f"{path}: installed gotpm hash/provenance does not match manifest"
            )


def read_documents(root):
    documents = []
    for condition in REQUIRED:
        for path in sorted((root / condition).glob("attempt-*.json")):
            try:
                document = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError) as exc:
                raise ValueError(f"invalid sample JSON {path}: {exc}") from exc
            document["_path"] = str(path.relative_to(root))
            if document.get("condition") != condition:
                raise ValueError(
                    f"{path}: directory says {condition!r}, document says "
                    f"{document.get('condition')!r}"
                )
            if document.get("success") is True:
                validate_success(document, path)
            documents.append(document)
    return documents


def assert_matched_platform(documents):
    values = {}
    for document in documents:
        if document.get("success") is not True:
            continue
        if document.get("condition") not in ("native", "tdx-only", "tdx-vordr"):
            continue
        metadata = normalize_metadata(document)
        values.setdefault(document["condition"], set()).add(
            tuple(sorted(metadata.items()))
        )
    for condition, configs in values.items():
        if len(configs) != 1:
            raise ValueError(f"{condition}: successful samples used multiple platforms")
    distinct = {next(iter(configs)) for configs in values.values() if configs}
    if len(distinct) > 1:
        rendered = {
            condition: dict(next(iter(configs)))
            for condition, configs in values.items()
        }
        raise ValueError(
            "Native/TDX/TDX-Vordr platform mismatch: "
            + json.dumps(rendered, sort_keys=True)
        )


def assert_counts(root, documents):
    metadata_path = root / "run_metadata.json"
    if not metadata_path.is_file():
        return
    metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
    required = int(metadata["successful_samples_required"])
    expected = set(metadata.get("successes", {}))
    if metadata.get("wen_boot") is not None:
        expected.add("wen-boot")
    counts = {
        condition: sum(
            doc.get("success") is True and doc.get("condition") == condition
            for doc in documents
        )
        for condition in expected
    }
    wrong = {key: value for key, value in counts.items() if value != required}
    if wrong:
        raise ValueError(
            f"expected exactly {required} successful samples per condition: {wrong}"
        )


def make_rows(documents):
    rows = []
    for document in documents:
        phases = document.get("phases") or {}
        row = {
            "file": document["_path"],
            "condition": document.get("condition"),
            "sample_idx": document.get("sample_idx"),
            "success": document.get("success"),
            "total_ms": document.get("total_ms"),
            "teardown_ms": document.get("teardown_ms"),
            "error": document.get("error", ""),
        }
        for phase in PHASES:
            row[phase] = phases.get(phase)
        rows.append(row)
    return rows


def make_summary(documents):
    summary = {}
    for condition in REQUIRED:
        accepted = [
            float(doc["total_ms"])
            for doc in documents
            if doc.get("condition") == condition and doc.get("success") is True
        ]
        if not accepted:
            continue
        summary[condition] = {
            "n": len(accepted),
            "mean_ms": fmean(accepted),
            "stdev_ms": stdev(accepted) if len(accepted) > 1 else 0.0,
            "ci95_ms": confidence95(accepted),
            "min_ms": min(accepted),
            "max_ms": max(accepted),
        }
    return summary


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", required=True, type=Path)
    args = parser.parse_args()
    root = args.root.resolve()
    documents = read_documents(root)
    if not documents:
        raise SystemExit(f"no sample JSON found under {root}")
    assert_counts(root, documents)
    assert_matched_platform(documents)
    rows = make_rows(documents)
    csv_path = root / "all_samples.csv"
    with csv_path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    summary = make_summary(documents)
    (root / "summary.json").write_text(
        json.dumps(summary, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    print(f"[parse] validated {len(documents)} attempts -> {csv_path}")


if __name__ == "__main__":
    main()
