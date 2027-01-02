import os
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".github", "scripts"))
from sentinel_report import (
    build_checks,
    build_incidents,
    extract_schedule_cron_from_log_archive,
    fetch_scheduled_signal_cron,
)
from watchdog_supervisor import build_supervisor_report


class SentinelIncidentEvidenceTests(unittest.TestCase):
    def test_hourly_and_four_hour_best_signal_schedules_are_monitored_separately(self):
        from datetime import datetime, timedelta, timezone

        now = datetime(2027, 1, 1, 8, 45, tzinfo=timezone.utc)
        runs = [
            {
                "name": "FANDOGH Best 1H and 4H PAPER Signals",
                "display_title": "FANDOGH Best PAPER Signal | 37 * * * *",
                "head_branch": "main", "event": "schedule",
                "status": "completed", "conclusion": "success",
                "created_at": (now - timedelta(minutes=30)).isoformat(), "id": 101,
            },
            {
                "name": "FANDOGH Best 1H and 4H PAPER Signals",
                "display_title": "FANDOGH Best PAPER Signal | 17 */4 * * *",
                "head_branch": "main", "event": "schedule",
                "status": "completed", "conclusion": "success",
                "created_at": (now - timedelta(hours=4, minutes=30)).isoformat(), "id": 102,
            },
            {
                "name": "FANDOGH Best 1H and 4H PAPER Signals",
                "display_title": "FANDOGH Best PAPER Signal | ",
                "head_branch": "main", "event": "workflow_dispatch",
                "status": "completed", "conclusion": "success",
                "created_at": now.isoformat(), "id": 103,
            },
        ]
        checks = build_checks(runs, now)
        hourly = next(c for c in checks if c["name"] == "FANDOGH Best PAPER Signal 1H")
        four_hour = next(c for c in checks if c["name"] == "FANDOGH Best PAPER Signal 4H")
        self.assertEqual(hourly["status"], "healthy")
        self.assertIn("run_id=101", hourly["detail"])
        self.assertEqual(four_hour["status"], "healthy")
        self.assertIn("run_id=102", four_hour["detail"])

    def test_schedule_identity_uses_cron_extracted_from_run_logs(self):
        from datetime import datetime, timedelta, timezone
        import io
        import zipfile

        now = datetime(2027, 1, 1, 8, 45, tzinfo=timezone.utc)
        payload = io.BytesIO()
        with zipfile.ZipFile(payload, "w", zipfile.ZIP_DEFLATED) as archive:
            archive.writestr(
                "best-paper-signal.txt",
                "2027-01-01T08:37:01Z SCHEDULE_CRON: 37 * * * *\n",
            )
        cron = extract_schedule_cron_from_log_archive(payload.getvalue())
        self.assertEqual(cron, "37 * * * *")

        runs = [{
            "name": "FANDOGH Best 1H and 4H PAPER Signals",
            "display_title": "FANDOGH Best 1H and 4H PAPER Signals",
            "head_branch": "main", "event": "schedule",
            "status": "completed", "conclusion": "success",
            "created_at": (now - timedelta(minutes=8)).isoformat(), "id": 105,
        }]
        checks = build_checks(runs, now, schedule_cron_by_run_id={"105": cron})
        hourly = next(c for c in checks if c["name"] == "FANDOGH Best PAPER Signal 1H")
        four_hour = next(c for c in checks if c["name"] == "FANDOGH Best PAPER Signal 4H")
        self.assertEqual(hourly["status"], "healthy")
        self.assertIn("run_id=105", hourly["detail"])
        self.assertEqual(four_hour["status"], "unknown")

    def test_schedule_log_archive_rejects_oversized_and_unrecognized_content(self):
        import io
        import zipfile

        oversized = b"x" * (10 * 1024 * 1024 + 1)
        self.assertIsNone(extract_schedule_cron_from_log_archive(oversized))

        payload = io.BytesIO()
        with zipfile.ZipFile(payload, "w", zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("untrusted.txt", "SCHEDULE_CRON: 0 * * * *\\n")
        self.assertIsNone(extract_schedule_cron_from_log_archive(payload.getvalue()))

    def test_schedule_log_parser_bounds_total_uncompressed_bytes_and_entry_count(self):
        import io
        import zipfile

        too_many_entries = io.BytesIO()
        with zipfile.ZipFile(too_many_entries, "w", zipfile.ZIP_DEFLATED) as archive:
            for index in range(101):
                archive.writestr(f"{index}.txt", "SCHEDULE_CRON: 37 * * * *\\n")
        self.assertIsNone(
            extract_schedule_cron_from_log_archive(too_many_entries.getvalue())
        )

        oversized_expansion = io.BytesIO()
        with zipfile.ZipFile(oversized_expansion, "w", zipfile.ZIP_DEFLATED) as archive:
            for index in range(5):
                archive.writestr(f"{index}.txt", "x" * (2 * 1024 * 1024))
        self.assertIsNone(
            extract_schedule_cron_from_log_archive(oversized_expansion.getvalue())
        )

    def test_fetch_schedule_cron_reads_only_the_named_paper_job_log(self):
        import io
        import zipfile

        payload = io.BytesIO()
        with zipfile.ZipFile(payload, "w", zipfile.ZIP_DEFLATED) as archive:
            archive.writestr(
                "best-paper-signal.txt",
                "2027-01-01T08:37:01Z   SCHEDULE_CRON: 37 * * * *\\n",
            )

        class FakeResponse:
            def __enter__(self):
                return self

            def __exit__(self, *args):
                return None

            def read(self, limit):
                self.limit = limit
                return payload.getvalue()

        response = FakeResponse()
        with patch(
            "sentinel_report.github_get",
            return_value={"jobs": [
                {"name": "other-job", "id": 1},
                {"name": "best-paper-signal", "id": 456},
            ]},
        ) as api, patch(
            "sentinel_report._open_artifact_download", return_value=response
        ) as download:
            cron = fetch_scheduled_signal_cron("owner/repo", 123, "test-token")

        self.assertEqual(cron, "37 * * * *")
        api.assert_called_once_with(
            "/repos/owner/repo/actions/runs/123/jobs?per_page=100", "test-token"
        )
        request = download.call_args.args[0]
        self.assertEqual(
            request.full_url,
            "https://api.github.com/repos/owner/repo/actions/jobs/456/logs",
        )
        self.assertEqual(request.get_header("Authorization"), "Bearer test-token")
        self.assertEqual(response.limit, 10 * 1024 * 1024 + 1)

    def test_fetch_schedule_cron_returns_unknown_when_expected_job_is_missing(self):
        with patch(
            "sentinel_report.github_get", return_value={"jobs": []}
        ), patch("sentinel_report._open_artifact_download") as download:
            self.assertIsNone(
                fetch_scheduled_signal_cron("owner/repo", 123, "test-token")
            )
        download.assert_not_called()

    def test_unknown_schedule_identity_does_not_guess_from_run_timestamp(self):
        from datetime import datetime, timezone

        now = datetime(2027, 1, 1, 8, 45, tzinfo=timezone.utc)
        runs = [{
            "name": "FANDOGH Best 1H and 4H PAPER Signals",
            "display_title": "FANDOGH Best 1H and 4H PAPER Signals",
            "head_branch": "main", "event": "schedule",
            "status": "completed", "conclusion": "success",
            "created_at": now.isoformat(), "id": 106,
        }]
        checks = build_checks(runs, now)
        for name in ("FANDOGH Best PAPER Signal 1H", "FANDOGH Best PAPER Signal 4H"):
            check = next(c for c in checks if c["name"] == name)
            self.assertEqual(check["status"], "unknown")

    def test_missing_best_signal_schedule_is_unknown_not_hidden_by_manual_run(self):
        from datetime import datetime, timezone

        now = datetime(2027, 1, 1, 8, 45, tzinfo=timezone.utc)
        checks = build_checks([{
            "name": "FANDOGH Best 1H and 4H PAPER Signals",
            "display_title": "FANDOGH Best PAPER Signal | ",
            "head_branch": "main", "event": "workflow_dispatch",
            "status": "completed", "conclusion": "success",
            "created_at": now.isoformat(), "id": 104,
        }], now)
        for name in ("FANDOGH Best PAPER Signal 1H", "FANDOGH Best PAPER Signal 4H"):
            check = next(c for c in checks if c["name"] == name)
            self.assertEqual(check["status"], "unknown")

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
