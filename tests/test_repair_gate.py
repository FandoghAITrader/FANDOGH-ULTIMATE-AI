import os
import json
import sys
import unittest
from pathlib import Path
from unittest.mock import call, patch

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".github", "scripts"))
from repair_gate import collect_candidate, inspect_candidate, publish_check_run


class RepairGateTests(unittest.TestCase):
    def test_safe_read_only_candidate_passes(self):
        report = inspect_candidate(
            ["src/engine.py", "tests/test_engine.py"],
            "+ add bounded read-only calculation\n",
        )
        self.assertEqual(report["status"], "passed")
        self.assertFalse(report["automatic_merge"])
        self.assertTrue(report["paper_only"])
        self.assertFalse(report["exchange_orders"])

    def test_sensitive_paths_traversal_and_security_files_are_blocked(self):
        for path in (
            ".env.local", "config/api_key.json", ".ssh/id_rsa", ".aws/credentials",
            "keys/private_keys/live.jks", "../outside.py", "C:\\Windows\\system32",
            ".github/scripts/repair_gate.py", ".github/scripts/repair_lifecycle.py",
            ".github/scripts/execution_watchdog.py", ".github/scripts/sentinel_report.py",
            ".github/scripts/new_trusted_helper.py",
            ".github/workflows/pr-security-gate.yml", ".github/workflows/repair-lifecycle.yml",
            ".github/workflows/full_project_tests.yml", ".github/workflows/regression.yml",
            ".github/workflows/dependency_security_audit.yml", ".github/workflows/run.yml",
            ".github/workflows/execution-watchdog.yml", ".github/workflows/paper_watchdog.yml",
            ".github/workflows/archive-toobit-history.yml", ".github/workflows/archive-toobit-orderbook.yml",
            ".github/workflows/toobit-archive-integrity-audit.yml", ".github/workflows/sentinel-x.yml",
            ".github/workflows/sentinel-failure-handoff-e2e.yml",
            ".github/workflows/new-unreviewed-workflow.yml",
            "state_store.py", "durable_notification_dispatch.py", "paper_watchdog.py",
            "tests/test_repair_gate.py",
        ):
            with self.subTest(path=path):
                report = inspect_candidate([path], "+ safe\n")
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
            "+ permissions: { contents: " + "write }\n",
            "+ permissions: { " + '"contents": "write" }\n',
        )
        for diff in diffs:
            with self.subTest(diff=diff):
                report = inspect_candidate(["src/engine.py"], diff)
                self.assertEqual(report["status"], "blocked")

    def test_read_only_permissions_are_allowed(self):
        report = inspect_candidate(
            ["src/check.yml"],
            "+ permissions:\n+   actions: read\n+   contents: read\n",
        )
        self.assertEqual(report["status"], "passed")

    def test_mutable_actions_and_docker_tags_are_blocked(self):
        unpinned = inspect_candidate(["src/check.yml"], "+ uses: attacker/action")
        mutable_docker = inspect_candidate(["src/check.yml"], "+ uses: docker://example/action:latest")
        pinned_docker = inspect_candidate(
            ["src/check.yml"],
            "+ uses: docker://example/action@sha256:" + "a" * 64,
        )
        local = inspect_candidate(["src/check.yml"], "+ uses: ./local-action")
        pinned = inspect_candidate(
            ["src/check.yml"],
            "+ uses: actions/checkout@11d5960a326750d5838078e36cf38b85af677262",
        )
        self.assertEqual(unpinned["status"], "blocked")
        self.assertEqual(mutable_docker["status"], "blocked")
        self.assertEqual(pinned_docker["status"], "passed")
        self.assertEqual(local["status"], "passed")
        self.assertEqual(pinned["status"], "passed")

    def test_binary_symlink_and_submodule_changes_are_blocked(self):
        binary = inspect_candidate(["assets/model.bin"], "Binary files a/b and c/d differ")
        symlink_summary = inspect_candidate(
            ["scripts/link"], "+ safe\n", diff_summary=" create mode 120000 scripts/link"
        )
        symlink_raw = inspect_candidate(
            ["scripts/link"], "+ target\n",
            diff_raw=":120000 120000 abcdef abcdef M\\tscripts/link",
        )
        submodule_raw = inspect_candidate(
            ["vendor/library"], "+ update\n",
            diff_raw=":160000 160000 abcdef abcdef M\\tvendor/library",
        )
        ordinary_name = inspect_candidate(
            ["notes/120000.txt"], "+ safe\n",
            diff_raw=":100644 100644 abcdef abcdef M\\tnotes/120000.txt",
        )
        self.assertEqual(binary["status"], "blocked")
        self.assertEqual(symlink_summary["status"], "blocked")
        self.assertEqual(symlink_raw["status"], "blocked")
        self.assertEqual(submodule_raw["status"], "blocked")
        self.assertEqual(ordinary_name["status"], "passed")

    def test_empty_diff_and_non_main_base_are_blocked(self):
        self.assertEqual(inspect_candidate([], "", "main")["status"], "blocked")
        self.assertEqual(inspect_candidate(["src/a.py"], "+ safe\n", "develop")["status"], "blocked")

    def test_collect_candidate_fetches_pr_ref_and_checks_exact_head(self):
        head = "a" * 40
        with patch("repair_gate._git", side_effect=[
            "", "", head + "\n", "src/engine.py\0tests/test_engine.py\0",
            "+ safe change\n", "", ":100644 100644 abcdef abcdef M\\tsrc/engine.py",
        ]) as git:
            changed, diff, summary, raw = collect_candidate(123, "main", head)
        self.assertEqual(changed, ["src/engine.py", "tests/test_engine.py"])
        self.assertEqual(diff, "+ safe change\n")
        self.assertEqual(summary, "")
        self.assertIn("100644", raw)
        self.assertEqual(
            git.call_args_list[0],
            call("fetch", "--no-tags", "--depth=100", "origin", "main"),
        )
        self.assertEqual(
            git.call_args_list[1],
            call("fetch", "--no-tags", "--depth=100", "origin", head),
        )
        self.assertEqual(git.call_args_list[2], call("rev-parse", "FETCH_HEAD"))
        self.assertIn("--no-renames", git.call_args_list[4].args)

    def test_collect_candidate_fails_closed_on_head_race_or_invalid_pr(self):
        with self.assertRaises(ValueError):
            collect_candidate("0", "main", "a" * 40)
        with self.assertRaises(ValueError):
            collect_candidate(123, "develop", "a" * 40)
        with patch("repair_gate._git", side_effect=["", "", "b" * 40 + "\n"]):
            with self.assertRaises(RuntimeError):
                collect_candidate(123, "main", "a" * 40)

    def test_publish_check_run_updates_existing_check_instead_of_duplicating(self):
        class Response:
            def __init__(self, payload):
                self.payload = json.dumps(payload).encode("utf-8")
            def __enter__(self):
                return self
            def __exit__(self, *args):
                return False
            def read(self):
                return self.payload

        head = "a" * 40
        external_id = "fandogh-pr-security:123:" + head
        report = {
            "status": "blocked",
            "changed_files": [".github/workflows/run.yml"],
            "reasons": ["manual_security_review_required:.github/workflows/run.yml"],
            "warnings": [],
            "diff_sha256": "abc123",
        }
        with patch("repair_gate.urlopen", side_effect=[
            Response({"check_runs": [{"id": 77, "external_id": external_id}]}),
            Response({"id": 77}),
        ]) as mocked:
            published = publish_check_run(
                report, "token", "FandoghAITrader/FANDOGH-ULTIMATE-AI",
                123, head, "https://github.com/FandoghAITrader/FANDOGH-ULTIMATE-AI/actions/runs/99",
            )
        self.assertTrue(published)
        self.assertEqual(mocked.call_count, 2)
        request = mocked.call_args_list[1].args[0]
        self.assertEqual(request.get_method(), "PATCH")
        payload = json.loads(request.data.decode("utf-8"))
        self.assertEqual(payload["conclusion"], "failure")
        self.assertEqual(payload["external_id"], external_id)
        self.assertNotIn("head_sha", payload)

    def test_publish_check_run_creates_new_check_when_none_exists(self):
        class Response:
            def __init__(self, payload):
                self.payload = json.dumps(payload).encode("utf-8")
            def __enter__(self):
                return self
            def __exit__(self, *args):
                return False
            def read(self):
                return self.payload

        head = "b" * 40
        with patch("repair_gate.urlopen", side_effect=[
            Response({"check_runs": []}), Response({"id": 88}),
        ]) as mocked:
            published = publish_check_run(
                {"status": "passed", "changed_files": ["src/engine.py"],
                 "reasons": [], "warnings": [], "diff_sha256": "def456"},
                "token", "FandoghAITrader/FANDOGH-ULTIMATE-AI", 124, head,
            )
        self.assertTrue(published)
        request = mocked.call_args_list[1].args[0]
        self.assertEqual(request.get_method(), "POST")
        payload = json.loads(request.data.decode("utf-8"))
        self.assertEqual(payload["conclusion"], "success")

    def test_publish_check_run_fails_closed_without_token(self):
        self.assertFalse(
            publish_check_run(
                {"status": "passed"}, "", "FandoghAITrader/FANDOGH-ULTIMATE-AI",
                123, "a" * 40,
            )
        )

    def test_workflow_uses_trusted_workflow_run_and_limited_check_write_permission(self):
        root = Path(__file__).resolve().parents[1]
        workflow = (root / ".github" / "workflows" / "pr-security-gate.yml").read_text(encoding="utf-8")
        self.assertIn("workflow_run:", workflow)
        self.assertIn('workflows: ["Full Project Test Suite"]', workflow)
        self.assertNotIn('FANDOGH regression tests', workflow)
        self.assertIn("fetch-depth: 1", workflow)
        self.assertIn("pull_requests[0].head.sha", workflow)
        self.assertIn("workflow_run.conclusion == 'success'", workflow)
        self.assertIn("permissions:\n  checks: write\n  contents: read", workflow)
        self.assertIn("ref: main", workflow)
        self.assertIn("persist-credentials: false", workflow)
        self.assertIn("workflow_run.pull_requests[0].head.sha", workflow)
        self.assertIn("GITHUB_TOKEN: " + "$" + "{{ github.token }}", workflow)
        self.assertIn("python .github/scripts/repair_gate.py", workflow)
        self.assertNotIn("pull_request_target:", workflow)
        self.assertNotIn("actions: write", workflow)
        self.assertNotIn("contents: write", workflow)


if __name__ == "__main__":
    unittest.main()
