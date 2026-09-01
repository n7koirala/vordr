#!/usr/bin/env python3
"""Local tests for the Vordr commissioning result pipeline."""

import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import parse_results_v2 as parser


PRIMARY = ("native", "tdx-only", "tdx-vordr")
PLATFORM = {
    "project": "paper-project",
    "zone": "us-central1-a",
    "machine_type": "c3-standard-4",
    "image_project": "paper-images",
    "image": "vordr-commissioning-base-20260822",
    "boot_disk_size_gb": 50,
    "boot_disk_type": "pd-ssd",
    "vtpm_enabled": True,
}


def write_json(path, document):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(document, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )


def success_document(condition, sample_idx):
    phases = {
        name: float((offset + 1) * 1000 + sample_idx)
        for offset, name in enumerate(parser.REQUIRED[condition])
    }
    metadata = dict(PLATFORM)
    if condition == "tdx-vordr":
        metadata = {"gcp": {"project_id": metadata.pop("project"), **metadata}}
    document = {
        "schema_version": 2,
        "condition": condition,
        "sample_idx": sample_idx,
        "success": True,
        "total_ms": round(sum(phases.values()), 3),
        "phase_sum_ms": round(sum(phases.values()), 3),
        "residual_ms": 0.0,
        "phases": phases,
        "ready_definition": (
            "first composed DCAP + binary/ASCII IMA + RTMR3 + vTPM "
            "verification returned TRUSTED"
            if condition == "tdx-vordr"
            else "first authenticated administrative SSH access"
        ),
        "metadata": metadata,
    }
    if condition == "tdx-vordr":
        gotpm_sha = "a" * 64
        checks = {
            name: True for name in parser.REQUIRED_RUNTIME_CHECKS
        }
        document["metadata"]["protocol"] = {
            "artifact_manifest": {"gotpm": {"sha256": gotpm_sha}}
        }
        document["raw"] = {
            "gotpm_install_ms": 1.0,
            "gotpm_validation_ms": 1.0,
            "provenance_capture_ms": 1.0,
            "agent_ready_ms": 1.0,
            "wen_first_full_verify_ms": 1.0,
            "installed_versions": [
                f"{gotpm_sha}  /usr/local/bin/gotpm\n"
            ],
            "agent_internal": {"ak_source": "gotpm"},
            "wen_verification": {
                "verdict": "TRUSTED",
                "runtime": {
                    "verdict": "CLEAN",
                    "ima_verified": True,
                    "checks": checks,
                },
            },
        }
    return document


class HarnessV2Tests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        for condition in PRIMARY:
            for sample_idx in range(5):
                write_json(
                    self.root
                    / condition
                    / f"attempt-{sample_idx:03d}-sample-{sample_idx:02d}.json",
                    success_document(condition, sample_idx),
                )
        for sample_idx in range(5):
            document = success_document("wen-boot", sample_idx)
            write_json(
                self.root
                / "wen-boot"
                / f"attempt-{sample_idx:03d}-sample-{sample_idx:02d}.json",
                document,
            )
        write_json(
            self.root / "native" / "attempt-005-sample-05.json",
            {
                "condition": "native",
                "sample_idx": 5,
                "success": False,
                "total_ms": 123.0,
                "phases": {},
                "error": "synthetic retained failure",
            },
        )
        write_json(
            self.root / "run_metadata.json",
            {
                "successful_samples_required": 5,
                "successes": {condition: 5 for condition in PRIMARY},
                "wen_boot": [5, 5],
            },
        )

    def tearDown(self):
        self.temporary.cleanup()

    def test_parse_plot_and_reparse(self):
        subprocess.run(
            [sys.executable, HERE / "parse_results_v2.py", "--root", self.root],
            check=True,
        )
        subprocess.run(
            [
                sys.executable,
                HERE / "plot_commissioning_v2.py",
                "--root",
                self.root,
            ],
            check=True,
        )
        subprocess.run(
            [sys.executable, HERE / "parse_results_v2.py", "--root", self.root],
            check=True,
        )
        summary = json.loads(
            (self.root / "summary.json").read_text(encoding="utf-8")
        )
        self.assertEqual(summary["tdx-vordr"]["n"], 5)
        self.assertTrue(
            (self.root / "figures" / "fig_phase_bars.pdf").is_file()
        )
        rows = (self.root / "all_samples.csv").read_text(encoding="utf-8")
        self.assertIn("synthetic retained failure", rows)

    def test_missing_phase_is_rejected(self):
        path = self.root / "tdx-vordr" / "attempt-000-sample-00.json"
        document = json.loads(path.read_text(encoding="utf-8"))
        document["phases"].pop("vtpm_gotpm_ms")
        write_json(path, document)
        with self.assertRaisesRegex(ValueError, "lacks phases"):
            parser.read_documents(self.root)

    def test_platform_mismatch_is_rejected(self):
        path = self.root / "tdx-only" / "attempt-000-sample-00.json"
        document = json.loads(path.read_text(encoding="utf-8"))
        document["metadata"]["image"] = "wrong-image"
        write_json(path, document)
        with self.assertRaisesRegex(
            ValueError, "multiple platforms|platform mismatch"
        ):
            parser.assert_matched_platform(parser.read_documents(self.root))


if __name__ == "__main__":
    unittest.main()
