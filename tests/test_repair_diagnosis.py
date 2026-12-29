import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".github", "scripts"))
from repair_diagnosis import build_repair_diagnosis


class RepairDiagnosisBridgeTests(unittest.TestCase):
    def test_explicit_rate_limit_signature_produces_evidence_backed_medium_diagnosis(self):
        result = build_repair_diagnosis(
            {"kind": "failed_run", "run_id": 77},
            {"name": "FANDOGH SENTINEL X", "id": 77, "conclusion": "failure",
             "html_url": "https://github.com/example/run/77"},
            log_excerpt="GitHub API rate limit exceeded: 429",
        )
        self.assertEqual(result["category"], "rate_limit")
        self.assertEqual(result["confidence"], "medium")
        self.assertTrue(result["diagnostic_signature_matched"])
        self.assertTrue(result["repair_allowed"])
        self.assertIn("77", result["incident_id"])
        self.assertTrue(any("429" in item for item in result["evidence"]))

    def test_unknown_log_never_promotes_confidence_or_allows_repair(self):
        result = build_repair_diagnosis(
            {"kind": "failed_run", "run_id": 78},
            {"name": "FANDOGH ULTIMATE AI", "id": 78, "conclusion": "failure"},
            log_excerpt="Something failed without a diagnostic signature",
        )
        self.assertEqual(result["category"], "unknown")
        self.assertEqual(result["confidence"], "low")
        self.assertFalse(result["repair_allowed"])

    def test_failed_step_name_alone_does_not_prove_root_cause(self):
        result = build_repair_diagnosis(
            {"kind": "failed_run", "run_id": 79},
            {"name": "FANDOGH ULTIMATE AI", "id": 79, "conclusion": "failure"},
            jobs=[{"name": "build", "conclusion": "failure",
                   "steps": [{"name": "Run tests", "conclusion": "failure"}]}],
        )
        self.assertEqual(result["confidence"], "low")
        self.assertFalse(result["repair_allowed"])

    def test_run_identity_and_incident_kind_are_part_of_incident_key(self):
        a = build_repair_diagnosis({"kind": "failed_run"}, {"name": "A", "id": 1, "conclusion": "failure"})
        b = build_repair_diagnosis({"kind": "stale_schedule"}, {"name": "A", "id": 1})
        c = build_repair_diagnosis({"kind": "failed_run"}, {"name": "A", "id": 2, "conclusion": "failure"})
        self.assertNotEqual(a["incident_id"], b["incident_id"])
        self.assertNotEqual(a["incident_id"], c["incident_id"])

    def test_no_run_or_incident_input_fails_closed(self):
        result = build_repair_diagnosis(None, None)
        self.assertEqual(result["confidence"], "low")
        self.assertFalse(result["repair_allowed"])
        self.assertTrue(result["evidence"] == [])

    def test_successful_run_cannot_be_promoted_by_error_like_log_text(self):
        result = build_repair_diagnosis(
            {"kind": "manual_check", "run_id": 80},
            {"name": "FANDOGH ULTIMATE AI", "id": 80, "conclusion": "success"},
            log_excerpt="GitHub API rate limit exceeded: 429",
        )
        self.assertEqual(result["confidence"], "low")
        self.assertFalse(result["repair_allowed"])


if __name__ == "__main__":
    unittest.main()
