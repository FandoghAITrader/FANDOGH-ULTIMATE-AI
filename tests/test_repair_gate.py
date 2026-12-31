import os
import sys
import unittest
from pathlib import Path

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".github", "scripts"))
from repair_gate import inspect_candidate


class RepairGateTests(unittest.TestCase):
    def test_safe_read_only_candidate_passes(self):
        report = inspect_candidate(
            ["src/engine.py", "tests/test_engine.py"],
            "+ add bounded read-only calculation\n",
            True,
        )
        self.assertEqual(report["status"], "passed")
        self.assertFalse(report["automatic_merge"])
        self.assertTrue(report["paper_only"])
        self.assertFalse(report["exchange_orders"])

    def test_sensitive_paths_and_traversal_are_blocked(self):
        for path in (".env.local", "config/api_key.json", ".ssh/id_rsa",
                     ".aws/credentials", "keys/private_keys/live.jks",
                     "../outside.py", "C:\\Windows\\system32"):
            with self.subTest(path=path):
                report = inspect_candidate([path], "+ safe\n", True)
                self.assertEqual(report["status"], "blocked")

    def test_secret_material_and_write_permissions_are_blocked(self):
        diffs = (
            "+ -----BEGIN " + "PRIVATE KEY-----\n",
            "+ ghp_" + "abcdefghijklmnopqrstuvwxyz1234567890\n",
            "+ github_pat_" + "abcdefghijklmnopqrstuvwxyz_1234567890\n",
            "+ AKIA" + "1234567890ABCDEF\n",
            "+ actions: " + "write\n",
            "+ contents: " + "write\n",
            "+ permissions: " + "write-all\n",
        )
        for diff in diffs:
            with self.subTest(diff=diff):
                report = inspect_candidate(["src/engine.py"], diff, True)
                self.assertEqual(report["status"], "blocked")

    def test_read_only_permissions_are_allowed(self):
        report = inspect_candidate(
            [".github/workflows/check.yml"],
            "+ permissions:\n+   actions: read\n+   contents: read\n",
            True,
        )
        self.assertEqual(report["status"], "passed")

    def test_mutable_actions_are_blocked_and_commit_pins_are_allowed(self):
        mutable = inspect_candidate(
            [".github/workflows/check.yml"],
            "+        uses: actions/checkout@v4\n",
            True,
        )
        self.assertEqual(mutable["status"], "blocked")
        pinned = inspect_candidate(
            [".github/workflows/check.yml"],
            "+        uses: actions/checkout@11d5960a326750d5838078e36cf38b85af677262\n",
            True,
        )
        self.assertEqual(pinned["status"], "passed")

    def test_binary_symlink_and_submodule_changes_are_blocked(self):
        binary = inspect_candidate(["assets/model.bin"], "Binary files a/b and c/d differ", True)
        symlink = inspect_candidate(["scripts/link"], "+ safe\n", True, diff_summary="create mode 120000 scripts/link")
        submodule = inspect_candidate(["vendor/library"], "+ safe\n", True, diff_summary="create mode 160000 vendor/library")
        self.assertEqual(binary["status"], "blocked")
        self.assertEqual(symlink["status"], "blocked")
        self.assertEqual(submodule["status"], "blocked")

    def test_missing_tests_large_diff_and_non_main_base_are_blocked(self):
        self.assertEqual(inspect_candidate(["src/a.py"], "+ safe\n", False)["status"], "blocked")
        self.assertEqual(inspect_candidate(["src/a.py"], "+ safe\n", True, base_ref="develop")["status"], "blocked")
        self.assertEqual(inspect_candidate(["src/a.py"], "x" * 500001, True)["status"], "blocked")

    def test_binary_marker_text_inside_reviewable_source_diff_is_not_a_binary_patch(self):
        diff = (
            '+ example = "Binary files a/b and c/d differ"\\n'
            '+ note = "GIT binary patch is a git format marker"\\n'
        )
        report = inspect_candidate(["src/engine.py"], diff, True)
        self.assertEqual(report["status"], "passed")

    def test_empty_diff_and_no_files_are_blocked(self):
        self.assertEqual(inspect_candidate([], "", True)["status"], "blocked")

    def test_workflow_runs_gate_with_read_only_permissions_and_pinned_actions(self):
        root = Path(__file__).resolve().parents[1]
        workflow = (root / ".github" / "workflows" / "repair-lifecycle.yml").read_text(encoding="utf-8")
        self.assertIn("python .github/scripts/repair_gate.py", workflow)
        self.assertIn("permissions:\n  actions: read\n  contents: read", workflow)
        self.assertIn("persist-credentials: false", workflow)
        self.assertIn("repair-validation-report.json", workflow)
        self.assertNotIn("actions: write", workflow)


if __name__ == "__main__":
    unittest.main()
