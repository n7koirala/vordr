# Vordr artifact

This directory is the standalone code artifact for Vordr. It contains the
current implementation, the pinned vTPM helper and the experiment harnesses.
Recorded measurements and generated figures are excluded. Vordr composes these
checks:

- a nonce-bound Intel TDX DCAP quote
- binary and ASCII IMA stream consistency
- incremental IMA replay into RTMR3
- a nonce-bound vTPM PCR 10 quote
- vTPM attestation-key binding to RTMR3
- checkpoint continuity at the WEN

Pinned MRTD and RTMR[0-2] values and the Google AK-certificate match are
optional policy checks (Section 16).

The packaged experiment path uses local DCAP verification. Pass
`--method dcap` explicitly, because the agent's default is `ita` (Intel Trust
Authority). The `ita` path remains in the source as compatibility code that
shares the current parser and transport; the paper's experiments use only
`dcap`.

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
| `evaluation/security_events/` | Authorized and unauthorized runtime-event experiment, including generation of the inert canary binaries, libraries, packages and test kernel module (`cvm_security_events.py`) |
| `co-location-tests/` | Sequential GCP quote-collection scripts and raw quotes for the co-location analysis |
| `evaluation/results/` | Analysis and plotting code retained in its original layout |
| `scripts/` | Artifact validation and offline tests |

## 2. Paper results map

| Paper result | Appendix | Section here |
| --- | --- | --- |
| Figures 3, 4 and 5 (incremental attestation) | | 8 |
| Figure 11 (commissioning latency) | D | 9 |
| Figures 6, 7, 12, 13, 14 and 15, Table 4 (LLM serving) | E | 10 |
| Figures 8 and 16, Table 5 (NGINX) | F | 11 |
| Figure 9, Table 6 (scalability and RA modes) | G | 12 |
| Figure 17, Table 7 (security events and evidence mutations) | H | 13 |
| Figure 18 and the host-reuse counts (co-location) | I | 14 |

## 3. Host roles

The complete deployment uses three roles.

1. The WEN host needs Intel SGX, Gramine, AESM and local DCAP quote verification.
2. The CVM needs a GCP Intel TDX machine with vTPM, IMA and `libtdx-attest`.
3. The driver needs Python, GCP credentials and network access to the WEN and CVM.

One machine can act as the WEN and driver. Hardware-backed end-to-end runs need
an SGX host plus a live GCP TDX CVM.

The evaluated environment used Python 3.12 and Gramine 1.9. The WEN host was an
SGXv2 Intel Xeon Gold 5412U running Linux 6.8.0-124-generic. The CVMs ran in GCP
`us-central1-a` on Ubuntu 24.04 LTS with the stock Linux 6.17.0-1021-gcp
kernel: c3-standard-4 with a 50 GB SSD persistent boot disk for the
commissioning and attestation benchmarks, and c3-standard-8 with a 200 GB boot
disk for the workload benchmarks and security events. Pin an immutable GCE image in the
commissioning configuration before a new campaign. The harness records the
selected image in its generated metadata.

## 4. Installation and control dependencies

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

## 5. Validate the submitted tree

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

## 6. Pinned vTPM helper and standalone CVM setup

The commissioning workflow installs the supplied prebuilt `gotpm` binary and
verifies its SHA-256 before and after installation.

```bash
sha256sum commissioning_phase/artifacts/gotpm
```

Expected digest:

```text
9839ab7de3addbdaa9e5995202913b7920a46ae08698ce3afeb0ef33f363ad37
```

This section sets up a CVM by hand for the standalone experiments. In the
commissioning workflow (Section 9), the WEN instead activates the IMA policy
and provisions the agent, `gotpm` and per-CVM TLS credentials over its
exclusive SSH channel, as described in the paper.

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

The runtime experiments use the built-in IMA TCB policy. Add `ima_policy=tcb`
to the guest kernel command line, reboot and confirm that these interfaces
exist. Commissioning (Section 9) instead loads the equivalent rule set through
`/sys/kernel/security/ima/policy` without a reboot.

```bash
sudo test -r /sys/kernel/security/ima/binary_runtime_measurements
sudo test -r /sys/kernel/security/ima/ascii_runtime_measurements
sudo test -r /sys/class/misc/tdx_guest/dev/tdx_guest
sudo tpm2_getcap properties-fixed >/dev/null
```

For standalone runs, generate experiment TLS material on a trusted host. This
is a testbed shortcut for runs outside the commissioning workflow. The
generated private keys are intentionally absent from this artifact.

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

## 7. Build and run the SGX WEN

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

## 8. Incremental-attestation experiment

This experiment compares the three conditions in Figures 3 to 5:

| Make target | Paper name | Behaviour |
| --- | --- | --- |
| `bench-matrix-non-optimized` | Pull | Python verifier; the agent reopens the IMA pseudo-files each round and reads forward to the stored offset |
| `bench-matrix-python` | Push | Python verifier; the agent keeps positioned IMA descriptors open |
| `bench-matrix-sgx` | Vordr | Push extraction with verification inside Gramine SGX and a sealed checkpoint |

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

## 9. Commissioning experiment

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

## 10. LLM workload

Build the CPU-only vLLM image once, from the vLLM commit used in the paper,
and share it across both models and all conditions:

```bash
git clone https://github.com/vllm-project/vllm.git
cd vllm
git checkout d622e27d2
docker build -f docker/Dockerfile.cpu --target vllm-openai --tag vllm-cpu:local .
```

`run_vtpm_smoke.sh` is the per-cell Vordr driver used for the paper's matrix;
the name is historical. Start the TDX agent and vLLM server on the CVM, then
invoke the runner from the WEN:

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
  --ca-cert <CA_CERT>
```

For Llama 3.1 8B AWQ, use its model key with `--rps 0.03 --duration-sec 900`.
Use `run_ablation_matrix.sh`, `run_native_cell.sh` and `run_tdx_only_cell.sh`
for the other conditions. Keep the model revision, offered rate, duration,
attestation period and update schedule fixed across matched conditions.

## 11. NGINX workload

Prepare the server with `setup_image.sh` and the driver with
`provision_driver.sh`. The TDX-Vordr matrix uses a persistent agent on the CVM
and runs the verifier as a Python process on the driver VM, not inside Gramine
SGX, as described in Appendix F:

```bash
evaluation/nginx_workload/run_matrix_tdxvordr_persistent.sh --help
```

The Native and TDX cells use `run_matrix.sh`. `nginx_server_launch.sh` starts
the fixed NGINX configuration and `wrk2_wrapper.sh` records offered throughput,
achieved throughput and tail latency. The paper's cells used a native
c3-standard-8 driver in the same zone, four `wrk2` threads, 200 connections, a
discarded 30-s warm-up, a 300-s recorded run, and offered rates of 80,000 req/s
(1 KB) and 20,000 req/s (100 KB). Keep the image, VM size, payload and run
duration fixed across conditions.

## 12. Scalability and audit modes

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
  --expected-signing-key-sha256 <WEN_KEY_SHA256> \
  --out-dir <RESULT_DIRECTORY>
```

Use `run_direct_dcap_sweep.py` for the fresh-quote baseline. Use
`--evidence-mode ima-audit` for Mode 2 and `--evidence-mode full-audit` for
Mode 3. Figure 9 sweeps direct DCAP, Mode 1 and Mode 2 only, because Mode 3
adds a fixed-size quote to Mode 2. `summarize_audit_modes.py` produces the
Mode 2 and Mode 3 response sizes in Table 6. Generate the TLS certificates with
`setup_tls_certs.sh`, set SANs for the actual WEN and TDX endpoints and pin the
WEN response-signing key before a run.

## 13. Security-event experiment

The event harness creates its own authorization signing key. Generate a new
key outside any published result directory:

```bash
python3 evaluation/security_events/audit_security_events.py init-auth \
  --private-key <PRIVATE_KEY_PATH> \
  --public-key <PUBLIC_KEY_PATH> \
  --command-log <AUTHORIZATION_LOG_PATH>
```

Run its unit tests before a campaign:

```bash
PYTHONPATH="$VORDR_ROOT/evaluation/scalability:$VORDR_ROOT/evaluation/security_events:$VORDR_ROOT/research/sgx-tdx-attestation" \
python3 evaluation/security_events/test_security_events.py
```

The hardware-backed `run-campaign` subcommand needs the GCP instance, remote
repository, WEN endpoint, TLS CA, pinned WEN proof key and newly generated
authorization keys. Obtain its complete argument list with:

```bash
python3 evaluation/security_events/audit_security_events.py run-campaign --help
```

The campaign runs Mode 2. The auditor relies on the WEN's authenticated
verdict for the TDX quote and RTMR3 replay, and applies the campaign's
reference digests and signed path-and-digest authorization records to produce
compliant or violation verdicts (Appendix H). The test CVM ran with
module-signature enforcement and kernel lockdown disabled so that the unsigned
canary module could load.

The three Table 7 evidence mutations (old response under a fresh nonce,
rewritten nonce and deletion of one entry from both IMA logs) are applied to a
previously accepted response:

```bash
python3 evaluation/security_events/audit_security_events.py fault-test \
  --response <ACCEPTED_RESPONSE_JSON> \
  --out <RESULT_PATH>
```

The campaign produces a public authorization key, signed command log and result
summaries. These generated outputs are excluded from this code-only snapshot.
Keep the private authorization key outside the repository.

## 14. Co-location quote collection

`co-location-tests/dm-colocation/colocation/scripts/tdx_cycle.sh` runs one
create, quote and delete cycle of an on-demand c3-standard-4 TDX CVM. The
paper's study ran it 23 times, one CVM at a time, in `us-central1-a`:

```bash
cd co-location-tests/dm-colocation/colocation/scripts
PROJECT=<GCP_PROJECT> ZONE=us-central1-a MTYPE=c3-standard-4 ./tdx_cycle.sh
python3 ppid_map.py runs ../data/tdx_cycles_10_28_raw.csv > ../data/ppid_map.csv
```

`ppid_map.py` reads the PPID and platform instance ID from the PCK leaf
certificate in each quote; it does not verify quote signatures. The quotes
from the second project, used for Figure 18 and the cross-project overlap, were
collected with `co-location-tests/TEE_Colocation_Test/` (`create.sh`,
`batch.sh` for all zones in `zones.txt`, and `setup.sh` with `reciever.py`
to receive each quote and delete its CVM). Because each CVM is deleted before
the next launch, the data shows host reuse across time and projects, not
simultaneous co-residence.

## 15. Results and analysis

Recorded campaigns, measurement tables, traces and generated figures are not
included, except the raw quotes and cycle logs of the co-location study
(Section 14). The experiment harnesses create fresh result directories. Analysis
and plotting scripts remain in the tree and can be applied after collecting the
corresponding inputs. The omitted datasets are not required to execute Vordr or
run the offline tests.

## 16. Evaluation policy

The Vordr verifier checks DCAP, IMA consistency, RTMR3 replay, the nonce-bound
vTPM PCR 10 quote and checkpoint continuity. Two further policy checks are
optional and off by default:

- Golden MRTD and RTMR[0-2] values: `--golden-file <FILE> --require-golden`
  on the verifier, controller and LLM drivers, or `VORDR_GOLDEN_FILE` and
  `VORDR_REQUIRE_GOLDEN=1` for commissioning.
- Google AK certificate: `--require-ak-cert`, or `VORDR_REQUIRE_AK_CERT=1` for
  commissioning. The check confirms that the certificate's public key matches
  the presented AK.

The runtime WEN does not apply an IMA file allowlist. In the security-event
experiment, the auditor applies the authorization policy (Section 13).
`commissioning_phase/ima_verifier.py` and `reference_manifest.json` hold an
earlier launch-time allowlist check that the current commissioning path does
not call.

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

## 17. Reproducibility limits

Cloud timing and workload measurements depend on GCP capacity, network path,
CPU frequency, package mirrors and model availability. Preserve the image name,
machine type, zone, disk configuration, model revision, request rate and sample
count recorded by each campaign. Full hardware execution incurs cloud cost and
requires access to a GCP zone that offers Intel TDX.
