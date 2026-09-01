#!/usr/bin/env bash
# Set up and validate a fresh GCP Intel TDX CVM for Vordr.
#
# This script intentionally never writes to RTMR[3]. The first RTMR[3] write
# must be the attestation server's AK-binding event on a clean CVM boot.

set -Eeuo pipefail
umask 022

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
SERVER_DIR="$SCRIPT_DIR/tdx-server"
CERT_DIR="$SCRIPT_DIR/certs"

INTEL_REPO_URL="https://download.01.org/intel-sgx/sgx_repo/ubuntu"
GOTPM_REPO_URL="https://github.com/google/go-tpm-tools.git"
# Known Vordr-compatible source revision. Override with --gotpm-ref.
GOTPM_REF="${GOTPM_REF:-d2c7f54fb052762bf9509e6a4e6f5a2216bdef94}"
# The pinned source revision declares this toolchain. It is downloaded only
# for the build when the host Go compiler is older.
GO_BUILD_VERSION="${GO_BUILD_VERSION:-1.24.13}"
AK_NAME="${GCP_AK_NAME:-AK}"

CHECK_ONLY=0
FORCE_GOTPM=0
RUN_PROTOCOL_SELF_TEST=1
GOTPM_BINARY=""
GOTPM_SHA256=""
TLS_HOST=""
SETUP_PHASE="all"
TMP_DIR=""
FAILURES=0
WARNINGS=0

usage() {
    cat <<'EOF'
Usage:
  sudo -E ./setup_cvm_protocol.sh [options]
  sudo -E ./setup_cvm_protocol.sh --check

Install options:
  --gotpm-binary PATH  Install a known-good gotpm binary instead of building it.
  --gotpm-sha256 HEX   Required SHA-256 for a supplied prebuilt gotpm binary.
  --gotpm-ref REF      Build this go-tpm-tools commit or tag.
  --phase NAME         Run one phase: base, dcap, gotpm, gotpm-validate, validate, or all.
  --force-gotpm        Reinstall gotpm even if one is already present.
  --generate-tls HOST  Regenerate the repository TLS/mTLS certificates for HOST.
  --no-self-test       Skip tdx_attestation_server.py --test after basic checks.

Validation-only option:
  --check              Make no package, certificate, or RTMR changes. TPM quote
                       generation and the protocol self-test still add normal
                       IMA measurements because binaries are executed.

Environment overrides used by the protocol are preserved by sudo -E, including
GCP_AK_NAME, GCP_AK_HANDLE, GCP_AK_CERT_NV, TPM2TOOLS_TCTI, and
GOTPM_ATTEST_ATTEMPTS.

This script does not create GCP firewall rules and does not start the server.
EOF
}

die() {
    printf 'ERROR: %s\n' "$*" >&2
    exit 1
}

info() {
    printf '[setup] %s\n' "$*"
}

pass() {
    printf '  OK   %s\n' "$*"
}

fail() {
    printf '  FAIL %s\n' "$*" >&2
    FAILURES=$((FAILURES + 1))
}

warn() {
    printf '  WARN %s\n' "$*" >&2
    WARNINGS=$((WARNINGS + 1))
}

need_value() {
    [[ $# -ge 2 && -n "$2" ]] || die "$1 requires a value"
}

while [[ $# -gt 0 ]]; do
    case "$1" in
        --check)
            CHECK_ONLY=1
            shift
            ;;
        --gotpm-binary)
            need_value "$1" "${2:-}"
            GOTPM_BINARY="$2"
            shift 2
            ;;
        --gotpm-sha256)
            need_value "$1" "${2:-}"
            GOTPM_SHA256="${2,,}"
            shift 2
            ;;
        --phase)
            need_value "$1" "${2:-}"
            SETUP_PHASE="$2"
            shift 2
            ;;
        --gotpm-ref)
            need_value "$1" "${2:-}"
            GOTPM_REF="$2"
            shift 2
            ;;
        --force-gotpm)
            FORCE_GOTPM=1
            shift
            ;;
        --generate-tls)
            need_value "$1" "${2:-}"
            TLS_HOST="$2"
            shift 2
            ;;
        --no-self-test)
            RUN_PROTOCOL_SELF_TEST=0
            shift
            ;;
        -h|--help)
            usage
            exit 0
            ;;
        *)
            usage >&2
            die "unknown argument: $1"
            ;;
    esac
done
case "$SETUP_PHASE" in
    all|base|dcap|gotpm|gotpm-validate|validate) ;;
    *) die "invalid --phase '$SETUP_PHASE'; expected base, dcap, gotpm, gotpm-validate, validate, or all" ;;
esac
[[ "$GOTPM_SHA256" =~ ^[0-9a-f]{64}$ || -z "$GOTPM_SHA256" ]] \
    || die "--gotpm-sha256 must be exactly 64 hexadecimal characters"
[[ -z "$GOTPM_BINARY" || -n "$GOTPM_SHA256" ]] || die "--gotpm-sha256 is required with --gotpm-binary"


[[ $EUID -eq 0 ]] || die "run this script with sudo -E"
[[ -r /etc/os-release ]] || die "cannot read /etc/os-release"

# shellcheck disable=SC1091
. /etc/os-release
CODENAME="${VERSION_CODENAME:-}"
ARCH="$(dpkg --print-architecture 2>/dev/null || true)"

[[ "$ARCH" == "amd64" ]] || die "Intel TDX setup requires amd64; found ${ARCH:-unknown}"
case "$CODENAME" in
    jammy|noble|resolute) ;;
    *)
        die "unsupported Ubuntu codename '${CODENAME:-unknown}'; expected jammy, noble, or resolute"
        ;;
esac

if [[ $CHECK_ONLY -eq 1 ]]; then
    [[ -z "$GOTPM_BINARY" ]] || die "--gotpm-binary cannot be used with --check"

    [[ $FORCE_GOTPM -eq 0 ]] || die "--force-gotpm cannot be used with --check"
    [[ -z "$TLS_HOST" ]] || die "--generate-tls cannot be used with --check"
fi

TMP_DIR="$(mktemp -d /tmp/vordr-cvm-setup.XXXXXX)"
cleanup() {
    [[ -n "$TMP_DIR" && -d "$TMP_DIR" ]] && rm -rf -- "$TMP_DIR"
}
trap cleanup EXIT

version_at_least() {
    python3 - "$1" "$2" <<'PY'
import re
import sys

def parts(value):
    match = re.search(r"(\d+)\.(\d+)(?:\.(\d+))?", value)
    if not match:
        return (0, 0, 0)
    return tuple(int(item or 0) for item in match.groups())

raise SystemExit(0 if parts(sys.argv[1]) >= parts(sys.argv[2]) else 1)
PY
}

configure_intel_repo() {
    local key_tmp="$TMP_DIR/intel-sgx-key.gpg"
    local keyring="/usr/share/keyrings/intel-sgx-keyring.gpg"
    local repo_file="/etc/apt/sources.list.d/intel-sgx.list"

    info "configuring Intel SGX/DCAP APT repository for $CODENAME"
    curl -fsSL "$INTEL_REPO_URL/intel-sgx-deb.key" \
        | gpg --dearmor --yes --output "$key_tmp"
    install -m 0644 "$key_tmp" "$keyring"
    printf 'deb [arch=amd64 signed-by=%s] %s %s main\n' \
        "$keyring" "$INTEL_REPO_URL" "$CODENAME" >"$repo_file"
    apt-get update
}

install_base_packages() {
    export DEBIAN_FRONTEND=noninteractive

    info "installing base packages"
    apt-get update
    apt-get install -y --no-install-recommends \
        ca-certificates \
        curl \
        gnupg \
        openssl \
        python3 \
        python3-cryptography \
        tpm2-tools

}

install_dcap_packages() {
    export DEBIAN_FRONTEND=noninteractive
    configure_intel_repo
    info "installing the TDX DCAP quote-generation library"
    apt-get install -y --no-install-recommends libtdx-attest
    ldconfig
}

select_go_compiler() {
    local installed_version=""
    local archive="go${GO_BUILD_VERSION}.linux-amd64.tar.gz"
    local metadata="$TMP_DIR/go-downloads.json"
    local expected_sha=""
    local toolchain_dir="$TMP_DIR/go-toolchain"

    if command -v go >/dev/null 2>&1; then
        installed_version="$(go env GOVERSION 2>/dev/null || true)"
        if version_at_least "$installed_version" "$GO_BUILD_VERSION"; then
            command -v go
            return 0
        fi
        info "host $installed_version is older than go$GO_BUILD_VERSION; using a temporary build toolchain"
    else
        info "Go is not installed; using a temporary go$GO_BUILD_VERSION build toolchain"
    fi

    curl -fsSL 'https://go.dev/dl/?mode=json&include=all' -o "$metadata"
    expected_sha="$(python3 - "$metadata" "$archive" <<'PY'
import json
import sys

with open(sys.argv[1], encoding="utf-8") as handle:
    releases = json.load(handle)
for release in releases:
    for item in release.get("files", []):
        if item.get("filename") == sys.argv[2]:
            print(item["sha256"])
            raise SystemExit(0)
raise SystemExit(1)
PY
)" || die "go.dev metadata does not contain $archive"

    curl -fsSL "https://go.dev/dl/$archive" -o "$TMP_DIR/$archive"
    printf '%s  %s\n' "$expected_sha" "$TMP_DIR/$archive" | sha256sum --check --status \
        || die "SHA-256 verification failed for $archive"
    mkdir -p "$toolchain_dir"
    tar -C "$toolchain_dir" -xzf "$TMP_DIR/$archive"
    printf '%s\n' "$toolchain_dir/go/bin/go"
}

install_gotpm() {
    local go_bin=""
    local source_dir="$TMP_DIR/go-tpm-tools"
    local actual_ref=""
    local build_output="$TMP_DIR/gotpm"
    local provenance_dir="/usr/local/share/vordr"

    if [[ -n "$GOTPM_BINARY" ]]; then
        [[ -f "$GOTPM_BINARY" && -x "$GOTPM_BINARY" ]] \
            || die "--gotpm-binary must name an executable file: $GOTPM_BINARY"
        printf '%s  %s\n' "$GOTPM_SHA256" "$GOTPM_BINARY" \
            | sha256sum --check --status \
            || die "SHA-256 verification failed for prebuilt gotpm"
        info "installing the supplied gotpm binary"
        install -m 0755 "$GOTPM_BINARY" /usr/local/bin/gotpm
        mkdir -p "$provenance_dir"
        printf 'source=prebuilt\ninput=%s\nsha256=%s\ninstalled_utc=%s\n' \
            "$GOTPM_BINARY" "$GOTPM_SHA256" "$(date -u +%Y-%m-%dT%H:%M:%SZ)" \
            >"$provenance_dir/gotpm-build.txt"
        return
    fi

    if [[ $FORCE_GOTPM -eq 0 ]] \
        && command -v gotpm >/dev/null 2>&1 \
        && gotpm --help 2>&1 | grep -q 'attest'; then
        info "keeping existing gotpm at $(command -v gotpm); use --force-gotpm to rebuild"
        return
    fi

    apt-get install -y --no-install-recommends git
    go_bin="$(select_go_compiler)"
    info "building gotpm from go-tpm-tools ref $GOTPM_REF"
    git init -q "$source_dir"
    git -C "$source_dir" remote add origin "$GOTPM_REPO_URL"
    git -C "$source_dir" fetch -q --depth 1 origin "$GOTPM_REF"
    git -C "$source_dir" checkout -q --detach FETCH_HEAD
    actual_ref="$(git -C "$source_dir" rev-parse HEAD)"

    if [[ "$GOTPM_REF" =~ ^[0-9a-fA-F]{40}$ ]] \
        && [[ "${actual_ref,,}" != "${GOTPM_REF,,}" ]]; then
        die "fetched gotpm commit $actual_ref, expected $GOTPM_REF"
    fi

    (
        cd "$source_dir"
        GOTOOLCHAIN=local "$go_bin" build -trimpath -o "$build_output" ./cmd/gotpm
    )
    install -m 0755 "$build_output" /usr/local/bin/gotpm
    mkdir -p "$provenance_dir"
    printf 'source=%s\ncommit=%s\ngo=%s\ninstalled_utc=%s\n' \
        "$GOTPM_REPO_URL" \
        "$actual_ref" \
        "$("$go_bin" version)" \
        "$(date -u +%Y-%m-%dT%H:%M:%SZ)" \
        >"$provenance_dir/gotpm-build.txt"
}

mount_securityfs_if_needed() {
    if mountpoint -q /sys/kernel/security; then
        return
    fi
    info "mounting securityfs at /sys/kernel/security for this boot"
    mkdir -p /sys/kernel/security
    mount -t securityfs securityfs /sys/kernel/security
}

generate_tls_material() {
    [[ -x "$CERT_DIR/generate_certs.sh" || -f "$CERT_DIR/generate_certs.sh" ]] \
        || die "certificate helper not found: $CERT_DIR/generate_certs.sh"
    info "regenerating TLS/mTLS certificates for $TLS_HOST"
    bash "$CERT_DIR/generate_certs.sh" "$TLS_HOST"
    warn "copy the new ca.crt and SGX client material to the WEN before enabling TLS verification or mTLS"
}

first_readable_file() {
    local candidate
    for candidate in "$@"; do
        if [[ -r "$candidate" ]]; then
            printf '%s\n' "$candidate"
            return 0
        fi
    done
    return 1
}

find_rtmr3() {
    local directory
    for directory in \
        /sys/devices/virtual/misc/tdx_guest/measurements \
        /sys/class/misc/tdx_guest/measurements \
        /sys/devices/virtual/misc/tdx_guest/mr \
        /sys/class/misc/tdx_guest/mr; do
        if [[ -e "$directory/rtmr3:sha384" ]]; then
            printf '%s\n' "$directory/rtmr3:sha384"
            return 0
        fi
    done
    return 1
}

check_tdx_device() {
    if [[ -c /dev/tdx_guest ]]; then
        pass "/dev/tdx_guest is present"
    else
        fail "/dev/tdx_guest is missing; this is not a usable Intel TDX CVM"
    fi
}

check_tpm_device() {
    if [[ -c /dev/tpmrm0 || -c /dev/tpm0 ]]; then
        pass "vTPM device is present"
    else
        fail "neither /dev/tpmrm0 nor /dev/tpm0 is present"
    fi
}

check_dcap_library() {
    if python3 - <<'PY'
import ctypes
import ctypes.util
import sys

for name in ("libtdx_attest.so", "libtdx_attest.so.1", ctypes.util.find_library("tdx_attest")):
    if not name:
        continue
    try:
        ctypes.CDLL(name)
        raise SystemExit(0)
    except OSError:
        pass
raise SystemExit(1)
PY
    then
        pass "libtdx_attest is loadable"
    else
        fail "libtdx_attest is not loadable"
    fi
}

check_python() {
    if python3 -c 'import cryptography; print(cryptography.__version__)' \
        >"$TMP_DIR/cryptography-version" 2>/dev/null; then
        pass "Python cryptography $(<"$TMP_DIR/cryptography-version")"
    else
        fail "Python cannot import cryptography"
    fi
}

check_ima() {
    local binary=""
    local ascii=""
    local count_path=""
    local count=""

    binary="$(first_readable_file \
        /sys/kernel/security/integrity/ima/binary_runtime_measurements \
        /sys/kernel/security/ima/binary_runtime_measurements || true)"
    ascii="$(first_readable_file \
        /sys/kernel/security/integrity/ima/ascii_runtime_measurements \
        /sys/kernel/security/ima/ascii_runtime_measurements || true)"
    count_path="$(first_readable_file \
        /sys/kernel/security/integrity/ima/runtime_measurements_count \
        /sys/kernel/security/ima/runtime_measurements_count || true)"

    if [[ -n "$binary" ]]; then
        pass "IMA binary stream: $binary"
    else
        fail "IMA binary runtime measurements are unavailable"
    fi
    if [[ -n "$ascii" ]]; then
        pass "IMA ASCII stream: $ascii"
    else
        fail "IMA ASCII runtime measurements are unavailable"
    fi
    if [[ -n "$count_path" ]]; then
        count="$(tr -d '[:space:]' <"$count_path")"
        if [[ "$count" =~ ^[0-9]+$ ]]; then
            pass "IMA runtime count: $count"
        else
            fail "IMA runtime count is not an integer: $count_path"
        fi
    else
        fail "IMA runtime measurement count is unavailable"
    fi
}

check_rtmr3() {
    local path=""
    local value=""
    path="$(find_rtmr3 || true)"
    if [[ -z "$path" ]]; then
        fail "RTMR[3] SHA-384 sysfs attribute is unavailable"
        return
    fi
    if [[ ! -r "$path" ]]; then
        fail "RTMR[3] is not readable: $path"
        return
    fi
    if [[ ! -w "$path" ]]; then
        fail "RTMR[3] is not writable by root: $path"
        return
    fi
    value="$(tr -d '[:space:]' <"$path")"
    if [[ "$value" =~ ^[0-9a-fA-F]{96}$ ]]; then
        pass "RTMR[3] is readable and writable: $path"
        printf '       current=%s\n' "$value"
        printf '       validation did not extend RTMR[3]\n'
    else
        fail "RTMR[3] did not return a 48-byte SHA-384 value: $path"
    fi
}

check_pcr10_sysfs() {
    local path="/sys/class/tpm/tpm0/pcr-sha256/10"
    local value=""
    if [[ ! -r "$path" ]]; then
        warn "$path is unavailable; the signed gotpm PCR-10 quote remains authoritative"
        return
    fi
    value="$(tr -d '[:space:]' <"$path")"
    if [[ "$value" =~ ^[0-9a-fA-F]{64}$ ]]; then
        pass "SHA-256 PCR-10 sysfs value is readable"
    else
        warn "unexpected SHA-256 PCR-10 sysfs format at $path"
    fi
}

check_tls() {
    local cert="$CERT_DIR/server.crt"
    local key="$CERT_DIR/server.key"
    local cert_pub=""
    local key_pub=""

    if [[ ! -r "$cert" || ! -r "$key" ]]; then
        fail "TLS server certificate/key missing; run again with --generate-tls <CVM_IP_OR_HOST>"
        return
    fi
    if ! openssl x509 -in "$cert" -noout -checkend 0 >/dev/null 2>&1; then
        fail "TLS server certificate is invalid or expired: $cert"
        return
    fi
    if ! openssl pkey -in "$key" -noout -check >/dev/null 2>&1; then
        fail "TLS server private key is invalid: $key"
        return
    fi
    cert_pub="$(openssl x509 -in "$cert" -pubkey -noout \
        | openssl pkey -pubin -outform DER 2>/dev/null \
        | sha256sum | awk '{print $1}')"
    key_pub="$(openssl pkey -in "$key" -pubout -outform DER 2>/dev/null \
        | sha256sum | awk '{print $1}')"
    if [[ -n "$cert_pub" && "$cert_pub" == "$key_pub" ]]; then
        pass "TLS server certificate is valid and matches server.key"
    else
        fail "TLS server certificate and private key do not match"
    fi
}

check_gotpm_ak() {
    local output="$TMP_DIR/gotpm-attest.txt"
    local error_output="$TMP_DIR/gotpm-attest.err"
    local nonce=""
    local attempts="${GOTPM_ATTEST_ATTEMPTS:-5}"
    local attempt=1

    if ! command -v gotpm >/dev/null 2>&1; then
        fail "gotpm is not installed"
        return
    fi
    if ! [[ "$attempts" =~ ^[1-9][0-9]*$ ]]; then
        attempts=5
    fi

    while (( attempt <= attempts )); do
        nonce="$(openssl rand -hex 32)"
        if gotpm attest --key "$AK_NAME" --nonce "$nonce" --format textproto \
            >"$output" 2>"$error_output"; then
            if grep -q 'ak_pub:' "$output" && grep -q 'quotes:' "$output"; then
                pass "gotpm produced a nonce-bound quote with GCP AK '$AK_NAME'"
                return
            fi
        fi
        sleep "$attempt"
        attempt=$((attempt + 1))
    done

    fail "gotpm could not quote with GCP AK '$AK_NAME' after $attempts attempts"
    if [[ -s "$error_output" ]]; then
        sed -n '1,12p' "$error_output" >&2
    fi
}
check_installed_gotpm_hash() {
    local installed="/usr/local/bin/gotpm"
    if [[ -z "$GOTPM_SHA256" ]]; then
        fail "expected gotpm SHA-256 was not supplied for validation"
        return
    fi
    if [[ ! -x "$installed" ]]; then
        fail "installed gotpm is missing or not executable: $installed"
        return
    fi
    if printf '%s  %s\n' "$GOTPM_SHA256" "$installed" \
        | sha256sum --check --status; then
        pass "installed gotpm matches pinned SHA-256 $GOTPM_SHA256"
    else
        fail "installed gotpm does not match pinned SHA-256 $GOTPM_SHA256"
    fi
}


run_protocol_self_test() {
    local output="$TMP_DIR/protocol-self-test.txt"
    if [[ ! -f "$SERVER_DIR/tdx_attestation_server.py" ]]; then
        fail "protocol server not found: $SERVER_DIR/tdx_attestation_server.py"
        return
    fi
    if (
        cd "$SERVER_DIR"
        VORDR_VTPM_SOURCE=gotpm \
            python3 tdx_attestation_server.py --test --method dcap
    ) >"$output" 2>&1; then
        pass "Vordr DCAP + IMA/RTMR3/vTPM self-test passed"
    else
        fail "Vordr self-test failed; output follows"
        tail -n 80 "$output" >&2
    fi
}

validate_setup() {
    printf '\n========================================================================\n'
    printf 'Vordr CVM validation\n'
    printf 'OS: %s\n' "${PRETTY_NAME:-unknown}"
    printf 'Kernel: %s\n' "$(uname -r)"
    printf '========================================================================\n'

    check_tdx_device
    check_tpm_device
    check_dcap_library
    check_python
    check_ima
    check_rtmr3
    check_pcr10_sysfs
    check_tls
    check_installed_gotpm_hash
    check_gotpm_ak

    if [[ $RUN_PROTOCOL_SELF_TEST -eq 1 ]]; then
        run_protocol_self_test
    else
        warn "protocol self-test was skipped"
    fi

    printf '========================================================================\n'
    if [[ $FAILURES -eq 0 ]]; then
        printf 'READY: all required CVM checks passed (%d warning(s)).\n' "$WARNINGS"
        printf 'RTMR[3] was not extended by this setup/validation script.\n'
        printf 'Start the attestation server once on a clean boot with:\n'
        printf '  cd %s\n' "$SERVER_DIR"
        printf '  sudo -E python3 tdx_attestation_server.py --port 8443 --method dcap\n'
        printf '========================================================================\n'
        return 0
    fi

    printf 'NOT READY: %d required check(s) failed (%d warning(s)).\n' \
        "$FAILURES" "$WARNINGS" >&2
    printf '========================================================================\n' >&2
    return 1
}

if [[ $CHECK_ONLY -eq 1 ]]; then
    info "check-only mode: no packages, certificates, or RTMR values will be changed"
    validate_setup
    exit
fi

case "$SETUP_PHASE" in
    base)
        install_base_packages
        mount_securityfs_if_needed
        ;;
    dcap)
        install_dcap_packages
        ;;
    gotpm)
        mount_securityfs_if_needed
        install_gotpm
        ;;
    gotpm-validate)
        mount_securityfs_if_needed
        check_installed_gotpm_hash
        check_gotpm_ak
        [[ $FAILURES -eq 0 ]]
        ;;
    validate)
        mount_securityfs_if_needed
        validate_setup
        ;;
    all)
        install_base_packages
        install_dcap_packages
        mount_securityfs_if_needed
        install_gotpm
        if [[ -n "$TLS_HOST" ]]; then
            generate_tls_material
        fi
        validate_setup
        ;;
esac
