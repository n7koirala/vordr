"""Vordr commissioning helpers used by the long-lived SGX WEN."""

from collections import OrderedDict
from datetime import datetime, timedelta, timezone
import hashlib
import ipaddress
import json
import os
from pathlib import Path
import shlex
import sys
import tempfile
import time

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID


REPO_ROOT = Path(__file__).resolve().parents[1]
PROTOCOL_ROOT = REPO_ROOT / "research" / "sgx-tdx-attestation"
VERIFIER_ROOT = PROTOCOL_ROOT / "sgx-verifier"
for import_root in (str(PROTOCOL_ROOT), str(VERIFIER_ROOT)):
    if import_root not in sys.path:
        sys.path.insert(0, import_root)

from sgx_tdx_verifier import SGXTDXVerifier  # noqa: E402


PLOT_SEGMENTS = (
    "cloud_orchestration_ms",
    "boot_and_access_ms",
    "guest_security_ms",
    "protocol_dependencies_ms",
    "vtpm_gotpm_ms",
    "agent_bootstrap_ms",
    "wen_first_verification_ms",
)


def sha256_file(path):
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def timed(raw, name, callback):
    started = time.perf_counter_ns()
    value = callback()
    raw[name] = round((time.perf_counter_ns() - started) / 1_000_000, 3)
    return value


class PhaseTimeline:
    """Contiguous segment timer with no uninstrumented gaps."""

    def __init__(self):
        self.started_ns = time.perf_counter_ns()
        self.boundary_ns = self.started_ns
        self.segments_ns = OrderedDict()

    def mark(self, name):
        now = time.perf_counter_ns()
        self.segments_ns[name] = now - self.boundary_ns
        self.boundary_ns = now

    def result(self):
        segments = {
            name: round(duration / 1_000_000, 3)
            for name, duration in self.segments_ns.items()
        }
        total_ns = sum(self.segments_ns.values())
        return {
            "segments": segments,
            "total_ms": round(total_ns / 1_000_000, 3),
            "phase_sum_ms": round(sum(segments.values()), 3),
            "residual_ms": round(
                total_ns / 1_000_000 - sum(segments.values()), 6
            ),
        }


class ProtocolCommissioner:
    """Stage, start, and verify one Vordr TDX target."""

    def __init__(self, logger, config):
        self.logger = logger
        self.config = config
        self.artifact_dir = Path(config["artifact_dir"]).resolve()
        self.manifest = self._load_manifest()

    def _load_manifest(self):
        manifest_path = self.artifact_dir / "manifest.json"
        if not manifest_path.is_file():
            raise RuntimeError(
                f"commissioning artifact manifest missing: {manifest_path}; "
                "run commissioning_phase/prepare_protocol_artifacts.py first"
            )
        with manifest_path.open(encoding="utf-8") as handle:
            manifest = json.load(handle)
        for section in ("gotpm", "protocol_archive"):
            item = manifest[section]
            path = self.artifact_dir / item["filename"]
            if not path.is_file():
                raise RuntimeError(f"commissioning artifact missing: {path}")
            actual = sha256_file(path)
            if actual != item["sha256"]:
                raise RuntimeError(
                    f"{section} SHA-256 mismatch: expected={item['sha256']}, "
                    f"actual={actual}"
                )
        return manifest

    @property
    def metadata(self):
        return {
            "artifact_manifest": self.manifest,
            "artifact_dir": str(self.artifact_dir),
        }

    def stage_and_install_dependencies(self, cvm, raw):
        archive = self.artifact_dir / self.manifest["protocol_archive"]["filename"]
        gotpm = self.artifact_dir / self.manifest["gotpm"]["filename"]

        def stage():
            remote_archive = cvm.copy_file(str(archive), "vordr-protocol.tar.gz")
            remote_gotpm = cvm.copy_file(str(gotpm), "gotpm")
            cvm.execute_command(
                "sudo -n rm -rf /opt/vordr-protocol && "
                f"sudo -n tar -xzf {shlex.quote(remote_archive)} -C /opt && "
                f"chmod 0755 {shlex.quote(remote_gotpm)} && "
                "sudo -n chown -R root:root /opt/vordr-protocol",
                timeout=300,
            )
            return remote_gotpm

        remote_gotpm = timed(raw, "protocol_stage_ms", stage)
        setup = "sudo -n -E /opt/vordr-protocol/setup_cvm_protocol.sh"
        timed(
            raw,
            "base_dependencies_ms",
            lambda: cvm.execute_command(
                f"{setup} --phase base", timeout=self.config["setup_timeout"]
            ),
        )
        timed(
            raw,
            "dcap_install_ms",
            lambda: cvm.execute_command(
                f"{setup} --phase dcap", timeout=self.config["setup_timeout"]
            ),
        )
        return remote_gotpm

    def install_and_validate_gotpm(self, cvm, remote_gotpm, raw):
        setup = "sudo -n -E /opt/vordr-protocol/setup_cvm_protocol.sh"
        sha256 = self.manifest["gotpm"]["sha256"]
        common = (
            f"--gotpm-binary {shlex.quote(remote_gotpm)} "
            f"--gotpm-sha256 {sha256}"
        )
        timed(
            raw,
            "gotpm_install_ms",
            lambda: cvm.execute_command(
                f"{setup} --phase gotpm {common} --force-gotpm",
                timeout=self.config["setup_timeout"],
            ),
        )
        timed(
            raw,
            "gotpm_validation_ms",
            lambda: cvm.execute_command(
                f"{setup} --phase gotpm-validate --gotpm-sha256 {sha256}",
                timeout=self.config["setup_timeout"],
            ),
        )
        raw["installed_versions"] = timed(
            raw,
            "provenance_capture_ms",
            lambda: cvm.execute_command(
                "dpkg-query -W -f='${Package}=${Version}\\n' "
                "ca-certificates curl gnupg openssl python3 "
                "python3-cryptography tpm2-tools "
                "libtdx-attest && "
                "sha256sum /usr/local/bin/gotpm",
                timeout=120,
            ),
        )

    def _generate_tls(self, cvm_id, ip_address):
        output_dir = Path(tempfile.mkdtemp(prefix=f"vordr-tls-{cvm_id[:12]}-"))
        now = datetime.now(timezone.utc)
        ca_key = rsa.generate_private_key(public_exponent=65537, key_size=3072)
        ca_name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Vordr commissioning CA")])
        ca_cert = (
            x509.CertificateBuilder()
            .subject_name(ca_name)
            .issuer_name(ca_name)
            .public_key(ca_key.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(now - timedelta(minutes=1))
            .not_valid_after(now + timedelta(days=2))
            .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
            .sign(ca_key, hashes.SHA256())
        )

        server_key = rsa.generate_private_key(public_exponent=65537, key_size=3072)
        server_name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, ip_address)])
        server_cert = (
            x509.CertificateBuilder()
            .subject_name(server_name)
            .issuer_name(ca_name)
            .public_key(server_key.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(now - timedelta(minutes=1))
            .not_valid_after(now + timedelta(days=2))
            .add_extension(
                x509.SubjectAlternativeName(
                    [x509.IPAddress(ipaddress.ip_address(ip_address))]
                ),
                critical=False,
            )
            .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
            .sign(ca_key, hashes.SHA256())
        )

        ca_path = output_dir / "ca.crt"
        cert_path = output_dir / "server.crt"
        key_path = output_dir / "server.key"
        ca_path.write_bytes(ca_cert.public_bytes(serialization.Encoding.PEM))
        cert_path.write_bytes(server_cert.public_bytes(serialization.Encoding.PEM))
        key_path.write_bytes(
            server_key.private_bytes(
                serialization.Encoding.PEM,
                serialization.PrivateFormat.PKCS8,
                serialization.NoEncryption(),
            )
        )
        os.chmod(key_path, 0o600)
        return ca_path, cert_path, key_path

    def bootstrap_agent(self, cvm, raw):
        tls_paths = timed(
            raw,
            "tls_generate_ms",
            lambda: self._generate_tls(cvm.get_cvm_id(), cvm.get_ip_address()),
        )
        ca_path, cert_path, key_path = tls_paths

        def provision_tls():
            remote_cert = cvm.copy_file(str(cert_path), "vordr-server.crt")
            remote_key = cvm.copy_file(str(key_path), "vordr-server.key")
            cvm.execute_command(
                "sudo -n mkdir -p /opt/vordr-protocol/certs && "
                f"sudo -n install -m 0644 {shlex.quote(remote_cert)} "
                "/opt/vordr-protocol/certs/server.crt && "
                f"sudo -n install -m 0600 {shlex.quote(remote_key)} "
                "/opt/vordr-protocol/certs/server.key",
                timeout=120,
            )

        timed(raw, "tls_provision_ms", provision_tls)

        ready_file = "/tmp/vordr-agent-ready.json"
        log_file = "/tmp/vordr-agent.log"
        inner = (
            "rm -f /tmp/vordr-agent-ready.json /tmp/vordr-agent.log; "
            "cd /opt/vordr-protocol/tdx-server; "
            "nohup env PYTHONUNBUFFERED=1 VORDR_VTPM_SOURCE=gotpm "
            "python3 -u tdx_attestation_server.py "
            "--port 8443 --method dcap "
            "--cert /opt/vordr-protocol/certs/server.crt "
            "--key /opt/vordr-protocol/certs/server.key "
            "--ready-file /tmp/vordr-agent-ready.json "
            "</dev/null >/tmp/vordr-agent.log 2>&1 &"
        )

        def start_and_wait():
            cvm.execute_command(
                f"sudo -n bash -c {shlex.quote(inner)}", timeout=60
            )
            deadline = time.monotonic() + self.config["agent_ready_timeout"]
            last_error = None
            while time.monotonic() < deadline:
                try:
                    ready = json.loads(cvm.read_file(ready_file))
                    if (
                        ready.get("start_time")
                        and ready.get("ak_source") == "gotpm"
                    ):
                        return ready
                except (FileNotFoundError, OSError, ValueError, json.JSONDecodeError) as exc:
                    last_error = exc
                time.sleep(0.25)
            tail = cvm.execute_command(
                f"sudo -n tail -n 80 {log_file}", timeout=30, check=False
            )
            raise TimeoutError(
                "Vordr agent did not publish ready state within "
                f"{self.config['agent_ready_timeout']}s: {last_error}\n"
                + "".join(tail)
            )

        agent_ready = timed(raw, "agent_ready_ms", start_and_wait)
        raw["agent_internal"] = agent_ready
        raw["tls_server_cert_sha256"] = sha256_file(cert_path)
        return str(ca_path)

    def verify_first_round(self, cvm, ca_cert, raw):
        checkpoint_dir = Path(__file__).resolve().parent / "sealed" / "checkpoints"
        checkpoint_dir.mkdir(parents=True, exist_ok=True)
        checkpoint = checkpoint_dir / f"{cvm.get_cvm_id()}.checkpoint"
        golden_file = self.config.get("golden_file") or None
        verifier = SGXTDXVerifier(
            tdx_host=cvm.get_ip_address(),
            tdx_port=8443,
            ca_cert=ca_cert,
            verify_cert=True,
            method="dcap",
            require_runtime=True,
            expected_rtmr3_base=self.config["expected_rtmr3_base"],
            golden_file=golden_file,
            require_golden=self.config["require_golden"],
            require_ak_cert=self.config["require_ak_cert"],
            checkpoint_file=str(checkpoint),
            checkpoint_namespace=cvm.get_cvm_id(),
            enable_sealed_checkpoint=True,
            reset_checkpoint=True,
        )
        result = verifier.attest_tdx()
        raw["wen_verification"] = result.to_dict()
        required_runtime_checks = (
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
        missing_checks = [
            name for name in required_runtime_checks
            if result.runtime_checks.get(name) is not True
        ]
        if (
            result.verdict != "TRUSTED"
            or result.runtime_verdict != "CLEAN"
            or result.ima_verified is not True
            or missing_checks
        ):
            raise RuntimeError(
                "first composed Vordr verification did not satisfy the "
                "complete readiness gate: "
                f"verdict={result.verdict}, runtime={result.runtime_verdict}, "
                f"missing_checks={missing_checks}, error={result.error}"
            )
        return result
