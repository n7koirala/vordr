"""Fail-closed, instrumented Vordr CVM commissioning workflow."""

import os
import time

from .gcp_client import GCPClient
from .protocol_commissioning import PhaseTimeline, ProtocolCommissioner, timed
from .utils.crypto import generate_ephemeral_ssh_key


def _public_config(config):
    return {
        "project_id": config["project_id"],
        "zone": config["zone"],
        "image_project": config["image_project"],
        "image": config["image"],
        "machine_type": config["machine_type"],
        "boot_disk_size_gb": config["boot_disk_size_gb"],
        "boot_disk_type": config["boot_disk_type"],
        "vtpm_enabled": config["vtpm_enabled"],
        "network": config["network"],
        "subnet": config["subnet"],
    }


def commission_vordr(controller, request_data, load_config, extend_config):
    """Commission one CVM and return a result plus an optional CVM object."""
    result = {"success": False, "protocol_version": "1.2"}
    raw = {}
    timeline = PhaseTimeline()
    gcp_client = None
    cvm = None
    current_segment = "cloud_orchestration_ms"

    try:
        auth_started = time.perf_counter_ns()
        authenticated = controller._verify_asp_signature(request_data)
        raw["request_auth_ms"] = round(
            (time.perf_counter_ns() - auth_started) / 1_000_000, 3
        )
        if not authenticated:
            raise PermissionError(
                "start-cvm: signature verification failed; only the ASP may start CVMs"
            )

        config = load_config()
        if config is None:
            raise RuntimeError("GCP/benchmark configuration is invalid")
        config = extend_config(config)
        commissioner = ProtocolCommissioner(controller._logger, config)
        gcp_client = GCPClient(config, controller._logger)

        ssh_public_key, ssh_private_key = timed(
            raw, "ssh_keygen_ms", generate_ephemeral_ssh_key
        )
        timed(raw, "firewall_create_ms", gcp_client.setup_firewalls)
        cvm = timed(
            raw,
            "instance_create_ms",
            lambda: gcp_client.provision_cvm(ssh_public_key),
        )
        cvm.set_private_key(ssh_private_key)
        cvm.set_config(config)
        timeline.mark("cloud_orchestration_ms")

        current_segment = "boot_and_access_ms"
        ssh_ready = timed(
            raw,
            "ssh_first_auth_ms",
            lambda: cvm.wait_for_ssh(timeout=config["ssh_ready_timeout"]),
        )
        raw["ssh_attempts"] = ssh_ready["attempts"]
        timed(
            raw,
            "guest_ready_ms",
            lambda: cvm.execute_command(
                "sudo -n timeout 300 sh -c '"
                "if command -v cloud-init >/dev/null 2>&1; "
                "then cloud-init status --wait; fi' && "
                "sudo -n env DEBIAN_FRONTEND=noninteractive "
                "apt-get -o DPkg::Lock::Timeout=300 check",
                timeout=360,
            ),
        )
        timeline.mark("boot_and_access_ms")

        current_segment = "guest_security_ms"
        setup_script = os.path.join(
            os.path.dirname(__file__), "tdx_cvm_setup.sh"
        )
        if not os.path.isfile(setup_script):
            raise RuntimeError(f"security setup script missing: {setup_script}")
        timed(
            raw,
            "security_script_stage_ms",
            lambda: cvm.copy_file(setup_script, "tdx_cvm_setup.sh"),
        )
        timed(
            raw,
            "security_setup_ms",
            lambda: cvm.execute_command(
                "chmod 0755 /home/{user}/tdx_cvm_setup.sh && "
                "/home/{user}/tdx_cvm_setup.sh".format(user=config["username"]),
                timeout=config["setup_timeout"],
            ),
        )
        timeline.mark("guest_security_ms")

        current_segment = "protocol_dependencies_ms"
        remote_gotpm = commissioner.stage_and_install_dependencies(cvm, raw)
        timeline.mark("protocol_dependencies_ms")

        current_segment = "vtpm_gotpm_ms"
        commissioner.install_and_validate_gotpm(cvm, remote_gotpm, raw)
        timeline.mark("vtpm_gotpm_ms")

        current_segment = "agent_bootstrap_ms"
        ca_cert = commissioner.bootstrap_agent(cvm, raw)
        timeline.mark("agent_bootstrap_ms")

        current_segment = "wen_first_verification_ms"
        verification = timed(
            raw,
            "wen_first_full_verify_ms",
            lambda: commissioner.verify_first_round(cvm, ca_cert, raw),
        )
        timeline.mark("wen_first_verification_ms")

        timing = timeline.result()
        if abs(timing["total_ms"] - timing["phase_sum_ms"]) > 0.01:
            raise RuntimeError(
                "phase accounting invariant failed: "
                f"total={timing['total_ms']}, sum={timing['phase_sum_ms']}"
            )

        runtime_details = verification.runtime_details or {}
        cvm.set_ima_baseline(
            {
                "success": True,
                "entry_count": verification.ima_entry_count,
                "runtime_verdict": verification.runtime_verdict,
                "checkpoint": runtime_details.get("checkpoint", {}),
            }
        )
        result.update(
            {
                "success": True,
                "ready_definition": (
                    "first composed DCAP + binary/ASCII IMA + RTMR3 + "
                    "vTPM verification returned TRUSTED"
                ),
                "state": cvm.get_current_state(),
                "timing": {**timing, "raw": raw},
                "metadata": {
                    "gcp": _public_config(config),
                    "protocol": commissioner.metadata,
                },
            }
        )
        return result, cvm

    except Exception as exc:
        controller._logger.exception(
            "Vordr commissioning failed in %s", current_segment
        )
        if current_segment not in timeline.segments_ns:
            timeline.mark(current_segment)
        result["error"] = str(exc)
        result["failed_segment"] = current_segment
        result["timing"] = {**timeline.result(), "raw": raw}
        if cvm is not None:
            cvm.disconnect(log=False)
        if gcp_client is not None:
            cleanup_started = time.perf_counter_ns()
            try:
                gcp_client.delete_resources()
            except Exception as cleanup_exc:
                result["cleanup_error"] = str(cleanup_exc)
            result["cleanup_ms"] = round(
                (time.perf_counter_ns() - cleanup_started) / 1_000_000, 3
            )
        return result, None
