import io
import os
import sys
import unittest
import zipfile
import zlib
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".github", "scripts"))
import failure_triage


class FailureTriageTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 12, 29, 0, 0, tzinfo=timezone.utc)

    def test_parse_timestamp_normalizes_naive_values_to_utc(self):
        parsed = failure_triage.parse_timestamp("2026-12-29T00:00:00")
        self.assertEqual(parsed.tzinfo, timezone.utc)
        self.assertEqual(parsed, self.now)

    def test_failed_job_summary_bounds_untrusted_metadata(self):
        summary = failure_triage.failed_job_summary({"jobs": [{
            "id": 2, "name": "n" * 1000, "html_url": "u" * 2000,
            "conclusion": "failure",
            "steps": [{"name": "s" * 1000, "conclusion": "failure"} for _ in range(100)],
        }]})
        self.assertEqual(len(summary), 1)
        self.assertEqual(len(summary[0]["name"]), 200)
        self.assertEqual(len(summary[0]["url"]), 1000)
        self.assertEqual(len(summary[0]["steps"]), 50)
        self.assertEqual(len(summary[0]["failed_steps"][0]), 200)

    def test_selects_recent_main_failures_only(self):
        runs = [
            {"id": 1, "head_branch": "main", "status": "completed", "conclusion": "failure",
             "created_at": (self.now - timedelta(minutes=5)).isoformat()},
            {"id": 2, "head_branch": "feature/x", "status": "completed", "conclusion": "failure",
             "created_at": (self.now - timedelta(minutes=5)).isoformat()},
            {"id": 3, "head_branch": "main", "status": "in_progress", "conclusion": None,
             "created_at": (self.now - timedelta(minutes=5)).isoformat()},
            {"id": 4, "head_branch": "main", "status": "completed", "conclusion": "failure",
             "created_at": (self.now - timedelta(hours=25)).isoformat()},
            {"id": 5, "head_branch": "main", "status": "completed", "conclusion": "success",
             "created_at": (self.now - timedelta(minutes=5)).isoformat()},
        ]
        self.assertEqual([r["id"] for r in failure_triage.select_failed_runs(runs, self.now)], [1])

    def test_expected_sentinel_failure_is_excluded_from_triage(self):
        run = {
            "id": 777, "name": "FANDOGH Sentinel Failure Handoff E2E",
            "event": "workflow_dispatch", "head_branch": "main",
            "status": "completed", "conclusion": "failure",
            "created_at": (self.now - timedelta(minutes=1)).isoformat(),
        }
        self.assertEqual(failure_triage.select_failed_runs([run], self.now), [])

    def test_select_failed_runs_rejects_non_list_payload(self):
        self.assertEqual(failure_triage.select_failed_runs(42, self.now), [])
        self.assertEqual(failure_triage.select_failed_runs({"workflow_runs": []}, self.now), [])

    def test_failed_job_summary_handles_malformed_api_shapes(self):
        for payload in (None, [], {}, {"jobs": None}, {"jobs": "not-a-list"},
                        {"jobs": [None, "bad", {"conclusion": "failure", "steps": None},
                                  {"conclusion": "failure", "steps": "bad"},
                                  {"conclusion": "failure", "steps": [None, "bad",
                                   {"name": "failed", "conclusion": "failure"}]}]}):
            summary = failure_triage.failed_job_summary(payload)
            self.assertIsInstance(summary, list)
        summary = failure_triage.failed_job_summary({"jobs": [
            {"conclusion": "failure", "steps": None},
            {"conclusion": "failure", "steps": [{"name": "x", "conclusion": "failure"}]},
        ]})
        self.assertEqual(summary[0]["steps"], [])
        self.assertEqual(summary[1]["failed_steps"], ["x"])

    def test_select_failed_runs_ignores_non_object_and_invalid_id_entries(self):
        recent = (self.now - timedelta(minutes=1)).isoformat()
        runs = [
            None, "invalid", {"head_branch": "feature"},
            {"head_branch": "main", "status": "completed", "conclusion": "failure",
             "created_at": recent},
            {"id": True, "head_branch": "main", "status": "completed",
             "conclusion": "failure", "created_at": recent},
            {"id": 42, "head_branch": "main", "status": "completed",
             "conclusion": "failure", "created_at": recent},
        ]
        self.assertEqual([item["id"] for item in failure_triage.select_failed_runs(runs, self.now)], [42])

    @patch.object(failure_triage, "api_request", side_effect=[None, {}])
    def test_triage_handles_malformed_top_level_api_payloads(self, api):
        result = failure_triage.triage_failures("owner/repo", "token", now=self.now)
        self.assertEqual(result, {"selected": 0, "created": [], "already_reported": [], "policy_blocks": []})
        self.assertEqual(api.call_count, 2)

    @patch.object(failure_triage, "api_request")
    def test_triage_handles_malformed_issue_and_job_payloads(self, api):
        run = {"id": 9020, "name": "Malformed API", "head_branch": "main",
               "status": "completed", "conclusion": "failure",
               "created_at": (self.now - timedelta(minutes=1)).isoformat()}
        api.side_effect = [
            {"workflow_runs": [run]},
            {"unexpected": "not-a-list"},
            None,
            None,
        ]
        with patch.object(failure_triage, "fetch_failed_job_log_excerpt", return_value="") as logs:
            result = failure_triage.triage_failures("owner/repo", "token", now=self.now)
        self.assertEqual(result["selected"], 1)
        self.assertEqual(result["created"][0]["issue_url"], "")
        logs.assert_called_once_with("owner/repo", [], "token")
        self.assertEqual(api.call_count, 4)

    def test_log_extraction_has_strict_aggregate_output_cap(self):
        archive_buffer = io.BytesIO()
        with zipfile.ZipFile(archive_buffer, "w", zipfile.ZIP_DEFLATED) as archive:
            for index in range(40):
                archive.writestr(f"{index}_Run_tests.txt", ("diagnostic-line-" * 5000).encode())
        payload = archive_buffer.getvalue()
        response = io.BytesIO(payload)
        jobs = [{"id": index + 1, "name": "failed", "conclusion": "failure",
                 "steps": [{"name": "Run tests", "conclusion": "failure"}]}
                for index in range(20)]
        with patch.object(failure_triage, "urlopen", return_value=response) as mocked:
            excerpt = failure_triage.fetch_failed_job_log_excerpt("owner/repo", jobs, "token")
        self.assertLessEqual(len(excerpt.encode("utf-8")), failure_triage.MAX_TOTAL_LOG_BYTES)
        self.assertLessEqual(mocked.call_count, failure_triage.MAX_LOG_JOBS)

    def test_corrupt_compressed_log_data_fails_closed(self):
        valid_zip = io.BytesIO()
        with zipfile.ZipFile(valid_zip, "w") as archive:
            archive.writestr("0_Run_tests.txt", "test")
        with patch.object(failure_triage, "urlopen", return_value=io.BytesIO(valid_zip.getvalue())), \
             patch.object(failure_triage.zipfile, "ZipFile", side_effect=zlib.error("bad deflate stream")):
            excerpt = failure_triage.fetch_failed_job_log_excerpt(
                "owner/repo", [{"id": 9, "conclusion": "failure",
                 "steps": [{"name": "Run tests", "conclusion": "failure"}]}], "token"
            )
        self.assertEqual(excerpt, "")

    def test_timed_out_job_includes_cancelled_step_log(self):
        archive_buffer = io.BytesIO()
        with zipfile.ZipFile(archive_buffer, "w", zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("0_Run_tests.txt", "Process exceeded time limit")
        jobs = [{
            "id": 811, "name": "tests", "conclusion": "timed_out",
            "steps": [{"name": "Run tests", "conclusion": "cancelled"}],
        }]
        with patch.object(failure_triage, "urlopen",
                          return_value=io.BytesIO(archive_buffer.getvalue())):
            excerpt = failure_triage.fetch_failed_job_log_excerpt("owner/repo", jobs, "token")
        self.assertIn("Process exceeded time limit", excerpt)

    def test_log_extraction_ignores_successful_step_logs(self):
        archive_buffer = io.BytesIO()
        with zipfile.ZipFile(archive_buffer, "w", zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("0_Set_up_job.txt", "HTTP 429 rate limit")
            archive.writestr("1_Run_tests.txt", "AssertionError: expected value")
        jobs = [{
            "id": 700, "name": "tests", "conclusion": "failure",
            "steps": [
                {"name": "Set up job", "conclusion": "success"},
                {"name": "Run tests", "conclusion": "failure"},
            ],
        }]
        with patch.object(failure_triage, "urlopen",
                          return_value=io.BytesIO(archive_buffer.getvalue())):
            excerpt = failure_triage.fetch_failed_job_log_excerpt("owner/repo", jobs, "token")
        self.assertIn("AssertionError", excerpt)
        self.assertNotIn("HTTP 429", excerpt)

    def test_log_request_budget_counts_failed_download_attempts(self):
        jobs = [{
            "id": index + 1, "name": "failed", "conclusion": "failure",
            "steps": [{"name": "Run tests", "conclusion": "failure"}],
        } for index in range(30)]
        with patch.object(failure_triage, "urlopen",
                          side_effect=failure_triage.URLError("unavailable")) as mocked:
            excerpt = failure_triage.fetch_failed_job_log_excerpt("owner/repo", jobs, "token")
        self.assertEqual(excerpt, "")
        self.assertEqual(mocked.call_count, failure_triage.MAX_LOG_JOBS)

    def test_log_output_byte_cap_survives_invalid_utf8_expansion(self):
        archive_buffer = io.BytesIO()
        with zipfile.ZipFile(archive_buffer, "w", zipfile.ZIP_DEFLATED) as archive:
            for index in range(10):
                archive.writestr(f"{index}_Run_tests.txt", bytes([255]) * 32_000)
        jobs = [{
            "id": 800, "name": "tests", "conclusion": "failure",
            "steps": [{"name": "Run tests", "conclusion": "failure"}],
        }]
        with patch.object(failure_triage, "urlopen",
                          return_value=io.BytesIO(archive_buffer.getvalue())):
            excerpt = failure_triage.fetch_failed_job_log_excerpt("owner/repo", jobs, "token")
        self.assertLessEqual(len(excerpt.encode("utf-8")), failure_triage.MAX_TOTAL_LOG_BYTES)

    def test_total_compressed_log_download_budget_is_enforced(self):
        jobs = [{
            "id": index + 1, "name": "failed", "conclusion": "failure",
            "steps": [{"name": "Run tests", "conclusion": "failure"}],
        } for index in range(10)]
        with patch.object(failure_triage, "MAX_LOG_ARCHIVE_BYTES", 100):
            with patch.object(failure_triage, "MAX_TOTAL_LOG_ARCHIVE_BYTES", 250):
                with patch.object(failure_triage, "urlopen",
                                  side_effect=lambda *args, **kwargs: io.BytesIO(b"x" * 100)) as mocked:
                    failure_triage.fetch_failed_job_log_excerpt("owner/repo", jobs, "token")
        self.assertEqual(mocked.call_count, 3)

    def test_log_archive_download_is_bounded(self):
        response = io.BytesIO(b"x" * (failure_triage.MAX_LOG_ARCHIVE_BYTES + 1))
        with patch.object(failure_triage, "urlopen", return_value=response) as mocked:
            excerpt = failure_triage.fetch_failed_job_log_excerpt(
                "owner/repo", [{"id": 1, "conclusion": "failure",
                 "steps": [{"name": "Run tests", "conclusion": "failure"}]}], "token"
            )
        self.assertEqual(excerpt, "")
        self.assertEqual(mocked.call_count, 1)

    def test_failed_job_summary_includes_only_failed_steps(self):
        payload = {"jobs": [
            {"name": "unit-tests", "conclusion": "failure", "html_url": "https://example/job",
             "steps": [{"name": "Install", "conclusion": "success"},
                       {"name": "Run tests", "conclusion": "failure"}]},
            {"name": "deploy", "conclusion": "success", "steps": []},
        ]}
        summary = failure_triage.failed_job_summary(payload)
        self.assertEqual(len(summary), 1)
        self.assertEqual(summary[0]["failed_steps"], ["Run tests"])
        self.assertEqual(summary[0]["steps"][-1], {
            "name": "Run tests", "conclusion": "failure"
        })

    def test_failed_job_summary_preserves_job_id_for_log_lookup(self):
        summary = failure_triage.failed_job_summary({"jobs": [
            {"id": 1234, "name": "tests", "conclusion": "failure", "steps": []}
        ]})
        self.assertEqual(summary[0]["id"], 1234)

    @patch.object(failure_triage, "urlopen", side_effect=failure_triage.URLError("logs unavailable"))
    def test_log_retrieval_failure_returns_no_evidence(self, _urlopen):
        excerpt = failure_triage.fetch_failed_job_log_excerpt(
            "owner/repo", [{"id": 1234, "conclusion": "failure"}], "token"
        )
        self.assertEqual(excerpt, "")
        diagnosis = failure_triage.diagnose_failure(
            {"name": "workflow"}, [{"steps": [{"name": "test", "conclusion": "failure"}]}],
            excerpt,
        )
        self.assertEqual(diagnosis["confidence"], "low")
        self.assertFalse(diagnosis["repair_allowed"])

    def test_log_redaction_removes_common_credentials(self):
        excerpt = failure_triage.redact_log_excerpt(
            "Authorization: Bearer abcdefghijklmnop token=secret-value "
            "123456:abcdefghijklmnopqrstuvwxyz"
        )
        self.assertNotIn("abcdefghijklmnop", excerpt)
        self.assertNotIn("secret-value", excerpt)
        self.assertNotIn("123456:abcdefghijklmnopqrstuvwxyz", excerpt)
        complex_values = [
            '"password": "two words secret"',
            "access_token=" + "abc" + ".def" + ".ghi",
            "AKIA" + "ABCDEFGHIJKLMNOP",
            "xox" + "b-" + "123456789012" + "-" + "abcdefghijklmnop",
            "eyJ" + "abcdefghijk" + "." + "abcdefghijk" + "." + "abcdefghijk",
            "-----BEGIN RSA " + "PRIVATE KEY-----\nprivate-material\n-----END RSA " + "PRIVATE KEY-----",
        ]
        complex_secrets = failure_triage.redact_log_excerpt(" ".join(complex_values))
        for secret in ("two words secret", "abc.def.ghi", "AKIA" + "ABCDEFGHIJKLMNOP",
                       "eyJabcdefghijk.abcdefghijk.abcdefghijk", "private-material"):
            self.assertNotIn(secret, complex_secrets)
        self.assertNotIn("xox" + "b-" + "123456789012" + "-" + "abcdefghijklmnop", complex_secrets)

    def test_issue_title_is_unique_per_workflow_run(self):
        run = {"id": 9001, "name": "Full Project Test Suite"}
        self.assertEqual(
            failure_triage.issue_title(run),
            "[AUTO-TRIAGE] Full Project Test Suite failed (run 9001)",
        )

    def test_issue_body_contains_evidence_and_safety_gates(self):
        run = {"id": 9002, "name": "Regression", "event": "push", "head_branch": "main",
               "head_sha": "abc123", "conclusion": "failure", "created_at": "2026-12-28T23:00:00Z",
               "html_url": "https://github.com/example/run/9002"}
        body = failure_triage.issue_body(run, [{
            "name": "test", "url": "https://github.com/example/job/1",
            "conclusion": "failure", "failed_steps": ["Run root tests"],
        }])
        self.assertIn("Run root tests", body)
        self.assertIn("Repair preparation checklist", body)
        self.assertIn("PAPER-only", body)
        self.assertIn("never enable live orders", body)
        self.assertIn("does not edit source files", body)

    def test_diagnosis_is_evidence_based_and_explicitly_heuristic(self):
        run = {"name": "FANDOGH regression tests"}
        jobs = [{
            "name": "regression", "conclusion": "failure",
            "steps": [{"name": "Run root test suite", "conclusion": "failure"}],
        }]
        diagnosis = failure_triage.diagnose_failure(run, jobs)
        self.assertEqual(diagnosis["category"], "unknown")
        # A failed step label locates the failure but does not prove its cause.
        self.assertEqual(diagnosis["confidence"], "low")
        self.assertTrue(diagnosis["is_heuristic"])
        self.assertIn("run root test suite", " ".join(diagnosis["evidence"]).lower())
        self.assertFalse(diagnosis["repair_allowed"])

    def test_unclassified_failed_step_does_not_inflate_diagnostic_confidence(self):
        diagnosis = failure_triage.diagnose_failure(
            {"name": "Unfamiliar workflow"},
            [{"name": "job", "conclusion": "failure",
              "steps": [{"name": "Run opaque command", "conclusion": "failure"}]}],
        )
        self.assertEqual(diagnosis["category"], "unknown")
        self.assertEqual(diagnosis["confidence"], "low")
        self.assertTrue(diagnosis["evidence"])

    def test_issue_body_includes_diagnostic_hypothesis_and_safety_boundary(self):
        run = {"id": 9030, "name": "Regression", "event": "push",
               "head_branch": "main", "head_sha": "abc", "conclusion": "failure"}
        diagnosis = {
            "category": "test_regression", "confidence": "medium",
            "evidence": ["assertionerror"],
            "recommended_action": "Reproduce the failing test.",
            "is_heuristic": True,
        }
        body = failure_triage.issue_body(run, [], diagnosis)
        self.assertIn("Evidence-based diagnostic hypothesis", body)
        self.assertIn("not a probability", body)
        self.assertIn("not a confirmed root cause", body)
        self.assertIn("No automatic source-code patch or merge", body)

    def test_failure_triage_is_decoupled_from_workflow_completion_events(self):
        workflow_path = os.path.join(
            os.path.dirname(__file__), "..", ".github", "workflows", "failure-triage.yml"
        )
        with open(workflow_path, encoding="utf-8") as workflow_file:
            workflow = workflow_file.read()
        triggers = workflow.split("on:", 1)[1].split("permissions:", 1)[0]
        self.assertNotIn("workflow_run:", triggers)
        self.assertIn("schedule:", triggers)
        self.assertIn("workflow_dispatch:", triggers)
        self.assertIn('cron: "7,22,37,52 * * * *"', triggers)

    def test_failure_triage_does_not_subscribe_to_monitor_completion_events(self):
        workflow_path = os.path.join(
            os.path.dirname(__file__), "..", ".github", "workflows", "failure-triage.yml"
        )
        with open(workflow_path, encoding="utf-8") as workflow_file:
            workflow = workflow_file.read()
        triggers = workflow.split("on:", 1)[1].split("permissions:", 1)[0]
        for workflow_name in (
            "FANDOGH Failure Triage",
            "FANDOGH Execution Watchdog",
            "FANDOGH ULTIMATE AI",
            "Toobit Perpetual Order Book Archive",
        ):
            self.assertNotIn(workflow_name, triggers)

    @patch.object(failure_triage, "api_request")
    def test_triage_creates_one_issue_and_deduplicates(self, api):
        run = {"id": 9010, "name": "Full Suite", "head_branch": "main",
               "status": "completed", "conclusion": "failure",
               "created_at": (self.now - timedelta(minutes=1)).isoformat(),
               "event": "push", "head_sha": "abc", "html_url": "https://example/run"}
        api.side_effect = [
            {"workflow_runs": [run]},
            [],
            {"jobs": [{"name": "tests", "conclusion": "failure", "steps": [
                {"name": "Run tests", "conclusion": "failure"}]}]},
            {"html_url": "https://github.com/example/issues/77"},
        ]
        with patch.object(failure_triage, "fetch_failed_job_log_excerpt",
                          return_value="API rate limit exceeded: HTTP 429") as log_fetch:
            result = failure_triage.triage_failures("owner/repo", "token", now=self.now)
        self.assertEqual(result["selected"], 1)
        self.assertEqual(result["created"][0]["run_id"], 9010)
        self.assertEqual(result["created"][0]["diagnosis"]["confidence"], "medium")
        log_fetch.assert_called_once()
        self.assertEqual(api.call_count, 4)


    def test_security_review_block_requires_complete_trusted_report(self):
        run = {
            "name": "FANDOGH Pull Request Security Gate",
            "event": "workflow_run", "head_branch": "main",
            "status": "completed", "conclusion": "failure",
        }
        report = {
            "status": "blocked", "base_ref": "main",
            "changed_files": [".github/scripts/execution_watchdog.py"],
            "reasons": ["manual_security_review_required:.github/scripts/execution_watchdog.py"],
            "diff_sha256": "a" * 64, "automatic_merge": False,
            "paper_only": True, "exchange_orders": False,
        }
        log = "trusted gate report " + __import__("json").dumps(report)
        self.assertEqual(failure_triage.is_expected_security_review_block(run, log), report)
        invalid = [
            dict(report, automatic_merge=True),
            dict(report, paper_only=False),
            dict(report, exchange_orders=True),
            dict(report, base_ref="feature"),
            dict(report, changed_files=["../unsafe.py"]),
            dict(report, reasons=["manual_security_review_required:other.py"]),
            dict(report, reasons=["manual_security_review_required:.github/scripts/execution_watchdog.py", "unsafe_marker"]),
            dict(report, diff_sha256="z" * 64),
        ]
        for item in invalid:
            with self.subTest(item=item):
                self.assertIsNone(failure_triage.is_expected_security_review_block(
                    run, "report " + __import__("json").dumps(item)
                ))
        self.assertIsNone(failure_triage.is_expected_security_review_block(
            dict(run, name="Unrelated workflow"), log
        ))

    @patch.object(failure_triage, "api_request")
    def test_verified_security_policy_block_does_not_create_operational_issue(self, api):
        run = {
            "id": 9021, "name": "FANDOGH Pull Request Security Gate",
            "event": "workflow_run", "head_branch": "main",
            "status": "completed", "conclusion": "failure",
            "created_at": (self.now - timedelta(minutes=1)).isoformat(),
        }
        report = {
            "status": "blocked", "base_ref": "main",
            "changed_files": [".github/scripts/execution_watchdog.py"],
            "reasons": ["manual_security_review_required:.github/scripts/execution_watchdog.py"],
            "diff_sha256": "b" * 64, "automatic_merge": False,
            "paper_only": True, "exchange_orders": False,
        }
        api.side_effect = [
            {"workflow_runs": [run]}, [],
            {"jobs": [{"id": 22, "name": "inspect", "conclusion": "failure",
                       "steps": [{"name": "Inspect PR diff", "conclusion": "failure"}]}]},
        ]
        with patch.object(failure_triage, "fetch_failed_job_log_excerpt",
                          return_value="gate report " + __import__("json").dumps(report)):
            result = failure_triage.triage_failures("owner/repo", "token", now=self.now)
        self.assertEqual(result["created"], [])
        self.assertEqual(result["policy_blocks"], [
            {"run_id": 9021, "diff_sha256": "b" * 64}
        ])
        self.assertEqual(api.call_count, 3)

    @patch.object(failure_triage, "api_request")
    def test_existing_issue_is_not_duplicated(self, api):
        run = {"id": 9011, "name": "Full Suite", "head_branch": "main",
               "status": "completed", "conclusion": "failure",
               "created_at": (self.now - timedelta(minutes=1)).isoformat()}
        title = failure_triage.issue_title(run)
        api.side_effect = [{"workflow_runs": [run]}, [{"title": title}]]
        result = failure_triage.triage_failures("owner/repo", "token", now=self.now)
        self.assertEqual(result["created"], [])
        self.assertEqual(result["already_reported"], [9011])
        self.assertEqual(api.call_count, 2)


if __name__ == "__main__":
    unittest.main()
