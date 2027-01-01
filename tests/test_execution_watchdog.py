import io
import json
import os
import sys
import tempfile
import unittest
from unittest.mock import patch
import zipfile
import zlib
from datetime import datetime, timedelta, timezone

sys.path.insert(
    0, os.path.join(os.path.dirname(__file__), "..", ".github", "scripts")
)
from execution_watchdog import (
    _workflow_runs,
    should_ignore_workflow_run_event,
    evaluate_event,
    evaluate_archive_health,
    evaluate_orderbook_archive_health,
    is_actionable_workflow_failure,
    issue_body,
    find_open_alert,
    scheduled_runs_with_event,
    telegram_alert_delivered,
    should_dispatch_orderbook_recovery,
    build_orderbook_archive_run_queries,
    should_dispatch_paper_recovery,
    should_dispatch_archive_recovery,
    TELEGRAM_DELIVERY_MARKER,
    eligible_archive_retry,
    build_sentinel_health_report,
    sentinel_health_markdown,
    build_repair_evidence_envelope,
    write_repair_evidence_envelope,
    redact_log_excerpt,
    fetch_failed_job_log_excerpt,
    is_superseded_pr_security_gate_failure,
    reconcile_superseded_pr_security_gate_failures,
    MAX_TOTAL_LOG_BYTES,
    MAX_LOG_ARCHIVE_BYTES,
)


class ExecutionWatchdogTests(unittest.TestCase):
    def test_superseded_pr_security_failure_requires_exact_successful_new_head_check(self):
        failed_sha = "a" * 40
        current_sha = "b" * 40
        run = {
            "id": 900, "name": "FANDOGH Pull Request Security Gate",
            "status": "completed", "conclusion": "failure",
        }
        excerpt = f"PR_NUMBER: 630\nPR_HEAD_SHA: {failed_sha}\n"
        check = {
            "name": "FANDOGH Pull Request Security Gate",
            "head_sha": current_sha,
            "external_id": f"fandogh-pr-security:630:{current_sha}",
            "status": "completed", "conclusion": "success",
        }
        with patch("execution_watchdog.api_request", side_effect=[
            {"head": {"sha": current_sha}},
            {"check_runs": [check]},
        ]) as mocked:
            self.assertTrue(
                is_superseded_pr_security_gate_failure(
                    "owner/repo", run, excerpt, "token"
                )
            )
        self.assertEqual(mocked.call_count, 2)

    def test_pr_security_failure_is_not_suppressed_without_matching_success(self):
        failed_sha = "a" * 40
        current_sha = "b" * 40
        run = {
            "id": 901, "name": "FANDOGH Pull Request Security Gate",
            "status": "completed", "conclusion": "failure",
        }
        excerpt = f"PR_NUMBER: 630\nPR_HEAD_SHA: {failed_sha}\n"
        wrong_check = {
            "name": "FANDOGH Pull Request Security Gate",
            "head_sha": current_sha,
            "external_id": f"fandogh-pr-security:629:{current_sha}",
            "status": "completed", "conclusion": "success",
        }
        with patch("execution_watchdog.api_request", side_effect=[
            {"head": {"sha": current_sha}},
            {"check_runs": [wrong_check]},
        ]):
            self.assertFalse(
                is_superseded_pr_security_gate_failure(
                    "owner/repo", run, excerpt, "token"
                )
            )

    def test_current_head_failure_and_missing_log_identity_fail_closed(self):
        failed_sha = "a" * 40
        run = {
            "id": 902, "name": "FANDOGH Pull Request Security Gate",
            "status": "completed", "conclusion": "failure",
        }
        with patch("execution_watchdog.api_request", return_value={"head": {"sha": failed_sha}}) as mocked:
            self.assertFalse(
                is_superseded_pr_security_gate_failure(
                    "owner/repo", run,
                    f"PR_NUMBER: 630\nPR_HEAD_SHA: {failed_sha}\n", "token"
                )
            )
        mocked.assert_called_once()
        self.assertFalse(
            is_superseded_pr_security_gate_failure(
                "owner/repo", run, "failed gate without PR identity", "token"
            )
        )

    def test_reconciler_marks_only_confirmed_superseded_pr_gate_runs(self):
        failed_sha = "a" * 40
        current_sha = "b" * 40
        run = {
            "id": 903, "name": "FANDOGH Pull Request Security Gate",
            "status": "completed", "conclusion": "failure",
        }
        jobs = [{"id": 904, "name": "inspect", "conclusion": "failure",
                 "steps": [{"name": "Inspect PR diff", "conclusion": "failure"}]}]
        excerpt = f"PR_NUMBER: 630\nPR_HEAD_SHA: {failed_sha}\n"
        check = {
            "name": "FANDOGH Pull Request Security Gate", "head_sha": current_sha,
            "external_id": f"fandogh-pr-security:630:{current_sha}",
            "status": "completed", "conclusion": "success",
        }
        with patch("execution_watchdog.api_request", side_effect=[
            {"jobs": jobs},
            {"head": {"sha": current_sha}},
            {"check_runs": [check]},
        ]), patch("execution_watchdog.fetch_failed_job_log_excerpt", return_value=excerpt):
            self.assertEqual(
                reconcile_superseded_pr_security_gate_failures(
                    "owner/repo", [run], "token"
                ),
                [903],
            )
        self.assertTrue(run["_superseded_pr_security_gate"])

    def test_orderbook_watchdog_separates_scheduled_heartbeat_from_recovery_history(self):
        from urllib.parse import parse_qs

        heartbeat_query, recovery_query = build_orderbook_archive_run_queries()

        self.assertEqual(
            parse_qs(heartbeat_query),
            {"event": ["schedule"], "branch": ["main"], "per_page": ["20"]},
        )
        self.assertEqual(
            parse_qs(recovery_query),
            {"branch": ["main"], "per_page": ["20"]},
        )
        self.assertNotIn("event", parse_qs(recovery_query))

    def test_push_and_manual_completions_trigger_health_scan_but_not_schedule_heartbeat(self):
        now = datetime(2026, 12, 31, 17, 10, tzinfo=timezone.utc)
        for event in ("push", "workflow_dispatch"):
            payload = {"workflow_run": {
                "name": "FANDOGH ULTIMATE AI",
                "event": event,
                "head_branch": "main",
                "status": "completed",
                "conclusion": "success",
                "created_at": "2026-12-31T17:00:00Z",
            }}
            self.assertFalse(should_ignore_workflow_run_event(payload))
            incident = evaluate_event(
                "schedule", {}, [payload["workflow_run"]], now
            )
            self.assertEqual(incident["kind"], "missing_schedule")

    def test_watchdog_ignores_unrelated_or_non_main_workflow_completions(self):
        self.assertTrue(should_ignore_workflow_run_event({}))
        self.assertTrue(should_ignore_workflow_run_event({"workflow_run": {
            "name": "Unrelated workflow", "event": "push", "head_branch": "main",
        }}))
        self.assertTrue(should_ignore_workflow_run_event({"workflow_run": {
            "name": "Toobit Perpetual Order Book Archive",
            "event": "schedule", "head_branch": "feature/test",
        }}))

    def test_watchdog_schedule_is_staggered_from_archive_collectors(self):
        workflow = (
            __import__("pathlib").Path(__file__).resolve().parents[1]
            / ".github" / "workflows" / "execution-watchdog.yml"
        ).read_text(encoding="utf-8")
        self.assertIn('cron: "4-59/5 * * * *"', workflow)
        self.assertNotIn('cron: "*/5 * * * *"', workflow)

    def test_watchdog_redacts_structured_and_multiline_secrets(self):
        values = [
            '"password": "two words secret"',
            "access_token=" + "abc" + ".def" + ".ghi",
            "AKIA" + "ABCDEFGHIJKLMNOP",
            "xox" + "b-" + "123456789012" + "-" + "abcdefghijklmnop",
            "eyJ" + "abcdefghijk" + "." + "abcdefghijk" + "." + "abcdefghijk",
            "-----BEGIN RSA " + "PRIVATE KEY-----\nprivate-material\n-----END RSA " + "PRIVATE KEY-----",
        ]
        excerpt = redact_log_excerpt(" ".join(values))
        for secret in ("two words secret", "abc.def.ghi", "AKIA" + "ABCDEFGHIJKLMNOP",
                       "eyJabcdefghijk.abcdefghijk.abcdefghijk", "private-material"):
            self.assertNotIn(secret, excerpt)
        self.assertNotIn("xox" + "b-" + "123456789012" + "-" + "abcdefghijklmnop", excerpt)

    def test_watchdog_log_extraction_enforces_aggregate_cap(self):
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
            for index in range(40):
                archive.writestr(f"{index}_Run_tests.txt", ("evidence-" * 6000).encode())
        response = io.BytesIO(buffer.getvalue())
        jobs = [{"id": index + 1, "name": "failed", "conclusion": "failure",
                 "steps": [{"name": "Run tests", "conclusion": "failure"}]}
                for index in range(20)]
        from unittest.mock import patch
        with patch("execution_watchdog.urlopen", return_value=response) as mocked:
            excerpt = fetch_failed_job_log_excerpt("owner/repo", jobs, "token")
        self.assertLessEqual(len(excerpt.encode("utf-8")), MAX_TOTAL_LOG_BYTES)
        self.assertLessEqual(mocked.call_count, 20)

    def test_watchdog_corrupt_compressed_log_data_fails_closed(self):
        from unittest.mock import patch
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w") as archive:
            archive.writestr("0_Run_tests.txt", "test")
        with patch("execution_watchdog.urlopen", return_value=io.BytesIO(buffer.getvalue())), \
             patch("execution_watchdog.zipfile.ZipFile", side_effect=zlib.error("bad deflate stream")):
            excerpt = fetch_failed_job_log_excerpt(
                "owner/repo", [{"id": 11, "conclusion": "failure",
                 "steps": [{"name": "Run tests", "conclusion": "failure"}]}], "token"
            )
        self.assertEqual(excerpt, "")

    def test_watchdog_timed_out_job_includes_cancelled_step_log(self):
        archive_buffer = io.BytesIO()
        with zipfile.ZipFile(archive_buffer, "w", zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("0_Run_tests.txt", "Process exceeded time limit")
        jobs = [{
            "id": 812, "name": "tests", "conclusion": "timed_out",
            "steps": [{"name": "Run tests", "conclusion": "cancelled"}],
        }]
        with patch("execution_watchdog.urlopen",
                   return_value=io.BytesIO(archive_buffer.getvalue())):
            excerpt = fetch_failed_job_log_excerpt("owner/repo", jobs, "token")
        self.assertIn("Process exceeded time limit", excerpt)

    def test_watchdog_log_extraction_ignores_successful_step_logs(self):
        archive_buffer = io.BytesIO()
        with zipfile.ZipFile(archive_buffer, "w", zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("0_Set_up_job.txt", "HTTP 429 rate limit")
            archive.writestr("1_Run_tests.txt", "AssertionError: expected value")
        jobs = [{
            "id": 701, "name": "tests", "conclusion": "failure",
            "steps": [
                {"name": "Set up job", "conclusion": "success"},
                {"name": "Run tests", "conclusion": "failure"},
            ],
        }]
        with patch("execution_watchdog.urlopen",
                   return_value=io.BytesIO(archive_buffer.getvalue())):
            excerpt = fetch_failed_job_log_excerpt("owner/repo", jobs, "token")
        self.assertIn("AssertionError", excerpt)
        self.assertNotIn("HTTP 429", excerpt)

    def test_watchdog_log_request_budget_counts_failed_download_attempts(self):
        jobs = [{
            "id": index + 1, "name": "failed", "conclusion": "failure",
            "steps": [{"name": "Run tests", "conclusion": "failure"}],
        } for index in range(30)]
        with patch("execution_watchdog.urlopen",
                   side_effect=OSError("unavailable")) as mocked:
            excerpt = fetch_failed_job_log_excerpt("owner/repo", jobs, "token")
        self.assertEqual(excerpt, "")
        self.assertEqual(mocked.call_count, 20)

    def test_watchdog_log_output_byte_cap_survives_invalid_utf8_expansion(self):
        archive_buffer = io.BytesIO()
        with zipfile.ZipFile(archive_buffer, "w", zipfile.ZIP_DEFLATED) as archive:
            for index in range(10):
                archive.writestr(f"{index}_Run_tests.txt", bytes([255]) * 32_000)
        jobs = [{
            "id": 801, "name": "tests", "conclusion": "failure",
            "steps": [{"name": "Run tests", "conclusion": "failure"}],
        }]
        with patch("execution_watchdog.urlopen",
                   return_value=io.BytesIO(archive_buffer.getvalue())):
            excerpt = fetch_failed_job_log_excerpt("owner/repo", jobs, "token")
        self.assertLessEqual(len(excerpt.encode("utf-8")), MAX_TOTAL_LOG_BYTES)

    def test_watchdog_total_compressed_log_download_budget_is_enforced(self):
        jobs = [{
            "id": index + 1, "name": "failed", "conclusion": "failure",
            "steps": [{"name": "Run tests", "conclusion": "failure"}],
        } for index in range(10)]
        with patch("execution_watchdog.MAX_LOG_ARCHIVE_BYTES", 100):
            with patch("execution_watchdog.MAX_TOTAL_LOG_ARCHIVE_BYTES", 250):
                with patch("execution_watchdog.urlopen",
                           side_effect=lambda *args, **kwargs: io.BytesIO(b"x" * 100)) as mocked:
                    fetch_failed_job_log_excerpt("owner/repo", jobs, "token")
        self.assertEqual(mocked.call_count, 3)

    def test_watchdog_log_extraction_rejects_oversized_archive(self):
        from unittest.mock import patch
        response = io.BytesIO(b"x" * (MAX_LOG_ARCHIVE_BYTES + 1))
        with patch("execution_watchdog.urlopen", return_value=response) as mocked:
            excerpt = fetch_failed_job_log_excerpt(
                "owner/repo", [{"id": 10, "conclusion": "failure",
                 "steps": [{"name": "Run tests", "conclusion": "failure"}]}], "token"
            )
        self.assertEqual(excerpt, "")
        self.assertEqual(mocked.call_count, 1)

    def test_repair_evidence_envelope_requires_a_completed_failed_run(self):
        incident = {"kind": "workflow_failure", "run_id": 41, "conclusion": "failure", "detail": "test failure"}
        run = {"id": 41, "name": "FANDOGH ULTIMATE AI", "status": "completed", "conclusion": "failure"}
        envelope = build_repair_evidence_envelope(incident, run, [{"name": "tests", "steps": [{"name": "Run tests", "conclusion": "failure"}]}], "HTTP 429 rate limit")
        self.assertEqual(envelope["schema_version"], 1)
        self.assertEqual(envelope["run"]["id"], 41)
        self.assertEqual(envelope["jobs"][0]["steps"][0]["name"], "Run tests")
        self.assertEqual(envelope["log_excerpt"], "HTTP 429 rate limit")
        self.assertEqual(redact_log_excerpt("token=super-secret-value"), "token=[REDACTED]")
        self.assertEqual(redact_log_excerpt("Authorization: Bearer ghp_123456789012345678901234567890"), "Authorization: Bearer [REDACTED]")
        successful = dict(run, conclusion="success")
        self.assertIsNone(build_repair_evidence_envelope(incident, successful, []))

    def test_repair_evidence_envelope_rejects_malformed_inputs_and_mismatched_ids(self):
        run = {"id": 45, "status": "completed", "conclusion": "failure"}
        incident = {"kind": "workflow_failure", "run_id": 45}
        self.assertIsNone(build_repair_evidence_envelope(incident, dict(run, id=True)))
        self.assertIsNone(build_repair_evidence_envelope(
            {"kind": "workflow_failure", "run_id": 46}, run
        ))
        self.assertIsNone(build_repair_evidence_envelope(incident, run, jobs=42))
        envelope = build_repair_evidence_envelope(
            incident, run, jobs=[{"name": "job", "steps": "malformed"}]
        )
        self.assertEqual(envelope["jobs"][0]["steps"], [])

    def test_repair_evidence_envelope_stays_within_loader_size_limits(self):
        incident = {"kind": "workflow_failure", "run_id": 43, "conclusion": "failure"}
        run = {"id": 43, "status": "completed", "conclusion": "failure"}
        jobs = [
            {"name": "J" * 300, "steps": [
                {"name": "S" * 300, "status": "completed", "conclusion": "failure"}
                for _ in range(12)
            ]}
            for _ in range(25)
        ]
        envelope = build_repair_evidence_envelope(incident, run, jobs, "x" * 50_000)
        self.assertEqual(len(envelope["jobs"]), 20)
        self.assertEqual(len(envelope["jobs"][0]["steps"]), 10)
        self.assertLess(len(json.dumps(envelope).encode("utf-8")), 100_000)

    def test_repair_evidence_writer_only_publishes_run_backed_incidents(self):
        incident = {"kind": "workflow_failure", "run_id": 42, "conclusion": "failure", "detail": "failed"}
        run = {"id": 42, "name": "archive", "status": "completed", "conclusion": "failure"}
        with tempfile.TemporaryDirectory() as directory:
            path = os.path.join(directory, "sentinel-incident.json")
            self.assertTrue(write_repair_evidence_envelope([incident], [run], path))
            with open(path, encoding="utf-8") as handle:
                envelope = json.load(handle)
            self.assertEqual(envelope["run"]["id"], 42)
            self.assertFalse(write_repair_evidence_envelope([incident], [dict(run, conclusion="success")], path))

    def setUp(self):
        self.now = datetime(2026, 12, 28, 16, 0, tzinfo=timezone.utc)

    def test_watchdog_normalizes_malformed_actions_api_payloads(self):
        self.assertEqual(_workflow_runs(None), [])
        self.assertEqual(_workflow_runs({"workflow_runs": "bad"}), [])
        self.assertEqual(
            _workflow_runs({"workflow_runs": [None, "bad", {"id": 1}]}),
            [{"id": 1}],
        )
        self.assertEqual(scheduled_runs_with_event(None, "schedule", None), [])
        self.assertIsNone(evaluate_event("workflow_run", None, None, self.now))
        self.assertEqual(
            evaluate_archive_health([None], self.now)["kind"],
            "archive_missing_schedule",
        )
        self.assertTrue(should_dispatch_archive_recovery([None], self.now))

    def test_find_open_alert_fails_closed_on_malformed_issue_payload(self):
        with patch("execution_watchdog.api_request", return_value={"unexpected": "shape"}):
            self.assertIsNone(find_open_alert("owner/repo", "token"))

    def test_archive_retry_rejects_boolean_attempt_and_invalid_run_ids(self):
        run = {
            "name": "Toobit Low-Timeframe Candle Archive",
            "event": "schedule", "head_branch": "main",
            "status": "completed", "conclusion": "failure",
            "run_attempt": True, "id": 123,
            "created_at": (self.now - timedelta(minutes=1)).isoformat(),
        }
        self.assertFalse(eligible_archive_retry(run, self.now))
        valid_attempt = dict(run, run_attempt=1)
        self.assertFalse(eligible_archive_retry(dict(valid_attempt, id=True), self.now))

    def test_telegram_delivery_marker_handles_non_string_body(self):
        self.assertFalse(telegram_alert_delivered(42))
        self.assertFalse(telegram_alert_delivered({"body": "marker"}))

    def test_paper_recovery_dispatches_only_for_confirmed_stale_schedule(self):
        old = (self.now - timedelta(minutes=26)).isoformat()
        incident = {"kind": "stale_schedule", "run_id": 301}
        runs = [{
            "name": "FANDOGH ULTIMATE AI", "event": "schedule",
            "head_branch": "main", "status": "completed", "conclusion": "success",
            "created_at": old, "id": 301,
        }]
        self.assertTrue(should_dispatch_paper_recovery(incident, runs, self.now))

    def test_paper_recovery_never_dispatches_for_failures_or_non_stale_incidents(self):
        incident = {"kind": "failed_run", "run_id": 302}
        runs = [{"name": "FANDOGH ULTIMATE AI", "event": "schedule",
                 "head_branch": "main", "status": "completed", "conclusion": "failure",
                 "created_at": (self.now - timedelta(minutes=30)).isoformat(), "id": 302}]
        self.assertFalse(should_dispatch_paper_recovery(incident, runs, self.now))
        self.assertFalse(should_dispatch_paper_recovery(
            {"kind": "stalled_run", "run_id": 302}, runs, self.now
        ))

    def test_paper_recovery_requires_latest_scheduled_run_to_be_successful(self):
        incident = {"kind": "stale_schedule", "run_id": 309}
        failed = [{
            "name": "FANDOGH ULTIMATE AI", "event": "schedule", "head_branch": "main",
            "status": "completed", "conclusion": "failure",
            "created_at": (self.now - timedelta(minutes=30)).isoformat(), "id": 309,
        }]
        unknown = [dict(failed[0], conclusion=None)]
        self.assertFalse(should_dispatch_paper_recovery(incident, failed, self.now))
        self.assertFalse(should_dispatch_paper_recovery(incident, unknown, self.now))

    def test_paper_recovery_suppresses_when_any_run_is_active(self):
        incident = {"kind": "stale_schedule", "run_id": 303}
        old = (self.now - timedelta(minutes=30)).isoformat()
        runs = [
            {"name": "FANDOGH ULTIMATE AI", "event": "schedule", "head_branch": "main",
             "status": "completed", "conclusion": "success", "created_at": old, "id": 303},
            {"name": "FANDOGH ULTIMATE AI", "event": "workflow_dispatch", "head_branch": "main",
             "status": "in_progress", "created_at": (self.now - timedelta(minutes=1)).isoformat(), "id": 304},
        ]
        self.assertFalse(should_dispatch_paper_recovery(incident, runs, self.now))

    def test_paper_recovery_cooldown_prevents_duplicate_dispatches(self):
        incident = {"kind": "stale_schedule", "run_id": 305}
        old = (self.now - timedelta(minutes=45)).isoformat()
        runs = [
            {"name": "FANDOGH ULTIMATE AI", "event": "schedule", "head_branch": "main",
             "status": "completed", "conclusion": "success", "created_at": old, "id": 305},
            {"name": "FANDOGH ULTIMATE AI", "event": "workflow_dispatch", "head_branch": "main",
             "status": "completed", "conclusion": "success",
             "created_at": (self.now - timedelta(minutes=5)).isoformat(), "id": 306},
        ]
        self.assertFalse(should_dispatch_paper_recovery(incident, runs, self.now))

    def test_paper_recovery_requires_incident_to_match_latest_scheduled_run(self):
        incident = {"kind": "stale_schedule", "run_id": 307}
        runs = [
            {"name": "FANDOGH ULTIMATE AI", "event": "schedule", "head_branch": "main",
             "status": "completed", "conclusion": "success",
             "created_at": (self.now - timedelta(minutes=30)).isoformat(), "id": 307},
            {"name": "FANDOGH ULTIMATE AI", "event": "schedule", "head_branch": "main",
             "status": "completed", "conclusion": "success",
             "created_at": (self.now - timedelta(minutes=2)).isoformat(), "id": 308},
        ]
        self.assertFalse(should_dispatch_paper_recovery(incident, runs, self.now))

    def test_recent_successful_scheduled_run_is_healthy(self):
        runs = [{
            "name": "FANDOGH ULTIMATE AI", "event": "schedule",
            "head_branch": "main", "status": "completed", "conclusion": "success",
            "created_at": (self.now - timedelta(minutes=5)).isoformat(), "id": 123,
        }]
        self.assertIsNone(evaluate_event("schedule", {}, runs, self.now))

    def test_stale_scheduled_run_creates_incident(self):
        runs = [{
            "name": "FANDOGH ULTIMATE AI", "event": "schedule",
            "head_branch": "main", "status": "completed", "conclusion": "success",
            "created_at": (self.now - timedelta(minutes=26)).isoformat(),
            "id": 124, "html_url": "https://github.com/example/run/124",
        }]
        incident = evaluate_event("schedule", {}, runs, self.now)
        self.assertEqual(incident["kind"], "stale_schedule")
        self.assertEqual(incident["run_id"], 124)

    def test_recent_failed_scheduled_run_creates_incident(self):
        runs = [{
            "name": "FANDOGH ULTIMATE AI", "event": "schedule",
            "head_branch": "main", "status": "completed", "conclusion": "failure",
            "created_at": (self.now - timedelta(minutes=2)).isoformat(), "id": 125,
        }]
        incident = evaluate_event("schedule", {}, runs, self.now)
        self.assertEqual(incident["kind"], "failed_run")
        self.assertEqual(incident["conclusion"], "failure")

    def test_active_primary_run_is_not_misreported_as_missing_schedule(self):
        for status in ("queued", "in_progress"):
            with self.subTest(status=status):
                runs = [{
                    "name": "FANDOGH ULTIMATE AI", "event": "schedule",
                    "head_branch": "main", "status": status, "conclusion": None,
                    "created_at": (self.now - timedelta(minutes=8)).isoformat(), "id": 140,
                }]
                self.assertIsNone(evaluate_event("schedule", {}, runs, self.now))

    def test_primary_run_stuck_in_queue_or_execution_gets_specific_incident(self):
        for status in ("queued", "in_progress"):
            with self.subTest(status=status):
                runs = [{
                    "name": "FANDOGH ULTIMATE AI", "event": "schedule",
                    "head_branch": "main", "status": status, "conclusion": None,
                    "created_at": (self.now - timedelta(minutes=25)).isoformat(), "id": 141,
                }]
                incident = evaluate_event("schedule", {}, runs, self.now)
                self.assertEqual(incident["kind"], "stalled_run")
                self.assertIn("۲۰ دقیقه", incident["detail"])

    def test_unrelated_and_manual_runs_are_ignored(self):
        runs = [
            {"name": "FANDOGH ULTIMATE AI", "event": "workflow_dispatch",
             "created_at": (self.now - timedelta(hours=2)).isoformat()},
            {"name": "Toobit Candle Archive", "event": "schedule",
             "created_at": (self.now - timedelta(hours=2)).isoformat()},
        ]
        self.assertEqual(
            evaluate_event("schedule", {}, runs, self.now)["kind"], "missing_schedule"
        )

    def test_cancelled_primary_workflow_event_is_not_an_incident(self):
        payload = {"workflow_run": {
            "name": "FANDOGH ULTIMATE AI", "event": "schedule",
            "id": 126, "status": "completed", "head_branch": "main", "conclusion": "cancelled",
            "created_at": "2026-12-28T15:59:00Z",
            "html_url": "https://github.com/example/run/126",
        }}
        self.assertIsNone(evaluate_event("workflow_run", payload, [], self.now))

    def test_cancelled_runs_are_not_actionable_workflow_failures(self):
        self.assertFalse(is_actionable_workflow_failure({
            "status": "completed", "conclusion": "cancelled"
        }))
        self.assertFalse(is_actionable_workflow_failure({
            "status": "completed", "conclusion": "skipped"
        }))
        self.assertTrue(is_actionable_workflow_failure({
            "status": "completed", "conclusion": "failure"
        }))
        self.assertTrue(is_actionable_workflow_failure({
            "status": "completed", "conclusion": "timed_out"
        }))

    def test_successful_primary_scheduled_event_is_quiet(self):
        payload = {"workflow_run": {
            "name": "FANDOGH ULTIMATE AI", "event": "schedule",
            "head_branch": "main", "status": "completed", "conclusion": "success",
            "created_at": "2026-12-28T15:59:00Z",
        }}
        self.assertIsNone(evaluate_event("workflow_run", payload, [payload["workflow_run"]], self.now))

    def test_manual_primary_workflow_event_is_ignored(self):
        payload = {"workflow_run": {
            "name": "FANDOGH ULTIMATE AI", "event": "workflow_dispatch",
            "conclusion": "failure",
        }}
        self.assertIsNone(evaluate_event("workflow_run", payload, [], self.now))

    def test_late_success_event_cannot_hide_a_newer_failed_run(self):
        event_payload = {"workflow_run": {
            "name": "FANDOGH ULTIMATE AI", "event": "schedule", "head_branch": "main",
            "id": 128, "status": "completed", "conclusion": "success",
            "created_at": "2026-12-28T15:58:00Z",
        }}
        api_runs = [{
            "name": "FANDOGH ULTIMATE AI", "event": "schedule", "head_branch": "main",
            "id": 129, "status": "completed", "conclusion": "failure",
            "created_at": "2026-12-28T15:59:00Z",
        }]
        merged = scheduled_runs_with_event(api_runs, "workflow_run", event_payload)
        incident = evaluate_event("schedule", {}, merged, self.now)
        self.assertEqual(incident["run_id"], 129)
        self.assertEqual(incident["kind"], "failed_run")

    def test_late_failure_event_cannot_reopen_after_newer_success(self):
        event_payload = {"workflow_run": {
            "name": "FANDOGH ULTIMATE AI", "event": "schedule", "head_branch": "main",
            "id": 130, "status": "completed", "conclusion": "failure",
            "created_at": "2026-12-28T15:58:00Z",
        }}
        api_runs = [{
            "name": "FANDOGH ULTIMATE AI", "event": "schedule", "head_branch": "main",
            "id": 131, "status": "completed", "conclusion": "success",
            "created_at": "2026-12-28T15:59:00Z",
        }]
        merged = scheduled_runs_with_event(api_runs, "workflow_run", event_payload)
        self.assertIsNone(evaluate_event("schedule", {}, merged, self.now))


    def test_scheduled_archive_heartbeat_detects_stale_primary_scan(self):
        payload = {"workflow_run": {
            "name": "Toobit Low-Timeframe Candle Archive",
            "event": "schedule",
            "head_branch": "main",
            "id": 222,
            "status": "completed",
            "conclusion": "success",
            "created_at": "2026-12-28T15:59:00Z",
        }}
        primary_runs = [{
            "name": "FANDOGH ULTIMATE AI", "event": "schedule",
            "head_branch": "main", "status": "completed", "conclusion": "success",
            "created_at": "2026-12-28T15:20:00Z", "id": 223,
        }]
        incident = evaluate_event("workflow_run", payload, primary_runs, self.now)
        self.assertEqual(incident["kind"], "stale_schedule")
        self.assertEqual(incident["run_id"], 223)

    def test_manual_archive_heartbeat_is_ignored(self):
        payload = {"workflow_run": {
            "name": "Toobit Perpetual Order Book Archive",
            "event": "workflow_dispatch",
            "head_branch": "main",
            "conclusion": "failure",
        }}
        self.assertIsNone(evaluate_event("workflow_run", payload, [], self.now))

    def test_unrelated_scheduled_workflow_is_ignored(self):
        payload = {"workflow_run": {
            "name": "Unrelated Workflow",
            "event": "schedule",
            "head_branch": "main",
            "conclusion": "failure",
        }}
        self.assertIsNone(evaluate_event("workflow_run", payload, [], self.now))

    def test_failed_telegram_delivery_remains_retryable(self):
        self.assertFalse(telegram_alert_delivered("incident created", "stale_schedule"))
        legacy = "incident created\\n- Type: stale_schedule\\n" + TELEGRAM_DELIVERY_MARKER
        self.assertTrue(telegram_alert_delivered(legacy, "stale_schedule"))
        self.assertFalse(telegram_alert_delivered(legacy, "archive_stale_schedule"))
        typed = "incident created\\n<!-- fandogh-telegram-alert-delivered:archive_stale_schedule -->"
        self.assertTrue(telegram_alert_delivered(typed, "archive_stale_schedule"))

    def test_incident_body_is_read_only_and_contains_run_details(self):
        body = issue_body({
            "kind": "stale_schedule", "created_at": "2026-12-28T15:30:00Z",
            "conclusion": "success", "run_id": 127, "detail": "stale",
            "url": "https://github.com/example/run/127",
        })
        self.assertIn("127", body)
        self.assertIn("Read-only", body)
        self.assertIn("does not dispatch", body)

    def test_recent_scheduled_archive_run_is_healthy(self):
        runs = [{"name": "Toobit Low-Timeframe Candle Archive", "event": "schedule", "head_branch": "main", "status": "completed", "conclusion": "success", "created_at": (self.now - timedelta(minutes=20)).isoformat(), "id": 301}]
        self.assertIsNone(evaluate_archive_health(runs, self.now))

    def test_stale_scheduled_archive_run_creates_incident(self):
        runs = [{"name": "Toobit Low-Timeframe Candle Archive", "event": "schedule", "head_branch": "main", "status": "completed", "conclusion": "success", "created_at": (self.now - timedelta(minutes=36)).isoformat(), "id": 302}]
        incident = evaluate_archive_health(runs, self.now)
        self.assertEqual(incident["kind"], "archive_stale_schedule")
        self.assertEqual(incident["run_id"], 302)

    def test_stale_low_timeframe_archive_dispatches_bounded_recovery(self):
        runs = [{
            "name": "Toobit Low-Timeframe Candle Archive", "event": "schedule",
            "head_branch": "main", "status": "completed", "conclusion": "success",
            "created_at": (self.now - timedelta(minutes=36)).isoformat(), "id": 304,
        }]
        self.assertTrue(should_dispatch_archive_recovery(runs, self.now))

    def test_recent_manual_archive_success_suppresses_duplicate_recovery(self):
        runs = [{
            "name": "Toobit Low-Timeframe Candle Archive", "event": "workflow_dispatch",
            "head_branch": "main", "status": "completed", "conclusion": "success",
            "created_at": (self.now - timedelta(minutes=3)).isoformat(), "id": 305,
        }]
        self.assertFalse(should_dispatch_archive_recovery(runs, self.now))

    def test_active_archive_recovery_prevents_overlap(self):
        runs = [{
            "name": "Toobit Low-Timeframe Candle Archive", "event": "workflow_dispatch",
            "head_branch": "main", "status": "in_progress",
            "created_at": (self.now - timedelta(minutes=2)).isoformat(), "id": 306,
        }]
        self.assertFalse(should_dispatch_archive_recovery(runs, self.now))

    def test_failed_archive_recovery_respects_cooldown(self):
        runs = [{
            "name": "Toobit Low-Timeframe Candle Archive", "event": "workflow_dispatch",
            "head_branch": "main", "status": "completed", "conclusion": "failure",
            "created_at": (self.now - timedelta(minutes=3)).isoformat(), "id": 307,
        }]
        self.assertFalse(should_dispatch_archive_recovery(runs, self.now))
        runs[0]["created_at"] = (self.now - timedelta(minutes=11)).isoformat()
        self.assertTrue(should_dispatch_archive_recovery(runs, self.now))

    def test_non_main_archive_runs_do_not_override_recent_main_success(self):
        runs = [
            {
                "name": "Toobit Low-Timeframe Candle Archive", "event": "schedule",
                "head_branch": "main", "status": "completed", "conclusion": "success",
                "created_at": (self.now - timedelta(minutes=2)).isoformat(), "id": 309,
            },
            {
                "name": "Toobit Low-Timeframe Candle Archive", "event": "schedule",
                "head_branch": "feature/test", "status": "completed", "conclusion": "failure",
                "created_at": (self.now - timedelta(hours=2)).isoformat(), "id": 308,
            },
        ]
        self.assertFalse(should_dispatch_archive_recovery(runs, self.now))

    def test_failed_scheduled_archive_run_creates_incident_immediately(self):
        runs = [{"name": "Toobit Low-Timeframe Candle Archive", "event": "schedule", "head_branch": "main", "status": "completed", "conclusion": "failure", "created_at": (self.now - timedelta(minutes=2)).isoformat(), "id": 303}]
        incident = evaluate_archive_health(runs, self.now)
        self.assertEqual(incident["kind"], "archive_failed_run")

    def test_missing_scheduled_archive_run_creates_incident(self):
        self.assertEqual(evaluate_archive_health([], self.now)["kind"], "archive_missing_schedule")

    def test_recent_manual_candle_recovery_does_not_hide_stale_schedule(self):
        runs = [
            {"name": "Toobit Low-Timeframe Candle Archive", "event": "schedule",
             "head_branch": "main", "status": "completed", "conclusion": "success",
             "created_at": (self.now - timedelta(minutes=80)).isoformat(), "id": 701},
            {"name": "Toobit Low-Timeframe Candle Archive", "event": "workflow_dispatch",
             "head_branch": "main", "status": "completed", "conclusion": "success",
             "created_at": (self.now - timedelta(minutes=2)).isoformat(), "id": 702},
            {"name": "Toobit Low-Timeframe Candle Archive", "event": "push",
             "head_branch": "main", "status": "completed", "conclusion": "success",
             "created_at": self.now.isoformat(), "id": 703},
        ]
        incident = evaluate_archive_health(runs, self.now)
        self.assertEqual(incident["kind"], "archive_stale_schedule")
        self.assertEqual(incident["run_id"], 701)

    def test_failed_manual_candle_recovery_does_not_fabricate_schedule_failure(self):
        runs = [{
            "name": "Toobit Low-Timeframe Candle Archive", "event": "workflow_dispatch",
            "head_branch": "main", "status": "completed", "conclusion": "failure",
            "created_at": (self.now - timedelta(minutes=2)).isoformat(), "id": 704,
        }]
        incident = evaluate_archive_health(runs, self.now)
        self.assertEqual(incident["kind"], "archive_missing_schedule")
        self.assertFalse(should_dispatch_archive_recovery(runs, self.now))

    def test_non_main_manual_candle_recovery_is_ignored(self):
        runs = [{
            "name": "Toobit Low-Timeframe Candle Archive", "event": "workflow_dispatch",
            "head_branch": "feature/test", "status": "completed", "conclusion": "success",
            "created_at": self.now.isoformat(), "id": 705,
        }]
        incident = evaluate_archive_health(runs, self.now)
        self.assertEqual(incident["kind"], "archive_missing_schedule")

    def test_archive_run_on_non_main_branch_is_ignored(self):
        runs = [{"name": "Toobit Low-Timeframe Candle Archive", "event": "schedule", "head_branch": "feature/test", "status": "completed", "conclusion": "success", "created_at": self.now.isoformat()}]
        self.assertEqual(evaluate_archive_health(runs, self.now)["kind"], "archive_missing_schedule")

    def test_recent_orderbook_archive_run_is_healthy(self):
        runs = [{
            "name": "Toobit Perpetual Order Book Archive", "event": "schedule",
            "head_branch": "main", "status": "completed", "conclusion": "success",
            "created_at": (self.now - timedelta(minutes=5)).isoformat(), "id": 401,
        }]
        self.assertIsNone(evaluate_orderbook_archive_health(runs, self.now))

    def test_stale_orderbook_archive_run_creates_incident(self):
        runs = [{
            "name": "Toobit Perpetual Order Book Archive", "event": "schedule",
            "head_branch": "main", "status": "completed", "conclusion": "success",
            "created_at": (self.now - timedelta(minutes=21)).isoformat(), "id": 402,
        }]
        incident = evaluate_orderbook_archive_health(runs, self.now)
        self.assertEqual(incident["kind"], "orderbook_stale_schedule")
        self.assertEqual(incident["run_id"], 402)

    def test_failed_orderbook_archive_run_creates_incident_immediately(self):
        runs = [{
            "name": "Toobit Perpetual Order Book Archive", "event": "schedule",
            "head_branch": "main", "status": "completed", "conclusion": "failure",
            "created_at": (self.now - timedelta(minutes=1)).isoformat(), "id": 403,
        }]
        incident = evaluate_orderbook_archive_health(runs, self.now)
        self.assertEqual(incident["kind"], "orderbook_failed_run")

    def test_missing_orderbook_archive_schedule_creates_incident(self):
        incident = evaluate_orderbook_archive_health([], self.now)
        self.assertEqual(incident["kind"], "orderbook_missing_schedule")

    def test_manual_orderbook_recovery_does_not_count_as_scheduled_heartbeat(self):
        runs = [{
            "name": "Toobit Perpetual Order Book Archive",
            "event": "workflow_dispatch", "head_branch": "main",
            "status": "completed", "conclusion": "success",
            "created_at": (self.now - timedelta(minutes=3)).isoformat(),
        }]
        self.assertEqual(evaluate_orderbook_archive_health(runs, self.now)["kind"], "orderbook_missing_schedule")
        self.assertFalse(should_dispatch_orderbook_recovery(runs, self.now))

    def test_recent_manual_recovery_does_not_hide_stale_orderbook_schedule(self):
        runs = [
            {
                "name": "Toobit Perpetual Order Book Archive",
                "event": "workflow_dispatch", "head_branch": "main",
                "status": "completed", "conclusion": "success",
                "created_at": (self.now - timedelta(minutes=3)).isoformat(),
            },
            {
                "name": "Toobit Perpetual Order Book Archive", "event": "schedule",
                "head_branch": "main", "status": "completed", "conclusion": "success",
                "created_at": (self.now - timedelta(minutes=25)).isoformat(),
                "id": 404,
            },
        ]
        incident = evaluate_orderbook_archive_health(runs, self.now)
        self.assertEqual(incident["kind"], "orderbook_stale_schedule")
        self.assertEqual(incident["run_id"], 404)
        self.assertFalse(should_dispatch_orderbook_recovery(runs, self.now))

    def test_orderbook_recovery_dispatches_when_archive_is_stale(self):
        runs = [{
            "name": "Toobit Perpetual Order Book Archive",
            "event": "schedule", "head_branch": "main",
            "status": "completed", "conclusion": "success",
            "created_at": (self.now - timedelta(minutes=25)).isoformat(),
        }]
        self.assertTrue(should_dispatch_orderbook_recovery(runs, self.now))

    def test_orderbook_recovery_does_not_overlap_active_run(self):
        runs = [{
            "name": "Toobit Perpetual Order Book Archive",
            "event": "workflow_dispatch", "head_branch": "main",
            "status": "in_progress", "created_at": (self.now - timedelta(minutes=1)).isoformat(),
        }]
        self.assertFalse(should_dispatch_orderbook_recovery(runs, self.now))

    def test_push_triggered_archive_run_also_prevents_recovery_overlap(self):
        runs = [{
            "name": "Toobit Perpetual Order Book Archive",
            "event": "push", "head_branch": "main",
            "status": "in_progress", "created_at": (self.now - timedelta(minutes=1)).isoformat(),
        }]
        self.assertFalse(should_dispatch_orderbook_recovery(runs, self.now))

    def test_recent_successful_push_archive_run_throttles_recovery_dispatch(self):
        runs = [{
            "name": "Toobit Perpetual Order Book Archive",
            "event": "push", "head_branch": "main",
            "status": "completed", "conclusion": "success",
            "created_at": (self.now - timedelta(minutes=3)).isoformat(),
        }]
        self.assertFalse(should_dispatch_orderbook_recovery(runs, self.now))

    def test_orderbook_recovery_respects_failure_cooldown(self):
        runs = [{
            "name": "Toobit Perpetual Order Book Archive",
            "event": "workflow_dispatch", "head_branch": "main",
            "status": "completed", "conclusion": "failure",
            "created_at": (self.now - timedelta(minutes=2)).isoformat(),
        }]
        self.assertFalse(should_dispatch_orderbook_recovery(runs, self.now))

    def test_orderbook_schedule_alerts_after_eight_minutes(self):
        runs = [{
            "name": "Toobit Perpetual Order Book Archive",
            "event": "schedule", "head_branch": "main",
            "status": "completed", "conclusion": "success",
            "created_at": (self.now - timedelta(minutes=9)).isoformat(),
            "id": 405,
        }]
        incident = evaluate_orderbook_archive_health(runs, self.now)
        self.assertEqual(incident["kind"], "orderbook_stale_schedule")

    def test_orderbook_recovery_waits_for_stale_threshold_after_recent_success(self):
        runs = [{
            "name": "Toobit Perpetual Order Book Archive",
            "event": "workflow_dispatch", "head_branch": "main",
            "status": "completed", "conclusion": "success",
            "created_at": (self.now - timedelta(minutes=7)).isoformat(),
        }]
        # A successful run remains fresh through the 8-minute stale threshold.
        self.assertFalse(should_dispatch_orderbook_recovery(runs, self.now))
        # Once stale, the five-minute recovery cooldown has already elapsed.
        runs[0]["created_at"] = (self.now - timedelta(minutes=9)).isoformat()
        self.assertTrue(should_dispatch_orderbook_recovery(runs, self.now))

    def test_manual_or_non_main_orderbook_runs_do_not_count(self):
        runs = [
            {"name": "Toobit Perpetual Order Book Archive", "event": "workflow_dispatch",
             "head_branch": "feature/test", "created_at": self.now.isoformat()},
            {"name": "Toobit Perpetual Order Book Archive", "event": "schedule",
             "head_branch": "feature/test", "created_at": self.now.isoformat()},
        ]
        self.assertEqual(
            evaluate_orderbook_archive_health(runs, self.now)["kind"],
            "orderbook_missing_schedule",
        )


    def test_scheduled_main_archive_failure_is_eligible_for_one_retry(self):
        for workflow in (
            "Toobit Low-Timeframe Candle Archive",
            "Toobit Perpetual Order Book Archive",
        ):
            run = {
                "name": workflow, "event": "schedule", "head_branch": "main",
                "status": "completed", "conclusion": "failure", "run_attempt": 1,
                "created_at": (self.now - timedelta(minutes=3)).isoformat(),
                "id": 900,
            }
            self.assertTrue(eligible_archive_retry(run, self.now))

    def test_archive_retry_rejects_trading_workflow_and_spot_or_manual_context(self):
        base = {
            "event": "schedule", "head_branch": "main", "status": "completed",
            "conclusion": "failure", "run_attempt": 1,
            "created_at": (self.now - timedelta(minutes=3)).isoformat(), "id": 901,
        }
        trading = dict(base, name="FANDOGH ULTIMATE AI")
        manual = dict(base, name="Toobit Perpetual Order Book Archive", event="workflow_dispatch")
        feature = dict(base, name="Toobit Low-Timeframe Candle Archive", head_branch="feature/test")
        for run in (trading, manual, feature):
            self.assertFalse(eligible_archive_retry(run, self.now))

    def test_archive_retry_is_bounded_by_attempt_and_age(self):
        base = {
            "name": "Toobit Perpetual Order Book Archive", "event": "schedule",
            "head_branch": "main", "status": "completed", "conclusion": "timed_out",
            "created_at": (self.now - timedelta(minutes=3)).isoformat(), "id": 902,
        }
        self.assertFalse(eligible_archive_retry(dict(base, run_attempt=2), self.now))
        self.assertFalse(eligible_archive_retry(dict(
            base, run_attempt=1,
            created_at=(self.now - timedelta(minutes=16)).isoformat()
        ), self.now))
        self.assertFalse(eligible_archive_retry(dict(base, conclusion="action_required", run_attempt=1), self.now))


    def test_sentinel_supervisor_is_connected_to_watchdog_health_report(self):
        runs = [{
            "name": "FANDOGH ULTIMATE AI", "event": "schedule",
            "head_branch": "main", "status": "completed", "conclusion": "success",
            "created_at": self.now.isoformat(), "id": 9001,
            "html_url": "https://github.com/example/run/9001",
        }]
        incidents = [{
            "kind": "failed_run", "run_id": 9002, "severity": "high",
            "detail": "synthetic watchdog incident",
        }]
        report = build_sentinel_health_report(
            runs, incidents, token="test-token", repo="example/repo", now=self.now
        )
        self.assertEqual(report["product"], "FANDOGH SENTINEL X")
        self.assertEqual(report["incident_count"], 1)
        self.assertEqual(report["health"]["counts"]["healthy"], 1)
        self.assertGreater(report["health"]["counts"]["unknown"], 0)
        rendered = sentinel_health_markdown(report)
        self.assertIn("FANDOGH SENTINEL X", rendered)
        self.assertIn("UNKNOWN", rendered)
        self.assertIn("Independent incidents: 1", rendered)
        self.assertFalse(report["autonomous_execution"])
        self.assertFalse(report["paper_state_mutation"])
        self.assertFalse(report["exchange_order_access"])


    def test_telegram_send_retries_transient_connection_reset(self):
        from urllib.error import URLError
        success = io.BytesIO(json.dumps({"ok": True}).encode("utf-8"))
        with patch("execution_watchdog.urlopen",
                   side_effect=[URLError("connection reset"), success]) as mocked, \
             patch("execution_watchdog.time.sleep") as sleep:
            from execution_watchdog import telegram_send
            telegram_send("watchdog test", "test-token", "123")
        self.assertEqual(mocked.call_count, 2)
        sleep.assert_called_once_with(0.5)

    def test_telegram_send_stops_after_bounded_transient_retries(self):
        from urllib.error import URLError
        with patch("execution_watchdog.urlopen",
                   side_effect=URLError("connection reset")) as mocked, \
             patch("execution_watchdog.time.sleep") as sleep:
            from execution_watchdog import telegram_send
            with self.assertRaises(URLError):
                telegram_send("watchdog test", "test-token", "123")
        self.assertEqual(mocked.call_count, 3)
        self.assertEqual(sleep.call_count, 2)


    def test_telegram_send_retries_rate_limit_and_honors_bounded_retry_after(self):
        from urllib.error import HTTPError
        from execution_watchdog import telegram_send
        rate_limited = HTTPError(
            "https://api.telegram.org/test", 429, "Too Many Requests",
            {"Retry-After": "9"}, io.BytesIO(b"{}"),
        )
        success = io.BytesIO(json.dumps({"ok": True}).encode("utf-8"))
        with patch("execution_watchdog.urlopen",
                   side_effect=[rate_limited, success]) as mocked, \
             patch("execution_watchdog.time.sleep") as sleep:
            telegram_send("watchdog test", "test-token", "123")
        self.assertEqual(mocked.call_count, 2)
        sleep.assert_called_once_with(5.0)

    def test_telegram_send_does_not_retry_permanent_http_error(self):
        from urllib.error import HTTPError
        from execution_watchdog import telegram_send
        permanent = HTTPError(
            "https://api.telegram.org/test", 400, "Bad Request",
            {}, io.BytesIO(b"{}"),
        )
        with patch("execution_watchdog.urlopen", side_effect=permanent) as mocked, \
             patch("execution_watchdog.time.sleep") as sleep:
            with self.assertRaises(HTTPError):
                telegram_send("watchdog test", "test-token", "123")
        mocked.assert_called_once()
        sleep.assert_not_called()

if __name__ == "__main__":
    unittest.main()
