#!/usr/bin/env python3
"""Collect five successful samples per commissioning condition."""

import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import random
import subprocess
import sys


HERE = Path(__file__).resolve().parent
REPO_ROOT = HERE.parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from commissioning_phase.asp_client import ASPClient  # noqa: E402


CONDITIONS = ("native", "tdx-only", "tdx-vordr")
REQUIRED_ENV = (
    "GCP_PROJECT",
    "ZONE",
    "MACHINE_TYPE",
    "IMAGE_PROJECT",
    "IMAGE",
    "BOOT_DISK_SIZE_GB",
    "BOOT_DISK_TYPE",
    "SSH_KEY",
    "SSH_USER",
    "SGX_CONTROLLER_URL",
)


def sha256_file(path):
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def run(command, check=False):
    print("+", " ".join(str(item) for item in command), flush=True)
    return subprocess.run([str(item) for item in command], check=check)


def preflight():
    missing = [name for name in REQUIRED_ENV if not os.environ.get(name, "").strip()]
    if missing:
        raise RuntimeError(
            "required benchmark environment is unset: " + ", ".join(missing)
        )

    ssh_key = Path(os.environ["SSH_KEY"]).expanduser()
    if not ssh_key.is_file() or not Path(f"{ssh_key}.pub").is_file():
        raise RuntimeError(f"SSH key pair missing: {ssh_key}[.pub]")

    artifacts = REPO_ROOT / "commissioning_phase" / "artifacts"
    manifest_path = artifacts / "manifest.json"
    if not manifest_path.is_file():
        raise RuntimeError(
            f"artifact manifest missing: {manifest_path}; run "
            "commissioning_phase/prepare_protocol_artifacts.py first"
        )
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    for section in ("gotpm", "protocol_archive"):
        item = manifest[section]
        path = artifacts / item["filename"]
        actual = sha256_file(path)
        if actual != item["sha256"]:
            raise RuntimeError(
                f"{section} hash mismatch: expected={item['sha256']}, actual={actual}"
            )

    controller = os.environ["SGX_CONTROLLER_URL"].rstrip("/")
    private_key = Path(
        os.environ.get(
            "ASP_PRIVATE_KEY",
            str(REPO_ROOT / "commissioning_phase" / "asp_private_key"),
        )
    ).expanduser()
    client = ASPClient(controller, str(private_key))
    if (
        not client.controller_quote_verified
        and os.environ.get("VORDR_ALLOW_UNVERIFIED_WEN") != "1"
    ):
        raise RuntimeError(
            "controller SGX quote/public-key binding was not verified"
        )
    remote = client.commissioning_preflight()
    if not remote or not remote.get("success"):
        raise RuntimeError(
            "controller commissioning preflight failed: "
            + str(remote.get("error") if remote else remote)
        )
    if (
        remote.get("wen_environment") != "sgx"
        and os.environ.get("VORDR_ALLOW_UNVERIFIED_WEN") != "1"
    ):
        raise RuntimeError(
            "controller is not running in SGX mode: "
            + str(remote.get("wen_environment"))
        )

    expected_gcp = {
        "project_id": os.environ["GCP_PROJECT"],
        "zone": os.environ["ZONE"],
        "machine_type": os.environ["MACHINE_TYPE"],
        "image_project": os.environ["IMAGE_PROJECT"],
        "image": os.environ["IMAGE"],
        "boot_disk_size_gb": int(os.environ["BOOT_DISK_SIZE_GB"]),
        "boot_disk_type": os.environ["BOOT_DISK_TYPE"],
        "vtpm_enabled": True,
    }
    mismatches = {
        key: {"expected": value, "controller": remote["gcp"].get(key)}
        for key, value in expected_gcp.items()
        if remote["gcp"].get(key) != value
    }
    remote_manifest = remote["protocol"]["artifact_manifest"]
    for section in ("gotpm", "protocol_archive"):
        expected_hash = manifest[section]["sha256"]
        actual_hash = remote_manifest.get(section, {}).get("sha256")
        if actual_hash != expected_hash:
            mismatches[f"{section}_sha256"] = {
                "expected": expected_hash,
                "controller": actual_hash,
            }
    if mismatches:
        raise RuntimeError(
            "driver/controller paper configuration mismatch: "
            + json.dumps(mismatches, sort_keys=True)
        )

    image_check = subprocess.run(
        [
            "gcloud", "compute", "images", "describe", os.environ["IMAGE"],
            "--project", os.environ["IMAGE_PROJECT"],
            "--format=value(name,status,selfLink)",
        ],
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    if image_check.returncode != 0:
        raise RuntimeError(
            "pinned image could not be resolved: " + image_check.stderr.strip()
        )
    if "READY" not in image_check.stdout:
        raise RuntimeError(
            "pinned image is not READY: " + image_check.stdout.strip()
        )
    return {
        "artifact_manifest": manifest,
        "controller_url": controller,
        "controller_preflight": remote,
        "image_description": image_check.stdout.strip(),
    }


def load_sample(path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {"success": False, "error": "sample driver produced no valid JSON"}


def existing_progress(root, condition):
    paths = sorted((root / condition).glob("attempt-*.json"))
    samples = [load_sample(path) for path in paths]
    return (
        sum(sample.get("success") is True for sample in samples),
        len(paths),
    )


def sample_command(condition, output, sample_index):
    if condition in ("native", "tdx-only"):
        return [
            sys.executable,
            HERE / "time_vm.py",
            "--condition", condition,
            "--out", output,
            "--sample-idx", str(sample_index),
        ]
    return [
        sys.executable,
        HERE / "time_tdx_vordr.py",
        "--out", output,
        "--sample-idx", str(sample_index),
    ]


def collect_conditions(root, requested, successful_target, max_attempts, seed):
    rng = random.Random(seed)
    progress = {
        condition: existing_progress(root, condition) for condition in requested
    }
    successes = {condition: value[0] for condition, value in progress.items()}
    attempts = {condition: value[1] for condition, value in progress.items()}

    while any(successes[name] < successful_target for name in requested):
        block = [
            name for name in requested if successes[name] < successful_target
        ]
        rng.shuffle(block)
        print(f"[block] order={','.join(block)}", flush=True)
        for condition in block:
            if attempts[condition] >= max_attempts:
                raise RuntimeError(
                    f"{condition} reached {max_attempts} attempts with only "
                    f"{successes[condition]} successful samples"
                )
            attempt = attempts[condition]
            sample_index = successes[condition]
            output = (
                root
                / condition
                / f"attempt-{attempt:03d}-sample-{sample_index:02d}.json"
            )
            output.parent.mkdir(parents=True, exist_ok=True)
            completed = run(sample_command(condition, output, sample_index))
            attempts[condition] += 1
            sample = load_sample(output)
            if sample.get("success") is True and sample.get(
                "teardown_success"
            ) is False:
                raise RuntimeError(
                    f"{condition} reached readiness but resource cleanup failed; "
                    f"inspect {output} and remove the leaked resource before resuming"
                )
            if completed.returncode == 0 and sample.get("success") is True:
                successes[condition] += 1
                print(
                    f"[accepted] {condition}: "
                    f"{successes[condition]}/{successful_target}",
                    flush=True,
                )
            else:
                print(
                    f"[failed] {condition} attempt={attempt}: "
                    f"{sample.get('error', 'driver failed')}",
                    flush=True,
                )
    return successes, attempts


def collect_boot(root, successful_target, max_attempts, mode):
    successes, attempts = existing_progress(root, "wen-boot")
    while successes < successful_target:
        if attempts >= max_attempts:
            raise RuntimeError(
                f"WEN boot reached {max_attempts} attempts with "
                f"{successes} successful samples"
            )
        output = (
            root
            / "wen-boot"
            / f"attempt-{attempts:03d}-sample-{successes:02d}.json"
        )
        output.parent.mkdir(parents=True, exist_ok=True)
        run(
            [
                "bash",
                HERE / "time_sgx_controller_boot.sh",
                "--out", output,
                "--sample-idx", str(successes),
                "--mode", mode,
            ]
        )
        sample = load_sample(output)
        attempts += 1
        if sample.get("success") is True:
            successes += 1
            print(
                f"[accepted] wen-boot: {successes}/{successful_target}",
                flush=True,
            )
        else:
            print(
                f"[failed] wen-boot attempt={attempts - 1}: "
                f"{sample.get('error', 'boot driver failed')}",
                flush=True,
            )
    return successes, attempts


def parse_args():
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", type=Path)
    parser.add_argument("--successful-samples", type=int, default=5)
    parser.add_argument("--max-attempts", type=int, default=15)
    parser.add_argument("--seed", type=int, default=20260822)
    parser.add_argument("--skip-native", action="store_true")
    parser.add_argument("--skip-tdx-only", action="store_true")
    parser.add_argument("--skip-tdx-vordr", action="store_true")
    parser.add_argument("--skip-wen-boot", action="store_true")
    parser.add_argument(
        "--resume",
        action="store_true",
        help="Continue an interrupted run in an existing --root directory",
    )
    parser.add_argument(
        "--preflight-only",
        action="store_true",
        help="Validate artifacts, WEN, image, and matched configuration without VMs",
    )
    parser.add_argument(
        "--wen-boot-mode",
        choices=("sgx", "gramine-direct", "direct"),
        default=os.environ.get("SGX_BOOT_MODE", "sgx"),
    )
    return parser.parse_args()


def main():
    args = parse_args()
    if args.successful_samples < 1:
        raise SystemExit("--successful-samples must be positive")
    root = args.root or (
        REPO_ROOT
        / "evaluation"
        / "results"
        / "commissioning"
        / datetime.now(timezone.utc).strftime("vordr-%Y%m%dT%H%M%SZ")
    )
    preflight_data = preflight()
    if args.preflight_only:
        print(json.dumps(preflight_data, indent=2, sort_keys=True))
        return
    root = root.resolve()
    if root.exists():
        if not args.resume:
            raise SystemExit(f"result directory already exists: {root}; use --resume")
    else:
        root.mkdir(parents=True)
    requested = [
        condition
        for condition, skipped in (
            ("native", args.skip_native),
            ("tdx-only", args.skip_tdx_only),
            ("tdx-vordr", args.skip_tdx_vordr),
        )
        if not skipped
    ]

    successes, attempts = collect_conditions(
        root, requested, args.successful_samples, args.max_attempts, args.seed
    )
    boot = None
    if not args.skip_wen_boot:
        boot = collect_boot(
            root, args.successful_samples, args.max_attempts, args.wen_boot_mode
        )

    metadata = {
        "schema_version": 2,
        "created_utc": datetime.now(timezone.utc).isoformat(),
        "successful_samples_required": args.successful_samples,
        "random_seed": args.seed,
        "successes": successes,
        "attempts": attempts,
        "wen_boot": boot,
        "environment": {name: os.environ[name] for name in REQUIRED_ENV},
        "preflight": preflight_data,
    }
    (root / "run_metadata.json").write_text(
        json.dumps(metadata, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    run([sys.executable, HERE / "parse_results_v2.py", "--root", root], check=True)
    if set(successes) == set(CONDITIONS):
        run(
            [sys.executable, HERE / "plot_commissioning_v2.py", "--root", root],
            check=True,
        )
    else:
        print("[plot] skipped because this debug run omitted a primary condition")
    print(f"[complete] results={root}")


if __name__ == "__main__":
    main()
