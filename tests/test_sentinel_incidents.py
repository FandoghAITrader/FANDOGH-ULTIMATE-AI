import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".github", "scripts"))
from sentinel_report import build_checks, build_incidents
from watchdog_supervisor import build_supervisor_report


class SentinelIncidentEvidenceTests(unittest.TestCase):
    def test_completed_failure_becomes_evidence_backed_incident(self):
        checks = [{
            "name": "FANDOGH PAPER Schedule Watchdog",
            "status": "failed",
            "severity": "high",
            "detail": "latest qualifying run event=schedule, conclusion=failure, run_id=91",
            "run_id": 91,
            "evidence_ref": "https://github.com/FandoghAITrader/FANDOGH-ULTIMATE-AI/actions/runs/91",
        }]
        incidents = build_incidents(checks)
        self.assertEqual(len(incidents), 1)
        self.assertEqual(incidents[0]["component"], "FANDOGH PAPER Schedule Watchdog")
        self.assertEqual(incidents[0]["run_id"], 91)
        self.assertEqual(incidents[0]["code"], "workflow_failed")
        self.assertEqual(incidents[0]["evidence_ref"], "https://github.com/FandoghAITrader/FANDOGH-ULTIMATE-AI/actions/runs/91")

    def test_failed_incident_requires_matching_github_run_evidence(self):
        for evidence in (
            "",
            "https://evil.example/FandoghAITrader/FANDOGH-ULTIMATE-AI/actions/runs/91",
            "https://github.com/FandoghAITrader/FANDOGH-ULTIMATE-AI/actions/runs/92",
        ):
            self.assertEqual(build_incidents([{
                "name": "bad evidence", "status": "failed", "run_id": 91,
                "evidence_ref": evidence,
            }]), [])

    def test_cancelled_workflow_is_not_classified_as_failure_incident(self):
        from datetime import datetime
        checks = build_checks([{
            "name": "FANDOGH PAPER Schedule Watchdog",
            "head_branch": "main",
            "event": "schedule",
            "status": "completed",
            "conclusion": "cancelled",
            "created_at": "2026-12-30T20:00:00Z",
            "id": 91,
            "html_url": "https://github.com/FandoghAITrader/FANDOGH-ULTIMATE-AI/actions/runs/91",
        }], now=datetime.fromisoformat("2026-12-30T20:01:00+00:00"))
        watchdog = next(c for c in checks if c["name"] == "FANDOGH PAPER Schedule Watchdog")
        self.assertEqual(watchdog["status"], "degraded")
        self.assertEqual(build_incidents([watchdog]), [])

    def test_unknown_and_transient_states_do_not_create_failure_incidents(self):
        checks = [
            {"name": "missing", "status": "unknown", "run_id": 1},
            {"name": "queued", "status": "degraded", "run_id": 2},
            {"name": "healthy", "status": "healthy", "run_id": 3},
        ]
        self.assertEqual(build_incidents(checks), [])

    def test_failed_check_without_valid_run_id_is_not_promoted_to_incident(self):
        self.assertEqual(build_incidents([
            {"name": "malformed", "status": "failed", "run_id": "not-an-id"}
        ]), [])
        self.assertEqual(build_incidents([
            {"name": "malformed", "status": "failed", "run_id": True}
        ]), [])

    def test_report_deduplicates_same_component_and_run_incident(self):
        incident = {
            "component": "archive",
            "severity": "high",
            "code": "workflow_failed",
            "detail": "failure",
            "run_id": 77,
            "evidence_ref": "https://github.com/FandoghAITrader/FANDOGH-ULTIMATE-AI/actions/runs/77",
        }
        report = build_supervisor_report([], [incident, dict(incident)])
        self.assertEqual(report["incident_count"], 1)
        self.assertEqual(report["incidents"][0]["run_id"], 77)
        self.assertFalse(report["autonomous_execution"])
        self.assertFalse(report["paper_state_mutation"])
        self.assertFalse(report["exchange_order_access"])


if __name__ == "__main__":
    unittest.main()
