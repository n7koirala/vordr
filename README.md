# Vordr artifact

This directory is the standalone code artifact for Vordr. It contains the
current implementation, the pinned vTPM helper and the experiment harnesses.
Recorded measurements and generated figures are excluded. Vordr composes these
checks:

- a nonce-bound Intel TDX DCAP quote
- binary and ASCII IMA stream consistency
- incremental IMA replay into RTMR3
- a nonce-bound vTPM PCR-10 quote
- vTPM attestation-key binding to RTMR3
- checkpoint continuity at the WEN

The packaged experiment path uses local DCAP verification. Compatibility code
that shares the current parser and transport remains in the verifier source so
the artifact matches the evaluated implementation. 

## 1. Artifact map

| Path | Purpose |
| --- | --- |
| `research/sgx-tdx-attestation/` | Vordr CVM agent, SGX WEN, end-user client and shared evidence code |
| `commissioning_phase/` | ASP-authenticated GCP commissioning through the SGX WEN |
| `research/tdx-dcap-attestation/` | Direct TDX DCAP generation and verification used by the scalability baseline |
| `evaluation/commissioning_latency/` | Native, TDX and TDX-Vordr commissioning harness |
| `evaluation/llm_workload/` | Phi-3 and Llama 3.1 workload harness with incremental attestation |
| `evaluation/nginx_workload/` | NGINX workload harness |
| `evaluation/scalability/` | Direct DCAP, delegated WEN and audit-mode scalability harnesses |
| `evaluation/security_events/` | Authorized and unauthorized runtime-event experiment |
| `evaluation/results/` | Analysis and plotting code retained in its original layout |
| `scripts/` | Artifact validation and offline tests |


## 2. Host roles

The complete deployment uses three roles.

1. The WEN host needs Intel SGX, Gramine, AESM and local DCAP quote verification.
2. The CVM needs a GCP Intel TDX machine with vTPM, IMA and `libtdx-attest`.
3. The driver needs Python, GCP credentials and network access to the WEN and CVM.

One machine can act as the WEN and driver. Hardware-backed end-to-end runs need
an SGX host plus a live GCP TDX CVM. 

The evaluated environment used Python 3.12, Gramine 1.9 and an x86-64 Ubuntu
host. Pin an immutable GCE image in the commissioning configuration before a
new campaign. The harness records the selected image in its generated metadata.

## 3. Installation and control dependencies

Run every command in this README from the artifact root unless a command first
changes directory.

```bash
cd artifact_submission
export VORDR_ROOT="$PWD"

python3 -m venv .venv
source .venv/bin/activate
python3 -m pip install --upgrade pip
python3 -m pip install -r requirements.txt
```

The Gramine manifests use the selected `python3` interpreter and its library
tree. Use a system Python environment on the SGX host if local Gramine policy
does not permit the virtual environment path.

Useful Ubuntu packages are:

```bash
sudo apt-get update
sudo apt-get install -y \
  build-essential ca-certificates curl gnupg jq openssl \
  python3 python3-pip python3-venv tpm2-tools
```

Install Gramine and Intel SGX/DCAP packages according to the host platform.
The WEN build requires `gramine-manifest`, `gramine-sgx-sign`, an SGX signing
key and access to `/dev/sgx_enclave`. The CVM setup script installs the exact
base package set and `libtdx-attest`; it does not run a full system upgrade.

## 4. Validate the submitted tree

Start with the fast structural and provenance checks:

```bash
python3 scripts/validate_artifact.py
./scripts/run_offline_tests.sh
```

For a full checksum and retained-archive integrity pass, run:

```bash
python3 scripts/validate_artifact.py --checksums --gzip
```

`SHA256SUMS` records every submitted file except itself. The gzip check reads
the retained Vordr protocol archive.

## 5. Pinned vTPM helper and CVM setup

The production commissioning result installs the supplied prebuilt `gotpm`
binary and verifies its SHA-256 before and after installation.

```bash
sha256sum commissioning_phase/artifacts/gotpm
```

Expected digest:

```text
9839ab7de3addbdaa9e5995202913b7920a46ae08698ce3afeb0ef33f363ad37
```

On a fresh TDX CVM, place the artifact contents at
`~/vordr-artifact`. The workload drivers retain this remote path
from the evaluated setup. A symlink to another location is also sufficient.
Then run:

```bash
cd ~/vordr-artifact
sudo -E research/sgx-tdx-attestation/setup_cvm_protocol.sh \
  --gotpm-binary commissioning_phase/artifacts/gotpm \
  --gotpm-sha256 9839ab7de3addbdaa9e5995202913b7920a46ae08698ce3afeb0ef33f363ad37
```

The runtime experiments use the built-in IMA TCB policy. Configure the guest
kernel command line with `ima=on ima_policy=tcb`, reboot and confirm that these
interfaces exist:

```bash
sudo test -r /sys/kernel/security/ima/binary_runtime_measurements
sudo test -r /sys/kernel/security/ima/ascii_runtime_measurements
sudo test -r /sys/class/misc/tdx_guest/dev/tdx_guest
sudo tpm2_getcap properties-fixed >/dev/null
```

Generate experiment TLS material on a trusted host. The generated private keys
are intentionally absent from this artifact.

```bash
research/sgx-tdx-attestation/certs/generate_certs.sh <TDX_IP_OR_HOSTNAME>
```

Copy `ca.crt`, `server.crt` and `server.key` to the CVM certificate directory.
Keep the CA key on the trusted setup host. Keep `sgx_client.key` on the WEN.

Run the Vordr self-test and start the agent on the CVM:

```bash
cd research/sgx-tdx-attestation/tdx-server
sudo -E python3 tdx_attestation_server.py --test --method dcap
sudo -E python3 tdx_attestation_server.py \
  --port 8443 \
  --method dcap
```

The banner must report wire version `1.2`, runtime evidence
`ima-rtmr3-vtpm-v2` and the persistent IMA reader.

## 6. Build and run the SGX WEN

On the WEN host:

```bash
cd "$VORDR_ROOT/research/sgx-tdx-attestation/sgx-verifier"
make clean
make all
```

For one composed verification:

```bash
make run-sgx \
  METHOD=dcap \
  TDX_HOST=<TDX_IP> \
  TDX_PORT=8443
```

For the long-lived controller:

```bash
make run-controller \
  METHOD=dcap \
  TDX_HOST=<TDX_IP> \
  TDX_PORT=8443 \
  CONTROLLER_PORT=9001 \
  REFRESH_INTERVAL=30
```

Use `end-user/end_user_client.py --help` for the end-user request options.
The controller returns the WEN decision and freshness metadata from its latest
verified CVM evidence.

## 7. Incremental-attestation experiment

This experiment compares three Vordr conditions. The non-optimized
Python control (pull in paper) reopens and reparses the retained IMA prefix. Optimized Python (push in paper) uses persistent IMA descriptors. Optimized SGX or Vordr runs the same incremental
verification inside Gramine and seals its checkpoint.

Reboot the CVM before each condition. Start the agent with benchmark scheduling:

```bash
cd ~/vordr-artifact/research/sgx-tdx-attestation/tdx-server
sudo -E python3 tdx_attestation_server.py \
  --port 8443 \
  --method dcap \
  --request-driven-runtime
```

On the WEN, run one matrix at a time:

```bash
cd "$VORDR_ROOT/research/sgx-tdx-attestation/sgx-verifier"
make bench-matrix-non-optimized TDX_HOST=<TDX_IP> TDX_PORT=8443
make bench-matrix-python        TDX_HOST=<TDX_IP> TDX_PORT=8443
make bench-matrix-sgx           TDX_HOST=<TDX_IP> TDX_PORT=8443
```

Follow the interactive CVM commands printed by the driver. The driver checks
the required artifacts and reports whether each condition satisfies its
acceptance criteria.

## 8. Commissioning experiment

Create local configuration and credentials. These files are excluded from the
artifact because they contain deployment details or private keys.

```bash
cp commissioning_phase/gcp_config.env.template commissioning_phase/gcp_config.env
cp evaluation/commissioning_latency/benchmark.env.template \
   evaluation/commissioning_latency/benchmark.env
python3 -m commissioning_phase.generate_asp_keys
```

Edit both environment files. Use one exact GCE image name for all conditions
and matching zone, machine type, disk size and disk type values. Configure GCP
Application Default Credentials on the WEN. Build and start its commissioning
controller:

```bash
make -C commissioning_phase check-setup
make -C commissioning_phase clean
make -C commissioning_phase all SGX_DEBUG=false
make -C commissioning_phase run-sgx \
  SGX_DEBUG=false \
  CONTROLLER_IP=<WEN_PUBLIC_EGRESS_IP>
```

In another terminal, source the benchmark environment and run the preflight:

```bash
set -a
source evaluation/commissioning_latency/benchmark.env
set +a
python3 evaluation/commissioning_latency/test_harness_v2.py
python3 evaluation/commissioning_latency/run_bench.py --preflight-only
```

Run five successful samples per condition:

```bash
python3 evaluation/commissioning_latency/run_bench.py \
  --root evaluation/results/commissioning/vordr-$(date -u +%Y%m%dT%H%M%SZ)
```

The TDX-Vordr endpoint is the first successful composed DCAP, binary and ASCII
IMA, RTMR3 and vTPM verification. WEN cold boot is recorded separately.

## 9. LLM workload

The current Vordr runner is named `run_vtpm_smoke.sh`. It is also the per-cell driver used by the accepted matrix. Start the
TDX agent and vLLM server on the CVM, then invoke the runner from the WEN:

```bash
evaluation/llm_workload/vllm_server_launch.sh \
  --model-key phi3-mini \
  --port 8000 \
  --via-docker \
  --docker-image vllm-cpu:local \
  --log /tmp/vllm-phi3.log

evaluation/llm_workload/run_vtpm_smoke.sh \
  --mode sgx \
  --tdx-host <TDX_IP> \
  --model-key phi3-mini \
  --rps 0.15 \
  --epoch-sec 30 \
  --duration-sec 600 \
  --campaign-id <CAMPAIGN_ID> \
  --ssh-user <CVM_USER> \
  --ssh-key <SSH_PRIVATE_KEY> \
  --ca-cert <CA_CERT> \
  --client-cert <CLIENT_CERT> \
  --client-key <CLIENT_KEY>
```

Use `run_ablation_matrix.sh`, `run_native_cell.sh` and `run_tdx_only_cell.sh`
for the other conditions. Keep the model revision, offered rate, duration,
attestation period and update schedule fixed across matched conditions.

## 10. NGINX workload

Prepare the server with `setup_image.sh` and the driver with
`provision_driver.sh`. The Vordr matrix uses a persistent agent and WEN:

```bash
evaluation/nginx_workload/run_matrix_tdxvordr_persistent.sh --help
```

The Native and TDX cells use `run_matrix.sh`. `nginx_server_launch.sh` starts
the fixed NGINX configuration and `wrk2_wrapper.sh` records offered throughput,
achieved throughput and tail latency. Keep the image, VM size, payload and run
duration fixed across conditions.

## 11. Scalability and audit modes

Build the enclave-resident WEN server:

```bash
make -C evaluation/scalability clean
make -C evaluation/scalability all
```

Run a delegated closed-loop sweep with Vordr:

```bash
python3 evaluation/scalability/run_vordr_sweep.py \
  --workload-model closed-loop \
  --users 1,2,4,8,16,32,64,128,256 \
  --duration-s 180 \
  --repetitions 5 \
  --server-runtime gramine-sgx \
  --refresh-backend sgx-verifier \
  --tdx-host <TDX_IP> \
  --tdx-port 8443 \
  --response-auth ed25519 \
  --require-signing-key-pin \
  --expected-proof-key-sha256 <WEN_KEY_SHA256> \
  --out-dir <RESULT_DIRECTORY>
```

Use `run_direct_dcap_sweep.py` for the fresh-quote baseline. Use
`--evidence-mode ima-audit` for Mode 2 and `--evidence-mode full-audit` for
Mode 3. Generate the TLS certificates with `setup_tls_certs.sh`, set SANs for
the actual WEN and TDX endpoints and pin the WEN response-signing key before a
run. Use the parameters recorded in the accepted scalability results when
reproducing the submitted measurements.

## 12. Security-event experiment

The event harness creates its own authorization signing key. Generate a new
key outside any published result directory:

```bash
python3 evaluation/security_events/audit_security_events.py generate-keys \
  --private-key <PRIVATE_KEY_PATH> \
  --public-key <PUBLIC_KEY_PATH> \
  --command-log <AUTHORIZATION_LOG_PATH>
```

Run its unit tests before a campaign:

```bash
PYTHONPATH="$VORDR_ROOT/evaluation/scalability:$VORDR_ROOT/evaluation/security_events:$VORDR_ROOT/research/sgx-tdx-attestation" \
python3 evaluation/security_events/test_security_events.py
```

The hardware-backed `campaign` subcommand needs the GCP instance, remote
repository, WEN endpoint, TLS CA, pinned WEN proof key and newly generated
authorization keys. Obtain its complete argument list with:

```bash
python3 evaluation/security_events/audit_security_events.py campaign --help
```

The campaign produces a public authorization key, signed command log and result
summaries. These generated outputs are excluded from this code-only snapshot.
Keep the private authorization key outside the repository.

## 13. Results and analysis

Recorded campaigns, measurement tables, traces and generated figures are not
included. The experiment harnesses create fresh result directories. Analysis
and plotting scripts remain in the tree and can be applied after collecting the
corresponding inputs. The omitted datasets are not required to execute Vordr or
run the offline tests.

## 14. Evaluation policy, secrets and anonymity

The Vordr verifier checks DCAP, IMA consistency, RTMR3 replay, the
nonce-bound vTPM PCR-10 quote and checkpoint continuity. The default checks do not require
the optional Google AK certificate match or a golden MRTD and RTMR0-2 policy.
The current deployment also does not apply an IMA file allowlist. Operators can
enable those policy checks without changing the evidence format.

The research verifier and scalability templates set `sgx.debug=true`, accept
command-line arguments through Gramine's insecure switch and expose designated
runtime paths through `allowed_files`. These choices match the evaluated
testbed. Harden these settings and rebuild the enclave for a production
deployment. The commissioning commands above use `SGX_DEBUG=false`.

The artifact contains no ASP private key, SSH private key, TLS private key, SGX
sealed key, WEN checkpoint or security-event authorization private key. Create
fresh credentials for every deployment.

This snapshot is anonymized. Author usernames, institutional
hostnames, GCP project identifiers, absolute paths, branch names and repository
commits use neutral placeholders. Public experiment addresses use the RFC 5737
documentation range `192.0.2.0/24`. Replace these placeholders with deployment
values before a hardware-backed run. Workload defaults, protocol fields and
third-party dependency pins remain unchanged.

## 15. Reproducibility limits

Cloud timing and workload measurements depend on GCP capacity, network path,
CPU frequency, package mirrors and model availability. Preserve the image name,
machine type, zone, disk configuration, model revision, request rate and sample
count recorded by each campaign. Full hardware execution incurs cloud cost and
requires access to a GCP zone that offers Intel TDX.
