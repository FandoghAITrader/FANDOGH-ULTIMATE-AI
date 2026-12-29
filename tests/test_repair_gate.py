import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".github", "scripts"))
from repair_gate import inspect_candidate


class RepairGateTests(unittest.TestCase):
    def test_safe_candidate_passes_only_when_tests_pass(self):
        report = inspect_candidate(
            ["src/indicator.py", "tests/test_indicator.py"],
            "+ return calculate_signal(data)\n",
            True,
        )
        self.assertEqual(report["decision"], "PASS")
        self.assertFalse(report["automatic_merge"])
        self.assertFalse(report["live_orders_allowed"])

    def test_failed_or_unconfirmed_tests_reject_candidate(self):
        for state in (False, None):
            with self.subTest(state=state):
                report = inspect_candidate(["src/logic.py"], "+ safe change\n", state)
                self.assertEqual(report["decision"], "REJECT")
                self.assertIn("required_tests_not_confirmed_passing", report["reasons"])

    def test_live_order_markers_are_rejected(self):
        for marker in ("create_" + "order(", "place_" + "order(", "cancel_" + "order(", "enable_live_" + "trading"):
            with self.subTest(marker=marker):
                report = inspect_candidate(["src/logic.py"], "+" + marker + "\n", True)
                self.assertEqual(report["decision"], "REJECT")
                self.assertTrue(any(x.startswith("unsafe_execution_marker:") for x in report["reasons"]))

    def test_protected_paths_are_rejected(self):
        report = inspect_candidate([".env", "src/logic.py"], "+ safe change\n", True)
        self.assertEqual(report["decision"], "REJECT")
        self.assertIn("protected_path:.env", report["reasons"])

    def test_key_material_is_rejected(self):
        report = inspect_candidate(["certs/private.pem"], "+ safe change\n", True)
        self.assertEqual(report["decision"], "REJECT")
        self.assertIn("credential_or_key_file:certs/private.pem", report["reasons"])

    def test_env_variants_and_sensitive_config_files_are_rejected(self):
        for path in (".env.local", "config/secrets.json", "config/credentials.yaml",
                     "config/private-token.txt", "certs/client.p12"):
            with self.subTest(path=path):
                report = inspect_candidate([path], "+ safe change\n", True)
                self.assertEqual(report["decision"], "REJECT")
                self.assertTrue(any(
                    reason.startswith(("protected_path:", "sensitive_config_file:",
                                       "credential_or_key_file:"))
                    for reason in report["reasons"]
                ))

    def test_workflow_permission_escalation_is_rejected(self):
        report = inspect_candidate(
            [".github/workflows/build.yml"],
            "+ contents: write\n",
            True,
        )
        self.assertEqual(report["decision"], "REJECT")
        self.assertIn("workflow_permission_escalation", report["reasons"])

    def test_private_key_and_token_material_are_rejected(self):
        for marker in ("+ -----BEGIN " + "PRIVATE " + "KEY-----\n",
                       "+ ghp_" + "abcdefghijklmnopqrstuvwxyz1234567890\n",
                       "+ AKIA" + "1234567890ABCDEF\n"):
            with self.subTest(marker=marker):
                report = inspect_candidate(["src/config.py"], marker, True)
                self.assertEqual(report["decision"], "REJECT")

    def test_non_main_base_is_rejected(self):
        report = inspect_candidate(["src/logic.py"], "+ safe change\n", True, "release")
        self.assertEqual(report["decision"], "REJECT")
        self.assertIn("base_branch_not_allowlisted", report["reasons"])

    def test_empty_diff_and_no_files_fail_closed(self):
        report = inspect_candidate([], "", True)
        self.assertEqual(report["decision"], "REJECT")
        self.assertIn("no_changed_files_detected", report["reasons"])
        self.assertIn("empty_or_missing_diff", report["reasons"])

    def test_report_explicitly_disables_live_and_mutating_actions(self):
        report = inspect_candidate(["src/logic.py"], "+ safe change\n", True)
        self.assertFalse(report["live_orders_allowed"])
        self.assertFalse(report["paper_state_mutation_allowed"])
        self.assertFalse(report["automatic_merge"])
        self.assertTrue(report["validator_is_not_patch_generator"])


if __name__ == "__main__":
    unittest.main()
