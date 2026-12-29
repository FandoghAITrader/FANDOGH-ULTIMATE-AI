import os
import sys
import unittest
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".github", "scripts"))
from repair_lifecycle import build_repair_lifecycle


class RepairLifecycleTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 12, 29, 12, 0, tzinfo=timezone.utc)
        self.diagnosis = {
            "incident_id": "incident-1",
            "root_cause": "stale feed caused the scheduled archive gate to fail",
            "evidence": ["archive report shows stale BTC 5m feed"],
            "confidence": "high",
        }
        self.proposal = {
            "patch_ref": "abc123",
            "changed_files": ["scripts/archive.py", "tests/test_archive.py"],
            "diff": "+ retry bounded read-only fetch\n",
        }
        self.validation = {
            "tests": {"focused": True, "regression": True, "full_suite": True, "security": True},
            "diff_reviewed": True,
        }
        self.pr = {"url": "https://github.com/example/repo/pull/1", "base": "main",
                   "merged": False}

    def test_all_five_stages_are_ordered_and_review_gated(self):
        report = build_repair_lifecycle(self.diagnosis, self.proposal, self.validation,
                                        self.pr, now=self.now)
        self.assertEqual([x["stage"] for x in report["stages"]],
                         ["diagnosis", "repair_proposal", "validation",
                          "review_and_merge", "post_repair_monitoring"])
        self.assertEqual(report["stages"][2]["status"], "passed")
        self.assertEqual(report["stages"][3]["status"], "ready_for_human_review")
        self.assertFalse(report["stages"][3]["automatic_merge"])
        self.assertEqual(report["lifecycle_status"], "gated")

    def test_unknown_or_low_confidence_diagnosis_blocks_every_downstream_gate(self):
        diagnosis = dict(self.diagnosis, confidence="low")
        report = build_repair_lifecycle(diagnosis, self.proposal, self.validation, self.pr, now=self.now)
        self.assertEqual(report["stages"][0]["status"], "blocked")
        self.assertEqual(report["stages"][1]["status"], "blocked")
        self.assertEqual(report["stages"][2]["status"], "blocked")

    def test_missing_any_required_test_blocks_validation(self):
        for name in ("focused", "regression", "full_suite", "security"):
            with self.subTest(name=name):
                validation = dict(self.validation)
                validation["tests"] = dict(self.validation["tests"], **{name: False})
                report = build_repair_lifecycle(self.diagnosis, self.proposal, validation, self.pr, now=self.now)
                self.assertEqual(report["stages"][2]["status"], "blocked")

    def test_spot_live_order_and_secret_changes_are_rejected(self):
        for path, diff in [
            ("src/spot_" + "data.py", "+ safe"),
            ("secrets/token.txt", "+ safe"),
            ("src/engine.py", "+ place_" + "order("),
            ("certs/key.pem", "+ safe"),
            (".env.local", "+ API_KEY=not-a-real-secret"),
            ("config/.env.production", "+ safe"),
        ]:
            with self.subTest(path=path, diff=diff):
                proposal = dict(self.proposal, changed_files=[path], diff=diff)
                report = build_repair_lifecycle(self.diagnosis, proposal, self.validation, self.pr, now=self.now)
                self.assertEqual(report["stages"][1]["status"], "blocked")

    def test_no_post_merge_success_without_exact_commit_and_fresh_health(self):
        pr = dict(self.pr, merged=True, merge_sha="merge123")
        for post in [
            {"merge_sha": "other", "overall": "healthy", "observed_at": self.now.isoformat()},
            {"merge_sha": "merge123", "overall": "degraded", "observed_at": self.now.isoformat()},
            {"merge_sha": "merge123", "overall": "healthy",
             "observed_at": (self.now - timedelta(minutes=25)).isoformat()},
        ]:
            report = build_repair_lifecycle(self.diagnosis, self.proposal, self.validation,
                                            pr, post, now=self.now)
            self.assertEqual(report["stages"][4]["status"], "pending")

    def test_exact_merged_commit_and_fresh_healthy_telemetry_completes_cycle(self):
        pr = dict(self.pr, merged=True, merge_sha="merge123")
        post = {"merge_sha": "merge123", "overall": "healthy",
                "observed_at": (self.now - timedelta(minutes=2)).isoformat()}
        report = build_repair_lifecycle(self.diagnosis, self.proposal, self.validation,
                                        pr, post, now=self.now)
        self.assertEqual(report["stages"][3]["status"], "merged")
        self.assertEqual(report["stages"][4]["status"], "passed")
        self.assertEqual(report["lifecycle_status"], "complete")

    def test_policy_source_does_not_trigger_its_own_spot_data_marker(self):
        from pathlib import Path
        policy_source = (Path(__file__).parent.parent / ".github" / "scripts" /
                         "repair_lifecycle.py").read_text(encoding="utf-8")
        proposal = dict(self.proposal, changed_files=[".github/scripts/repair_lifecycle.py"],
                        diff=policy_source)
        report = build_repair_lifecycle(self.diagnosis, proposal, self.validation,
                                        self.pr, now=self.now)
        self.assertNotIn("unsafe_execution_marker:spot_" + "data",
                         report["stages"][1]["reasons"])

    def test_paper_and_perpetual_safety_invariants_are_always_explicit(self):
        report = build_repair_lifecycle(now=self.now)
        self.assertTrue(report["safety"]["paper_only"])
        self.assertTrue(report["safety"]["toobit_usdt_perpetual_only"])
        self.assertFalse(report["safety"]["spot_" + "data_allowed"])
        self.assertFalse(report["safety"]["exchange_order_access"])


if __name__ == "__main__":
    unittest.main()
