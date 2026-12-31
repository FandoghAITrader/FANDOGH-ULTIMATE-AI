import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".github", "scripts"))
from repair_lifecycle import build_repair_lifecycle, build_review_only_report, build_pull_request_url, load_sentinel_incident, _safe_paths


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

    def test_workflow_run_without_pr_number_does_not_emit_fake_pr_url(self):
        self.assertEqual(build_pull_request_url("https://github.com", "owner/repo", ""), "")
        self.assertEqual(build_pull_request_url("https://github.com", "owner/repo", "0"), "")
        self.assertEqual(build_pull_request_url("https://github.com", "owner/repo", "296"),
                         "https://github.com/owner/repo/pull/296")

    def test_code_review_pr_is_not_misclassified_as_incident_repair(self):
        report = build_review_only_report(
            {"url": "https://github.com/example/repo/pull/348", "base": "main"},
            "abc123",
        )
        self.assertEqual(report["mode"], "code_review_only")
        self.assertEqual(report["lifecycle_status"], "not_applicable")
        self.assertEqual(report["stages"], [])
        self.assertEqual(report["review_gate"]["status"], "awaiting_independent_human_review")
        self.assertFalse(report["review_gate"]["diff_review_attested"])
        self.assertFalse(report["safety"]["automatic_pr_merge"])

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

    def test_validation_requires_explicit_diff_review_attestation(self):
        validation = dict(self.validation, diff_reviewed=False)
        report = build_repair_lifecycle(self.diagnosis, self.proposal, validation, self.pr, now=self.now)
        self.assertEqual(report["stages"][2]["status"], "blocked")
        self.assertIn("diff_review", report["stages"][2]["missing_or_failed_gates"])

    def test_missing_any_required_test_blocks_validation(self):
        for name in ("focused", "regression", "full_suite", "security"):
            with self.subTest(name=name):
                validation = dict(self.validation)
                validation["tests"] = dict(self.validation["tests"], **{name: False})
                report = build_repair_lifecycle(self.diagnosis, self.proposal, validation, self.pr, now=self.now)
                self.assertEqual(report["stages"][2]["status"], "blocked")

    def test_live_order_markers_are_detected_with_whitespace_variants(self):
        for diff in (
            "+ live_" + "trading=True",
            "+ live_" + "trading = 1",
            "+ live_" + "mode: " + "'on'",
            '+ "live_' + 'trading": true',
            "+ live_" + "mode: true",
            '+ "live_' + 'mode" : true',
            "+ live_mode =" + "\n" + " True",
            "+ place_order " + "\n" + "(symbol, quantity)",
            "+ create_order" + "\t" + "(",
        ):
            with self.subTest(diff=diff):
                proposal = dict(self.proposal, diff=diff)
                report = build_repair_lifecycle(
                    self.diagnosis, proposal, self.validation, self.pr, now=self.now
                )
                self.assertEqual(report["stages"][1]["status"], "blocked")

    def test_safe_paths_preserve_case_but_validate_case_insensitively(self):
        paths, reasons = _safe_paths(["Src/MyModule.Py"])
        self.assertEqual(paths, ["Src/MyModule.Py"])
        self.assertEqual(reasons, [])
        _, blocked = _safe_paths(["Config/Secrets/API_KEY.txt"])
        self.assertTrue(any(item.startswith("protected_path:") for item in blocked))

    def test_changed_file_paths_reject_traversal_absolute_and_malformed_values(self):
        for paths in ("src/engine.py", None, ["./"], ["../outside.py"], ["/etc/passwd"],
                      ["C:\\Windows\\system32"], ["C:relative/secrets.txt"], ["src/../secrets/token"],
                      ["bad" + chr(0) + "path"], [None]):
            with self.subTest(paths=paths):
                proposal = dict(self.proposal, changed_files=paths)
                report = build_repair_lifecycle(
                    self.diagnosis, proposal, self.validation, self.pr, now=self.now
                )
                self.assertEqual(report["stages"][1]["status"], "blocked")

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

    def test_sentinel_payload_loader_accepts_bounded_workspace_local_envelope(self):
        with tempfile.TemporaryDirectory(dir=os.getcwd()) as folder:
            payload_path = Path(folder) / "incident.json"
            payload_path.write_text(json.dumps({
                "schema_version": 1,
                "incident": {"kind": "failed_run", "run_id": 88, "conclusion": "failure"},
                "run": {"name": "Sentinel", "id": 88, "status": "completed", "conclusion": "failure"},
                "jobs": [],
                "log_excerpt": "429 rate limit",
            }), encoding="utf-8")
            payload = load_sentinel_incident(str(payload_path.relative_to(Path.cwd())))
            self.assertEqual(payload["run"]["id"], 88)

    def test_sentinel_payload_loader_rejects_malformed_jobs_and_boolean_schema(self):
        base = {
            "schema_version": 1,
            "incident": {"kind": "failed_run", "run_id": 90, "conclusion": "failure"},
            "run": {"id": 90, "status": "completed", "conclusion": "failure"},
            "jobs": None,
            "log_excerpt": "",
        }
        with tempfile.TemporaryDirectory(dir=os.getcwd()) as folder:
            payload_path = Path(folder) / "malformed.json"
            payload_path.write_text(json.dumps(base), encoding="utf-8")
            with self.assertRaises(ValueError):
                load_sentinel_incident(str(payload_path.relative_to(Path.cwd())))
            base["schema_version"] = True
            base["jobs"] = []
            payload_path.write_text(json.dumps(base), encoding="utf-8")
            with self.assertRaises(ValueError):
                load_sentinel_incident(str(payload_path.relative_to(Path.cwd())))

    def test_sentinel_payload_loader_rejects_boolean_run_ids(self):
        with tempfile.TemporaryDirectory(dir=os.getcwd()) as folder:
            payload_path = Path(folder) / "boolean-id.json"
            payload_path.write_text(json.dumps({
                "schema_version": 1,
                "incident": {"kind": "failed_run", "run_id": True, "conclusion": "failure"},
                "run": {"name": "Sentinel", "id": 1, "status": "completed", "conclusion": "failure"},
                "jobs": [],
                "log_excerpt": "",
            }), encoding="utf-8")
            with self.assertRaises(ValueError):
                load_sentinel_incident(str(payload_path.relative_to(Path.cwd())))

    def test_sentinel_payload_loader_rejects_mismatched_run_identity(self):
        with tempfile.TemporaryDirectory(dir=os.getcwd()) as folder:
            payload_path = Path(folder) / "mismatch.json"
            payload_path.write_text(json.dumps({
                "schema_version": 1,
                "incident": {"kind": "failed_run", "run_id": 88, "conclusion": "failure"},
                "run": {"name": "Sentinel", "id": 89, "status": "completed", "conclusion": "failure"},
                "jobs": [],
                "log_excerpt": "",
            }), encoding="utf-8")
            with self.assertRaises(ValueError):
                load_sentinel_incident(str(payload_path.relative_to(Path.cwd())))

    def test_sentinel_payload_loader_rejects_missing_or_invalid_envelopes(self):
        with self.assertRaises(ValueError):
            load_sentinel_incident("../outside.json")
        with tempfile.TemporaryDirectory(dir=os.getcwd()) as folder:
            payload_path = Path(folder) / "bad.json"
            payload_path.write_text(json.dumps({"incident": []}), encoding="utf-8")
            with self.assertRaises(ValueError):
                load_sentinel_incident(str(payload_path.relative_to(Path.cwd())))



    def test_sensitive_config_paths_and_key_formats_are_rejected(self):
        for path in (
            "config/api_key.json",
            "config/private-token.yaml",
            "config/access_token.txt",
            "config/secrets.toml",
            "certs/client.p7c",
            "certs/key.der",
            ".ssh/id_rsa",
            ".aws/credentials",
            "keys/private_keys/active.jks",
        ):
            with self.subTest(path=path):
                _, reasons = _safe_paths([path])
                self.assertTrue(reasons, path)

    def test_secret_material_and_workflow_permission_escalation_are_rejected(self):
        dangerous_diffs = (
            "+ -----BEGIN " + "PRIVATE KEY-----\\n",
            "+ ghp_" + "abcdefghijklmnopqrstuvwxyz1234567890\\n",
            "+ github_pat_" + "abcdefghijklmnopqrstuvwxyz_1234567890\\n",
            "+ AKIA" + "1234567890ABCDEF\\n",
            "+ ASIA" + "1234567890ABCDEF\\n",
            "+ actions: write\\n",
            "+ contents: write\\n",
            "+ permissions: write-all\\n",
        )
        for diff in dangerous_diffs:
            with self.subTest(diff=diff):
                proposal = dict(self.proposal, diff=diff)
                report = build_repair_lifecycle(
                    self.diagnosis, proposal, self.validation, self.pr, now=self.now
                )
                self.assertEqual(report["stages"][1]["status"], "blocked")
                self.assertTrue(report["stages"][1]["reasons"])

    def test_read_only_workflow_permissions_do_not_trigger_escalation(self):
        proposal = dict(self.proposal, diff="+ actions: read\\n+ contents: read\\n")
        report = build_repair_lifecycle(
            self.diagnosis, proposal, self.validation, self.pr, now=self.now
        )
        self.assertEqual(report["stages"][1]["status"], "passed")

if __name__ == "__main__":
    unittest.main()
