#!/usr/bin/env python3
"""Measure one full Vordr TDX-Vordr commissioning sample."""

import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import sys
import time


REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from commissioning_phase.asp_client import ASPClient  # noqa: E402


def required_env(name):
    value = os.environ.get(name, "").strip()
    if not value:
        raise RuntimeError(f"required environment variable is unset: {name}")
    return value


def expected_gcp_metadata():
    return {
        "project_id": required_env("GCP_PROJECT"),
        "zone": required_env("ZONE"),
        "machine_type": required_env("MACHINE_TYPE"),
        "image_project": required_env("IMAGE_PROJECT"),
        "image": required_env("IMAGE"),
        "boot_disk_size_gb": int(required_env("BOOT_DISK_SIZE_GB")),
        "boot_disk_type": required_env("BOOT_DISK_TYPE"),
        "vtpm_enabled": True,
    }


def parse_args():
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--sample-idx", required=True, type=int)
    parser.add_argument("--keep-cvm", action="store_true")
    return parser.parse_args()


def main():
    args = parse_args()
    args.out.parent.mkdir(parents=True, exist_ok=True)
    controller_url = required_env("SGX_CONTROLLER_URL")
    private_key = Path(
        os.environ.get(
            "ASP_PRIVATE_KEY",
            str(REPO_ROOT / "commissioning_phase" / "asp_private_key"),
        )
    ).expanduser().resolve()
    if not private_key.is_file():
        raise RuntimeError(f"ASP private key is missing: {private_key}")

    started_utc = datetime.now(timezone.utc).isoformat()
    rpc_started = time.perf_counter_ns()
    client = None
    cvm_id = ""
    document = {
        "schema_version": 2,
        "condition": "tdx-vordr",
        "sample_idx": args.sample_idx,
        "start_utc": started_utc,
        "success": False,
    }

    try:
        client = ASPClient(controller_url, str(private_key))
        if (
            not client.controller_quote_verified
            and os.environ.get("VORDR_ALLOW_UNVERIFIED_WEN") != "1"
        ):
            raise RuntimeError(
                "controller SGX quote/public-key binding was not verified; "
                "set VORDR_ALLOW_UNVERIFIED_WEN=1 only for development"
            )
        result = client.start_cvm()
        rpc_ms = round((time.perf_counter_ns() - rpc_started) / 1_000_000, 3)
        if not result:
            raise RuntimeError("controller response signature verification failed")

        document["driver_rpc_ms"] = rpc_ms
        document["controller_result"] = result
        if not result.get("success"):
            raise RuntimeError(result.get("error", "controller rejected commissioning"))

        state = result["state"]
        cvm_id = state["cvm_id"]
        timing = result["timing"]
        phases = timing["segments"]
        total_ms = float(timing["total_ms"])
        phase_sum_ms = round(sum(float(value) for value in phases.values()), 3)
        if abs(total_ms - phase_sum_ms) > 0.01:
            raise RuntimeError(
                f"controller phase accounting mismatch: total={total_ms}, "
                f"sum={phase_sum_ms}"
            )

        expected = expected_gcp_metadata()
        actual = result["metadata"]["gcp"]
        mismatches = {
            key: {"expected": value, "actual": actual.get(key)}
            for key, value in expected.items()
            if actual.get(key) != value
        }
        if mismatches:
            raise RuntimeError(
                "controller/baseline configuration mismatch: "
                + json.dumps(mismatches, sort_keys=True)
            )

        document.update(
            {
                "success": True,
                "cvm_id": cvm_id,
                "ip_address": state["ip_address"],
                "ready_utc": datetime.now(timezone.utc).isoformat(),
                "total_ms": total_ms,
                "phases": phases,
                "phase_sum_ms": phase_sum_ms,
                "residual_ms": round(total_ms - phase_sum_ms, 6),
                "raw": timing["raw"],
                "ready_definition": result["ready_definition"],
                "metadata": result["metadata"],
            }
        )
    except Exception as exc:
        document["error"] = str(exc)
        if "controller_result" in document:
            result = document["controller_result"]
            document["controller_failure"] = result
            timing = result.get("timing", {})
            document["total_ms"] = timing.get(
                "total_ms",
                round((time.perf_counter_ns() - rpc_started) / 1_000_000, 3),
            )
            document["phases"] = timing.get("segments", {})
            document["raw"] = timing.get("raw", {})
        else:
            document["total_ms"] = round(
                (time.perf_counter_ns() - rpc_started) / 1_000_000, 3
            )
            document["phases"] = {}
            document["raw"] = {}
    finally:
        if client is not None and cvm_id and not args.keep_cvm:
            teardown_started = time.perf_counter_ns()
            try:
                stopped = client.stop_cvm(cvm_id)
                document["teardown_success"] = bool(
                    stopped and stopped.get("success")
                )
                if not document["teardown_success"]:
                    document["teardown_error"] = str(stopped)
            except Exception as exc:
                document["teardown_success"] = False
                document["teardown_error"] = str(exc)
            document["teardown_ms"] = round(
                (time.perf_counter_ns() - teardown_started) / 1_000_000, 3
            )
        elif args.keep_cvm and cvm_id:
            document["kept_cvm"] = True
            document["teardown_ms"] = None

        document.pop("controller_result", None)
        with args.out.open("w", encoding="utf-8") as handle:
            json.dump(document, handle, indent=2, sort_keys=True)
            handle.write("\n")

    print(
        f"[tdx-vordr] sample={args.sample_idx} "
        f"success={document['success']} total_ms={document['total_ms']} "
        f"out={args.out}"
    )
    raise SystemExit(0 if document["success"] else 1)


if __name__ == "__main__":
    main()
