#!/usr/bin/env python3
"""
Update injector for the LLM-workload evaluation.

Fires package-install events during the measurement window to produce
IMA-log growth bursts under the `with-updates` interleaving condition.

Two scheduling modes:

  Fractional (recommended for PETS 2027, see END_TO_END_RUNBOOK §13.4):
    Events fire at fixed fractions of the measurement window
    (defaults 20/50/80 %), so cell durations scale linearly and
    coverage of the window is symmetric.

      python3 update_injector.py \\
          --start-at-epoch 1714000000 \\
          --duration-sec 600 \\
          --offset-fractions 0.2,0.5,0.8 \\
          --events apt,pip,apt \\
          --via-ssh --ssh-host 10.0.0.5 --ssh-key-file id_rsa \\
          --out updates.csv

  Legacy fixed offsets (April 2026 behaviour — retained for backward
  compatibility):

      python3 update_injector.py \\
          --start-at-epoch 1714000000 \\
          --t-apt-sec 120 --t-pip-sec 300 \\
          --via-ssh --ssh-host 10.0.0.5 --ssh-key-file id_rsa \\
          --out updates.csv

The two modes are mutually exclusive on the CLI; pass either
--offset-fractions (+ --duration-sec) OR the legacy --t-apt-sec /
--t-pip-sec pair.

Two transport modes (unchanged):

  --via-asp : commissioning_phase/asp_client run-commands
              (signed/audited path; needs SGX controller up)
  --via-ssh : direct ssh (needs --ssh-host + --ssh-key-file)

The default event set is `apt,pip,apt` — two apt bursts sandwiching one
pip burst. Rationale: apt install produces ~50-150 IMA entries via
dpkg + elf loads; pip install --no-deps produces ~30-80 entries via
tarball unpack + Python bytecode. The 2:1 mix reflects the empirical
dominance of apt-driven measurements in production Linux systems.

Sources for the methodology:
  - Realistic Request Arrival Generation (Krevat et al., ResearchGate 2015)
  - NVIDIA AIPerf arrival-pattern documentation
  - END_TO_END_RUNBOOK.md §13.4 (this repo)
"""

import argparse
import csv
import os
import subprocess
import sys
import time

DEFAULT_APT_PKG = "sl"            # ~200 KB, a handful of elf loads
DEFAULT_PIP_PKG = "wheel"         # pure-python, trivial network cost
DEFAULT_APT_PKG_2 = "cowsay"      # ~200 KB, distinct from --apt-pkg so dpkg reinstall does actual work
DEFAULT_T_APT = 120.0
DEFAULT_T_PIP = 300.0
DEFAULT_OFFSET_FRACTIONS = "0.2,0.5,0.8"
DEFAULT_EVENTS = "apt,pip,apt"


def run_ssh(ssh_host, ssh_key, ssh_user, command, timeout=120):
    cmd = [
        "ssh", "-o", "StrictHostKeyChecking=no",
        "-o", "UserKnownHostsFile=/dev/null",
        "-o", "BatchMode=yes",
        "-i", ssh_key,
        f"{ssh_user}@{ssh_host}",
        command,
    ]
    t0 = time.time()
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        ok = r.returncode == 0
        return ok, round((time.time() - t0) * 1000, 1), r.stdout[-2000:], r.stderr[-2000:]
    except subprocess.TimeoutExpired:
        return False, round((time.time() - t0) * 1000, 1), "", "TIMEOUT"


def run_asp(cvm_id, command, timeout=180):
    # Uses commissioning_phase.asp_client as a module so it picks up the
    # repo-local ASP private key + controller config.
    cmd = [
        "python3", "-m", "commissioning_phase.asp_client",
        "--action", "run-commands",
        "--cvm-id", cvm_id,
        "--command", command,
    ]
    t0 = time.time()
    try:
        r = subprocess.run(cmd, capture_output=True, text=True,
                           timeout=timeout,
                           cwd=os.path.abspath(os.path.join(
                               os.path.dirname(__file__), "..", "..")))
        ok = r.returncode == 0
        return ok, round((time.time() - t0) * 1000, 1), r.stdout[-2000:], r.stderr[-2000:]
    except subprocess.TimeoutExpired:
        return False, round((time.time() - t0) * 1000, 1), "", "TIMEOUT"


def build_schedule(args):
    """Return a list of (event_name, offset_sec, shell_command) tuples.

    Selects between the fractional scheduler (recommended, uses
    --offset-fractions × --duration-sec) and the legacy fixed-offset
    scheduler (--t-apt-sec + --t-pip-sec). Fractional wins if
    --duration-sec is set.
    """
    apt_cmd = (
        f"sudo DEBIAN_FRONTEND=noninteractive apt-get install --reinstall -y {args.apt_pkg}"
    )
    apt2_cmd = (
        f"sudo DEBIAN_FRONTEND=noninteractive apt-get install --reinstall -y {args.apt_pkg_2}"
    )
    pip_cmd = (
        f"pip3 install --no-deps --target /tmp/pipcache {args.pip_pkg}"
    )
    cmd_by_event = {"apt": apt_cmd, "apt2": apt2_cmd, "pip": pip_cmd}
    label_by_event = {"apt": "apt_install", "apt2": "apt_install_2", "pip": "pip_install"}

    if args.duration_sec is not None:
        fractions = [float(x) for x in args.offset_fractions.split(",")]
        events = args.events.split(",")
        if len(fractions) != len(events):
            raise SystemExit(
                f"--offset-fractions has {len(fractions)} entries but "
                f"--events has {len(events)}; they must match"
            )
        # 'apt,pip,apt' becomes apt,pip,apt2 so the second apt reinstalls a different package
        rewritten = []
        apt_seen = 0
        for e in events:
            if e == "apt":
                apt_seen += 1
                rewritten.append("apt" if apt_seen == 1 else "apt2")
            elif e == "pip":
                rewritten.append("pip")
            else:
                raise SystemExit(f"--events unrecognised token: {e!r} (use apt or pip)")
        return [
            (label_by_event[re], frac * args.duration_sec, cmd_by_event[re])
            for frac, re in zip(fractions, rewritten)
        ]

    # Legacy fixed-offset schedule
    return [
        ("apt_install", args.t_apt_sec, apt_cmd),
        ("pip_install", args.t_pip_sec, pip_cmd),
    ]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--start-at-epoch", type=float, required=True,
                    help="Reference t0 (epoch) for scheduling offsets")

    # New fractional scheduler
    ap.add_argument("--duration-sec", type=float, default=None,
                    help="Measurement window length; enables fractional scheduling")
    ap.add_argument("--offset-fractions", default=DEFAULT_OFFSET_FRACTIONS,
                    help="Comma-separated fractions of --duration-sec (default: %(default)s)")
    ap.add_argument("--events", default=DEFAULT_EVENTS,
                    help="Comma-separated event types matching --offset-fractions (apt|pip; default: %(default)s)")

    # Legacy fixed-offset scheduler
    ap.add_argument("--t-apt-sec", type=float, default=DEFAULT_T_APT)
    ap.add_argument("--t-pip-sec", type=float, default=DEFAULT_T_PIP)

    # Package selection
    ap.add_argument("--apt-pkg", default=DEFAULT_APT_PKG)
    ap.add_argument("--apt-pkg-2", default=DEFAULT_APT_PKG_2,
                    help="Second apt package (used when --events includes a second 'apt' slot)")
    ap.add_argument("--pip-pkg", default=DEFAULT_PIP_PKG)

    ap.add_argument("--out", required=True)

    src = ap.add_mutually_exclusive_group(required=True)
    src.add_argument("--via-ssh", action="store_true")
    src.add_argument("--via-asp", action="store_true")

    ap.add_argument("--ssh-host")
    ap.add_argument("--ssh-user", default="artifact-user")
    ap.add_argument("--ssh-key-file")
    ap.add_argument("--cvm-id")

    args = ap.parse_args()

    if args.via_ssh and not (args.ssh_host and args.ssh_key_file):
        print("--via-ssh needs --ssh-host and --ssh-key-file", file=sys.stderr)
        sys.exit(2)
    if args.via_asp and not args.cvm_id:
        print("--via-asp needs --cvm-id", file=sys.stderr)
        sys.exit(2)

    schedule = build_schedule(args)
    if args.duration_sec is not None:
        print(f"[update] fractional schedule ({args.offset_fractions}) × duration={args.duration_sec}s "
              f"→ offsets = {[round(o, 1) for _, o, _ in schedule]}",
              flush=True)
    else:
        print(f"[update] legacy fixed schedule: apt@{args.t_apt_sec}s pip@{args.t_pip_sec}s",
              flush=True)

    os.makedirs(os.path.dirname(os.path.abspath(args.out)) or ".", exist_ok=True)
    with open(args.out, "w", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["event", "scheduled_offset_sec", "ts_epoch",
                    "elapsed_ms", "ok", "stderr_tail"])

        for name, offset, cmd in schedule:
            fire_at = args.start_at_epoch + offset
            delay = fire_at - time.time()
            if delay > 0:
                time.sleep(delay)
            ts = time.time()

            if args.via_ssh:
                ok, ms, _, err = run_ssh(
                    args.ssh_host, args.ssh_key_file,
                    args.ssh_user, cmd)
            else:
                ok, ms, _, err = run_asp(args.cvm_id, cmd)

            w.writerow([name, offset, round(ts, 6), ms, ok, err.strip()[:500]])
            fh.flush()
            print(f"[update] {name} t={offset:.0f}s ok={ok} elapsed={ms:.0f}ms",
                  flush=True)

    print(f"[update] done → {args.out}")


if __name__ == "__main__":
    main()
