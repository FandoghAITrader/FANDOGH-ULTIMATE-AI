"""Synthetic end-to-end proof of Sentinel evidence handoff into guarded repair gates."""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(
    0, os.path.join(os.path.dirname(__file__), "..", ".github", "scripts")
)

from execution_watchdog import write_repair_evidence_envelope
from repair_diagnosis import build_repair_diagnosis
from repair_lifecycle import build_repair_lifecycle, load_sentinel_incident


class SentinelFailureHandoffE2ETests(unittest.TestCase):
    def test_synthetic_failed_run_flows_through_bounded_evidence_and_human_gate(self):
        run = {
            "id": 987654,
            "name": "Synthetic controlled failure",
            "status": "completed",
            "conclusion": "failure",
            "created_at": "2026-12-29T08:00:00Z",
            "html_url": "https://github.com/example/repo/actions/runs/987654",
        }
        jobs = [{
            "id": 123,
            "name": "dependency-audit",
            "status": "completed",
            "conclusion": "failure",
            "steps": [{
                "name": "Install dependencies",
                "status": "completed",
                "conclusion": "failure",
            }],
        }]
        log_excerpt = (
            "GitHub API rate limit exceeded: 429; "
            "token=synthetic-secret-value"
        )
        incident = {
            "kind": "failed_run",
            "run_id": run["id"],
            "conclusion": "failure",
            "detail": "Controlled fixture only",
            "_evidence_jobs": jobs,
            "_evidence_log_excerpt": log_excerpt,
        }

        with tempfile.TemporaryDirectory(dir=os.getcwd()) as folder:
            evidence_path = Path(folder) / "sentinel-incident.json"
            relative_path = str(evidence_path.relative_to(Path.cwd()))

            self.assertTrue(write_repair_evidence_envelope(
                [incident], [run], str(evidence_path)
            ))
            payload = load_sentinel_incident(relative_path)

            self.assertEqual(payload["schema_version"], 1)
            self.assertEqual(payload["run"]["id"], run["id"])
            self.assertEqual(payload["jobs"][0]["steps"][0]["conclusion"], "failure")
            self.assertIn("[REDACTED]", payload["log_excerpt"])
            self.assertNotIn("synthetic-secret-value", payload["log_excerpt"])

            diagnosis = build_repair_diagnosis(
                payload["incident"],
                payload["run"],
                jobs=payload["jobs"],
                log_excerpt=payload["log_excerpt"],
            )
            self.assertEqual(diagnosis["category"], "rate_limit")
            self.assertEqual(diagnosis["confidence"], "medium")
            self.assertTrue(diagnosis["repair_allowed"])

            proposal = {
                "patch_ref": "synthetic-candidate-diff",
                "changed_files": ["scripts/read_only_retry.py", "tests/test_read_only_retry.py"],
                "diff": "+ bounded retry for an idempotent read-only request\n",
            }
            validation = {
                "tests": {
                    "focused": True,
                    "regression": True,
                    "full_suite": True,
                    "security": True,
                },
                "diff_reviewed": False,
            }
            report = build_repair_lifecycle(
                diagnosis=diagnosis,
                proposal=proposal,
                validation=validation,
            )

        self.assertEqual(report["stages"][0]["status"], "passed")
        self.assertEqual(report["stages"][1]["status"], "passed")
        self.assertEqual(report["stages"][2]["status"], "blocked")
        self.assertIn("diff_review", report["stages"][2]["missing_or_failed_gates"])
        self.assertEqual(report["stages"][3]["status"], "blocked")
        self.assertEqual(report["lifecycle_status"], "gated")
        self.assertFalse(report["safety"]["exchange_order_access"])
        self.assertFalse(report["safety"]["source_patch_auto_applied"])
        self.assertFalse(report["safety"]["automatic_pr_merge"])

    def test_successful_run_cannot_create_a_failure_artifact(self):
        run = {
            "id": 987655,
            "name": "Synthetic successful run",
            "status": "completed",
            "conclusion": "success",
        }
        incident = {
            "kind": "failed_run",
            "run_id": run["id"],
            "conclusion": "failure",
            "_evidence_jobs": [],
            "_evidence_log_excerpt": "429 rate limit",
        }
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "sentinel-incident.json"
            self.assertFalse(write_repair_evidence_envelope([incident], [run], str(path)))
            self.assertFalse(path.exists())


if __name__ == "__main__":
    unittest.main()
