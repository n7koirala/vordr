#!/usr/bin/env python3
"""Measure one Native or TDX infrastructure-ready sample."""

import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import secrets
import subprocess
import time


def required_env(name):
    value = os.environ.get(name, "").strip()
    if not value:
        raise RuntimeError(f"required environment variable is unset: {name}")
    return value


def run(command, timeout=900, check=True):
    return subprocess.run(
        command,
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        timeout=timeout,
        check=check,
    )


def gcloud_base():
    return ["gcloud", "compute", "instances"]


def wait_for_ssh(ip_address, user, key_path, timeout):
    started = time.perf_counter_ns()
    deadline = time.monotonic() + timeout
    attempts = 0
    backoff = 0.5
    last_error = ""
    command = [
        "ssh",
        "-o", "StrictHostKeyChecking=no",
        "-o", "UserKnownHostsFile=/dev/null",
        "-o", "BatchMode=yes",
        "-o", "ConnectTimeout=5",
        "-o", "IdentitiesOnly=yes",
        "-i", str(key_path),
        f"{user}@{ip_address}",
        "true",
    ]
    while time.monotonic() < deadline:
        attempts += 1
        result = run(command, timeout=15, check=False)
        if result.returncode == 0:
            return {
                "attempts": attempts,
                "elapsed_ms": round(
                    (time.perf_counter_ns() - started) / 1_000_000, 3
                ),
            }
        last_error = result.stderr.strip()[-500:]
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            break
        time.sleep(min(backoff, remaining))
        backoff = min(5.0, backoff * 1.5)
    raise TimeoutError(
        f"SSH did not become ready within {timeout}s after {attempts} attempts: "
        f"{last_error}"
    )


def parse_args():
    parser = argparse.ArgumentParser()
    parser.add_argument("--condition", required=True, choices=("native", "tdx-only"))
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--sample-idx", required=True, type=int)
    parser.add_argument("--keep-vm", action="store_true")
    return parser.parse_args()


def main():
    args = parse_args()
    args.out.parent.mkdir(parents=True, exist_ok=True)
    project = required_env("GCP_PROJECT")
    zone = required_env("ZONE")
    machine_type = required_env("MACHINE_TYPE")
    image_project = required_env("IMAGE_PROJECT")
    image = required_env("IMAGE")
    disk_size = required_env("BOOT_DISK_SIZE_GB")
    disk_type = required_env("BOOT_DISK_TYPE")
    ssh_key = Path(required_env("SSH_KEY")).expanduser().resolve()
    ssh_user = required_env("SSH_USER")
    ssh_timeout = int(os.environ.get("SSH_READY_TIMEOUT", "240"))
    network_tag = os.environ.get(
        "BASELINE_NETWORK_TAG", "vordr-commissioning-baseline"
    )
    if not ssh_key.is_file() or not Path(f"{ssh_key}.pub").is_file():
        raise RuntimeError(f"SSH key pair is missing: {ssh_key}[.pub]")

    name = (
        f"vordr-comm-{args.condition.replace('-only', '')}-"
        f"{args.sample_idx}-{secrets.token_hex(4)}"
    )
    started_utc = datetime.now(timezone.utc).isoformat()
    started_ns = time.perf_counter_ns()
    created = False
    create_attempted = False
    ready_ns = None
    error = ""
    raw = {}
    phases = {}
    teardown_ms = None

    try:
        public_key = Path(f"{ssh_key}.pub").read_text(encoding="utf-8").strip()
        create_command = gcloud_base() + [
            "create", name,
            f"--project={project}",
            f"--zone={zone}",
            f"--machine-type={machine_type}",
            f"--image-project={image_project}",
            f"--image={image}",
            f"--boot-disk-size={disk_size}GB",
            f"--boot-disk-type={disk_type}",
            "--shielded-vtpm",
            "--shielded-integrity-monitoring",
            "--no-shielded-secure-boot",
            f"--tags={network_tag}",
            (
                f"--metadata=ssh-keys={ssh_user}:{public_key},"
                "enable-oslogin=FALSE,block-project-ssh-keys=TRUE"
            ),
            "--quiet",
        ]
        if args.condition == "tdx-only":
            create_command.extend(
                [
                    "--confidential-compute-type=TDX",
                    "--maintenance-policy=TERMINATE",
                ]
            )

        create_attempted = True
        run(create_command, timeout=900)
        created = True
        describe = run(
            gcloud_base()
            + [
                "describe", name,
                f"--project={project}",
                f"--zone={zone}",
                "--format=value(networkInterfaces[0].accessConfigs[0].natIP)",
            ],
            timeout=120,
        )
        ip_address = describe.stdout.strip()
        if not ip_address:
            raise RuntimeError("GCP returned no external IP")
        cloud_boundary_ns = time.perf_counter_ns()
        phases["cloud_orchestration_ms"] = round(
            (cloud_boundary_ns - started_ns) / 1_000_000, 3
        )
        raw["instance_create_and_describe_ms"] = phases["cloud_orchestration_ms"]

        ssh = wait_for_ssh(ip_address, ssh_user, ssh_key, ssh_timeout)
        raw["ssh_first_auth_ms"] = ssh["elapsed_ms"]
        raw["ssh_attempts"] = ssh["attempts"]
        ready_ns = time.perf_counter_ns()
        phases["boot_and_access_ms"] = round(
            (ready_ns - cloud_boundary_ns) / 1_000_000, 3
        )

        total_ms = round(sum(phases.values()), 3)
        document = {
            "schema_version": 2,
            "condition": args.condition,
            "sample_idx": args.sample_idx,
            "vm_name": name,
            "ip_address": ip_address,
            "start_utc": started_utc,
            "ready_utc": datetime.now(timezone.utc).isoformat(),
            "total_ms": total_ms,
            "phases": phases,
            "phase_sum_ms": round(sum(phases.values()), 3),
            "residual_ms": round(total_ms - sum(phases.values()), 6),
            "raw": raw,
            "success": True,
            "ready_definition": "first authenticated administrative SSH access",
            "metadata": {
                "project": project,
                "zone": zone,
                "machine_type": machine_type,
                "image_project": image_project,
                "image": image,
                "boot_disk_size_gb": int(disk_size),
                "boot_disk_type": disk_type,
                "vtpm_enabled": True,
                "network_tag": network_tag,
            },
        }
    except Exception as exc:
        error = str(exc)
        failed_ns = time.perf_counter_ns()
        document = {
            "schema_version": 2,
            "condition": args.condition,
            "sample_idx": args.sample_idx,
            "vm_name": name,
            "start_utc": started_utc,
            "total_ms": round((failed_ns - started_ns) / 1_000_000, 3),
            "phases": phases,
            "raw": raw,
            "success": False,
            "error": error,
        }
    finally:
        if create_attempted and not args.keep_vm:
            teardown_started = time.perf_counter_ns()
            delete_result = run(
                gcloud_base()
                + [
                    "delete", name, f"--project={project}",
                    f"--zone={zone}", "--quiet",
                ],
                timeout=900,
                check=False,
            )
            teardown_ms = round(
                (time.perf_counter_ns() - teardown_started) / 1_000_000, 3
            )
            document["teardown_ms"] = teardown_ms
            delete_error = delete_result.stderr.strip()
            absent = "not found" in delete_error.lower()
            document["teardown_success"] = (
                delete_result.returncode == 0 or (not created and absent)
            )
            if not document["teardown_success"]:
                document["teardown_error"] = delete_result.stderr.strip()[-1000:]
        elif args.keep_vm:
            document["teardown_ms"] = None
            document["kept_vm"] = True

        with args.out.open("w", encoding="utf-8") as handle:
            json.dump(document, handle, indent=2, sort_keys=True)
            handle.write("\n")

    print(
        f"[{args.condition}] sample={args.sample_idx} "
        f"success={document['success']} total_ms={document['total_ms']} "
        f"out={args.out}"
    )
    raise SystemExit(0 if document["success"] else 1)


if __name__ == "__main__":
    main()
