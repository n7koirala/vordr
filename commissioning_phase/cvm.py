"""
Confidential VM (CVM) model for the commissioning phase.

Represents a launched TDX CVM on GCP. Handles SSH connections via
Paramiko using the ephemeral private key generated inside the SGX
controller enclave. Tracks command execution history with SHA-256
hashes for audit.
"""

import io
import time

from cryptography.hazmat.primitives import hashes

import paramiko


class RemoteCommandError(RuntimeError):
    """Raised when a command executed on the CVM returns non-zero."""

    def __init__(self, command, exit_status, stdout, stderr):
        detail = "".join(stderr).strip() or "".join(stdout).strip()
        if len(detail) > 1000:
            detail = detail[-1000:]
        super().__init__(
            f"remote command exited {exit_status}: {command}"
            + (f"\n{detail}" if detail else "")
        )
        self.command = command
        self.exit_status = exit_status
        self.stdout = stdout
        self.stderr = stderr


class ConfidentialVM:
    """Represents a running TDX Confidential VM."""

    def __init__(self, username, ip_address, serialized_public_key, logger):
        self._logger = logger
        self._username = username
        self._ip_address = ip_address
        self._serialized_public_key = serialized_public_key

        # Derive CVM ID from hash of the SSH public key
        hash_object = hashes.Hash(hashes.SHA256())
        hash_object.update(bytes(self._serialized_public_key, "utf-8"))
        self._cvm_id = hash_object.finalize().hex()
        self._logger.info(f"CVM ID: {self._cvm_id}")

        # Command audit trail
        self._command_outputs = []
        self._command_output_hashes = []

        # GCP config (set after provisioning)
        self._config = None

        # SSH state
        self._ssh_client = None
        self._private_key = None
        self._sftp_client = None

        # Lifecycle mode: "in-update" allows commands, "in-service" blocks them
        self._mode = "in-update"

        # IMA baseline from Phase C' verification
        # Stores: {"ima_log": str, "pcr10": str, "ima_log_hash": str,
        #          "tdx_quote": str, "entry_count": int, ...}
        self._ima_baseline = None

    # ------------------------------------------------------------------
    # Properties / Getters / Setters
    # ------------------------------------------------------------------

    def get_cvm_id(self):
        return self._cvm_id

    def get_cvm_type(self):
        return "tdx"

    def set_config(self, config):
        self._config = config

    def get_config(self):
        return self._config

    def set_cvm_mode(self, mode):
        assert mode in ("in-update", "in-service")
        self._mode = mode

    def get_cvm_mode(self):
        return self._mode

    def set_ima_baseline(self, baseline):
        """Store the IMA commissioning baseline from Phase C'."""
        self._ima_baseline = baseline

    def get_ima_baseline(self):
        """Return the IMA commissioning baseline."""
        return self._ima_baseline

    def get_ip_address(self):
        return self._ip_address

    def get_current_state(self, should_be_long=False):
        """Return the CVM state including command audit trail."""
        state = {
            "cvm_id": self._cvm_id,
            "ip_address": self._ip_address,
            "mode": self._mode,
        }
        if should_be_long:
            state["command_outputs"] = self._command_outputs
        else:
            state["command_output_hashes"] = self._command_output_hashes

        # Include IMA baseline summary (always compact)
        if self._ima_baseline:
            state["ima_verified"] = self._ima_baseline.get("success", False)
            state["ima_entry_count"] = self._ima_baseline.get("entry_count", 0)
            state["ima_pcr10"] = self._ima_baseline.get("pcr10", "")
            state["ima_log_hash"] = self._ima_baseline.get("ima_log_hash", "")
            if should_be_long and "manifest_violations" in self._ima_baseline:
                state["ima_manifest_violations"] = self._ima_baseline["manifest_violations"]

        return state

    # ------------------------------------------------------------------
    # SSH Key Management
    # ------------------------------------------------------------------

    def set_private_key(self, pkey_str):
        """Load the ephemeral private key from a PEM string for SSH."""
        pkeyfile = io.StringIO(pkey_str)
        self._private_key = paramiko.RSAKey.from_private_key(pkeyfile)

    # ------------------------------------------------------------------
    # SSH Connection
    # ------------------------------------------------------------------

    def _get_ssh_client(self):
        if not self._ssh_client:
            self._ssh_client = paramiko.SSHClient()
            self._ssh_client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
        return self._ssh_client

    def connect(self, timeout=10):
        """Establish SSH connection to the CVM."""
        self._ssh_client = self._get_ssh_client()
        self._logger.info(f"Connecting to CVM at {self._ip_address} as {self._username}...")
        try:
            self._ssh_client.connect(
                self._ip_address,
                username=self._username,
                pkey=self._private_key,
                timeout=timeout,
                banner_timeout=timeout,
                auth_timeout=timeout,
                allow_agent=False,
                look_for_keys=False,
            )
        except Exception:
            self.disconnect(log=False)
            raise
        self._logger.info(f"Connected to CVM at {self._ip_address}")

    def wait_for_ssh(self, timeout=240, initial_backoff=0.5, max_backoff=5.0):
        """Wait until the injected key can complete SSH authentication."""
        started = time.monotonic()
        deadline = started + timeout
        backoff = initial_backoff
        attempts = 0
        last_error = None

        while time.monotonic() < deadline:
            attempts += 1
            remaining = max(0.1, deadline - time.monotonic())
            try:
                self.connect(timeout=min(10.0, remaining))
                return {
                    "attempts": attempts,
                    "elapsed_ms": round((time.monotonic() - started) * 1000, 3),
                }
            except Exception as exc:
                last_error = exc
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    break
                time.sleep(min(backoff, remaining))
                backoff = min(max_backoff, backoff * 1.5)

        raise TimeoutError(
            f"SSH authentication did not become ready within {timeout}s "
            f"after {attempts} attempts: {last_error}"
        )

    def disconnect(self, log=True):
        """Close the SSH connection."""
        if self._sftp_client:
            self._sftp_client.close()
            self._sftp_client = None
        if self._ssh_client:
            self._ssh_client.close()
            self._ssh_client = None
        if log:
            self._logger.info(f"Disconnected from CVM at {self._ip_address}")

    # ------------------------------------------------------------------
    # Command Execution
    # ------------------------------------------------------------------

    def execute_command(self, command, timeout=1800, check=True):
        """Execute a command on the CVM via SSH.

        Records stdout, stderr, and exit status in the audit trail. Non-zero
        commands fail closed by default.
        Returns the output lines.
        """
        if not self._ssh_client:
            self.connect()

        self._logger.info(f"Executing on CVM: {command}")
        _stdin, stdout_file, stderr_file = self._ssh_client.exec_command(
            command, get_pty=False, timeout=timeout
        )
        channel = stdout_file.channel
        stdout_data = bytearray()
        stderr_data = bytearray()
        deadline = time.monotonic() + timeout

        while True:
            while channel.recv_ready():
                stdout_data.extend(channel.recv(65536))
            while channel.recv_stderr_ready():
                stderr_data.extend(channel.recv_stderr(65536))
            if channel.exit_status_ready():
                if not channel.recv_ready() and not channel.recv_stderr_ready():
                    break
            if time.monotonic() >= deadline:
                channel.close()
                raise TimeoutError(f"remote command exceeded {timeout}s: {command}")
            time.sleep(0.02)

        exit_status = channel.recv_exit_status()
        output = stdout_data.decode("utf-8", errors="replace").splitlines(keepends=True)
        error_output = stderr_data.decode("utf-8", errors="replace").splitlines(keepends=True)
        for line in output:
            self._logger.info(line.rstrip("\n"))
        for line in error_output:
            self._logger.warning(line.rstrip("\n"))

        # Store full output
        self._command_outputs.append({
            "command": command,
            "output": output,
            "stderr": error_output,
            "exit_status": exit_status,
        })

        # Store output hash for compact audit trail
        hash_object = hashes.Hash(hashes.SHA256())
        hash_object.update(bytes(str(output), "utf-8"))
        output_hash = hash_object.finalize().hex()
        self._command_output_hashes.append({
            "command": command,
            "output_hash": output_hash,
            "exit_status": exit_status,
        })

        if check and exit_status != 0:
            raise RemoteCommandError(command, exit_status, output, error_output)
        return output

    # ------------------------------------------------------------------
    # File Transfer
    # ------------------------------------------------------------------

    def _get_sftp_client(self):
        if not self._sftp_client:
            if not self._ssh_client:
                self.connect()
            self._sftp_client = self._ssh_client.open_sftp()
        return self._sftp_client

    def copy_file(self, local_path, remote_filename):
        """Copy a local file to the CVM's home directory."""
        sftp = self._get_sftp_client()
        remote_path = f"/home/{self._username}/{remote_filename}"
        self._logger.info(f"Copying {local_path} -> {remote_path}")
        sftp.put(local_path, remote_path)
        return remote_path

    def read_file(self, remote_path):
        """Read a UTF-8 file through the authenticated SFTP channel."""
        sftp = self._get_sftp_client()
        with sftp.open(remote_path, "r") as handle:
            data = handle.read()
        return data.decode("utf-8") if isinstance(data, bytes) else data
