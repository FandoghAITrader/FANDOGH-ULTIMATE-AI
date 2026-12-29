import json
import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".github", "scripts"))
from guardian_hardening import (
    REQUIRED_SAFETY,
    annotate_report,
    build_execution_attestation,
    verify_incident_evidence,
)
from watchdog_intelligence import assess_operational_risk, diagnose_failure
from watchdog_supervisor import remediation_decision
from execution_watchdog import eligible_archive_retry


class GuardianHardeningTests(unittest.TestCase):
    def _write_envelope(self, folder):
        path = Path(folder) / "sentinel-incident.json"
        path.write_text(json.dumps({
            "schema_version": 1,
            "incident": {"kind": "failed_run", "run_id": 501, "conclusion": "failure"},
            "run": {"id": 501, "name": "Synthetic failure", "status": "completed",
                    "conclusion": "failure"},
            "jobs": [{"name": "audit", "steps": [{"name": "Install", "conclusion": "failure"}]}],
            "log_excerpt": "429 rate limit",
        }), encoding="utf-8")
        return path

    def test_required_evidence_cannot_be_missing_or_unvalidated(self):
        with self.assertRaises(ValueError):
            build_execution_attestation("workflow_run", "Sentinel E2E", True, True, None)
        with self.assertRaises(ValueError):
            verify_incident_evidence("missing-sentinel-incident.json")

    def test_evidence_verification_checks_bounded_envelope_identity(self):
        with tempfile.TemporaryDirectory(dir=os.getcwd()) as folder:
            path = self._write_envelope(folder)
            evidence = verify_incident_evidence(str(path))
        self.assertTrue(evidence["valid"])
        self.assertEqual(evidence["run_id"], 501)
        self.assertEqual(evidence["conclusion"], "failure")

    def test_execution_success_is_not_repair_completion(self):
        attestation = build_execution_attestation(
            "workflow_run", "Sentinel E2E", True, True,
            {"valid": True, "run_id": 501},
        )
        self.assertEqual(attestation["execution_status"],
                         "passed_with_verified_incident_evidence")
        self.assertTrue(attestation["repair_lifecycle_is_separate"])

    def test_report_annotation_preserves_safety_and_separates_statuses(self):
        with tempfile.TemporaryDirectory(dir=os.getcwd()) as folder:
            path = self._write_envelope(folder)
            report_path = Path(folder) / "repair-lifecycle-report.json"
            report_path.write_text(json.dumps({
                "lifecycle_status": "gated",
                "safety": REQUIRED_SAFETY,
            }), encoding="utf-8")
            report = annotate_report(
                str(report_path), "workflow_run", "Sentinel E2E", True, True, str(path)
            )
            reread = json.loads(report_path.read_text(encoding="utf-8"))
        self.assertEqual(report["execution"]["execution_status"],
                         "passed_with_verified_incident_evidence")
        self.assertEqual(report["repair_lifecycle_status"], "gated")
        self.assertEqual(reread["repair_lifecycle_status"], "gated")

    def test_report_annotation_rejects_any_weakened_safety_invariant(self):
        with tempfile.TemporaryDirectory(dir=os.getcwd()) as folder:
            report_path = Path(folder) / "report.json"
            unsafe = dict(REQUIRED_SAFETY, exchange_order_access=True)
            report_path.write_text(json.dumps({"lifecycle_status": "gated", "safety": unsafe}),
                                    encoding="utf-8")
            with self.assertRaises(ValueError):
                annotate_report(str(report_path), "workflow_dispatch", "", True, False)

    def test_diagnosis_without_explicit_signature_stays_low_confidence(self):
        result = diagnose_failure({"name": "unknown job", "conclusion": "failure"},
                                  jobs=[{"name": "job", "conclusion": "failure",
                                         "steps": [{"name": "run"}]}], log_excerpt="")
        self.assertEqual(result["confidence"], "low")
        self.assertEqual(result["category"], "unknown")

    def test_diagnosis_signature_is_explicitly_heuristic(self):
        result = diagnose_failure({"name": "archive", "conclusion": "failure"},
                                  log_excerpt="GitHub API rate limit exceeded: 429")
        self.assertEqual(result["category"], "rate_limit")
        self.assertEqual(result["confidence"], "medium")
        self.assertTrue(result["is_heuristic"])

    def test_recovery_policy_never_executes_and_protects_trading_workflow(self):
        archive = remediation_decision(
            "Toobit Perpetual Order Book Archive", "schedule", "main",
            "failure", 1, 120, "retry_failed_jobs",
        )
        trading = remediation_decision(
            "FANDOGH ULTIMATE AI", "schedule", "main",
            "failure", 1, 120, "retry_failed_jobs",
        )
        self.assertEqual(archive["decision"], "eligible_for_bounded_retry")
        self.assertFalse(archive["execute"])
        self.assertEqual(trading["decision"], "diagnose_and_prepare_pr")
        self.assertFalse(trading["execute"])

    def test_repeated_failures_are_visible_as_a_pattern_not_a_probability(self):
        now = datetime(2026, 12, 30, 12, 0, tzinfo=timezone.utc)
        runs = [
            {"name": "Toobit Perpetual Order Book Archive", "status": "completed",
             "conclusion": "failure", "created_at": (now - timedelta(minutes=30)).isoformat()},
            {"name": "Toobit Perpetual Order Book Archive", "status": "completed",
             "conclusion": "failure", "created_at": (now - timedelta(minutes=90)).isoformat()},
            {"name": "FANDOGH Sentinel Failure Handoff E2E", "event": "workflow_dispatch",
             "head_branch": "main", "status": "completed", "conclusion": "failure",
             "created_at": (now - timedelta(minutes=10)).isoformat()},
        ]
        risk = assess_operational_risk(runs, now=now)
        self.assertEqual(risk["repeated_workflows"]["Toobit Perpetual Order Book Archive"], 2)
        self.assertEqual(risk["failed_runs"], 2)
        self.assertFalse(risk["is_prediction"])

    def test_watchdog_retry_is_single_bounded_and_archive_only(self):
        now = datetime(2026, 12, 30, 12, 0, tzinfo=timezone.utc)
        allowed = {
            "id": 123456,
            "name": "Toobit Perpetual Order Book Archive",
            "event": "schedule", "head_branch": "main",
            "status": "completed", "conclusion": "failure", "run_attempt": 1,
            "created_at": (now - timedelta(minutes=2)).isoformat(),
        }
        second_attempt = dict(allowed, run_attempt=2)
        trading_workflow = dict(allowed, name="FANDOGH ULTIMATE AI")
        self.assertTrue(eligible_archive_retry(allowed, now=now))
        self.assertFalse(eligible_archive_retry(second_attempt, now=now))
        self.assertFalse(eligible_archive_retry(trading_workflow, now=now))

    def test_post_repair_monitoring_requires_exact_sha_and_fresh_health(self):
        from repair_lifecycle import build_repair_lifecycle
        now = datetime(2026, 12, 30, 12, 0, tzinfo=timezone.utc)
        diagnosis = {"incident_id": "i", "root_cause": "cause",
                     "evidence": ["log signature"], "confidence": "high"}
        proposal = {"patch_ref": "abc", "changed_files": ["src/read_only.py"],
                    "diff": "+ bounded read-only retry"}
        validation = {"tests": {"focused": True, "regression": True,
                                "full_suite": True, "security": True},
                      "diff_reviewed": True}
        pr = {"url": "https://github.com/o/r/pull/1", "base": "main",
              "merged": True, "merge_sha": "merge-1"}
        post = {"merge_sha": "wrong-sha", "overall": "healthy",
                "observed_at": (now - timedelta(minutes=1)).isoformat()}
        report = build_repair_lifecycle(diagnosis, proposal, validation, pr, post, now)
        self.assertEqual(report["stages"][-1]["status"], "pending")


if __name__ == "__main__":
    unittest.main()
