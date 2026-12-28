import os
import sys
import unittest
from datetime import datetime, timedelta, timezone

sys.path.insert(
    0, os.path.join(os.path.dirname(__file__), "..", ".github", "scripts")
)
from execution_watchdog import (
    evaluate_event,
    evaluate_archive_health,
    evaluate_orderbook_archive_health,
    should_dispatch_orderbook_archive,
    issue_body,
    scheduled_runs_with_event,
    telegram_alert_delivered,
    TELEGRAM_DELIVERY_MARKER,
)


class ExecutionWatchdogTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 12, 28, 16, 0, tzinfo=timezone.utc)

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

    def test_failed_primary_workflow_event_creates_incident(self):
        payload = {"workflow_run": {
            "name": "FANDOGH ULTIMATE AI", "event": "schedule",
            "id": 126, "status": "completed", "head_branch": "main", "conclusion": "cancelled",
            "created_at": "2026-12-28T15:59:00Z",
            "html_url": "https://github.com/example/run/126",
        }}
        incident = evaluate_event("workflow_run", payload, [], self.now)
        self.assertEqual(incident["kind"], "failed_run")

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

    def test_failed_scheduled_archive_run_creates_incident_immediately(self):
        runs = [{"name": "Toobit Low-Timeframe Candle Archive", "event": "schedule", "head_branch": "main", "status": "completed", "conclusion": "failure", "created_at": (self.now - timedelta(minutes=2)).isoformat(), "id": 303}]
        incident = evaluate_archive_health(runs, self.now)
        self.assertEqual(incident["kind"], "archive_failed_run")

    def test_missing_scheduled_archive_run_creates_incident(self):
        self.assertEqual(evaluate_archive_health([], self.now)["kind"], "archive_missing_schedule")

    def test_manual_and_push_archive_runs_do_not_count_as_schedule(self):
        runs = [{"name": "Toobit Low-Timeframe Candle Archive", "event": "workflow_dispatch", "head_branch": "main", "created_at": self.now.isoformat()}, {"name": "Toobit Low-Timeframe Candle Archive", "event": "push", "head_branch": "main", "created_at": self.now.isoformat()}]
        self.assertEqual(evaluate_archive_health(runs, self.now)["kind"], "archive_missing_schedule")

    def test_archive_run_on_non_main_branch_is_ignored(self):
        runs = [{"name": "Toobit Low-Timeframe Candle Archive", "event": "schedule", "head_branch": "feature/test", "status": "completed", "conclusion": "success", "created_at": self.now.isoformat()}]
        self.assertEqual(evaluate_archive_health(runs, self.now)["kind"], "archive_missing_schedule")

    def test_recent_orderbook_archive_run_is_healthy(self):
        runs = [{
            "name": "Toobit Perpetual Order Book Archive", "event": "schedule",
            "head_branch": "main", "status": "completed", "conclusion": "success",
            "created_at": (self.now - timedelta(minutes=10)).isoformat(), "id": 401,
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

    def test_manual_or_non_main_orderbook_runs_do_not_count(self):
        runs = [
            {"name": "Toobit Perpetual Order Book Archive", "event": "workflow_dispatch",
             "head_branch": "main", "created_at": self.now.isoformat()},
            {"name": "Toobit Perpetual Order Book Archive", "event": "schedule",
             "head_branch": "feature/test", "created_at": self.now.isoformat()},
        ]
        self.assertEqual(
            evaluate_orderbook_archive_health(runs, self.now)["kind"],
            "orderbook_missing_schedule",
        )

    def test_recent_manual_orderbook_recovery_run_is_healthy(self):
        runs = [{
            "name": "Toobit Perpetual Order Book Archive",
            "event": "workflow_dispatch", "head_branch": "main",
            "status": "completed", "conclusion": "success",
            "created_at": (self.now - timedelta(minutes=3)).isoformat(), "id": 410,
        }]
        self.assertIsNone(evaluate_orderbook_archive_health(runs, self.now))

    def test_stale_orderbook_schedule_requests_safe_dispatch(self):
        runs = [{
            "name": "Toobit Perpetual Order Book Archive",
            "event": "schedule", "head_branch": "main",
            "status": "completed", "conclusion": "success",
            "created_at": (self.now - timedelta(minutes=15)).isoformat(), "id": 411,
        }]
        self.assertTrue(should_dispatch_orderbook_archive(runs, self.now))

    def test_recent_successful_orderbook_run_does_not_dispatch(self):
        runs = [{
            "name": "Toobit Perpetual Order Book Archive",
            "event": "schedule", "head_branch": "main",
            "status": "completed", "conclusion": "success",
            "created_at": (self.now - timedelta(minutes=5)).isoformat(), "id": 412,
        }]
        self.assertFalse(should_dispatch_orderbook_archive(runs, self.now))

    def test_active_orderbook_run_prevents_duplicate_dispatch(self):
        runs = [{
            "name": "Toobit Perpetual Order Book Archive",
            "event": "workflow_dispatch", "head_branch": "main",
            "status": "in_progress", "created_at": (self.now - timedelta(minutes=1)).isoformat(), "id": 413,
        }]
        self.assertFalse(should_dispatch_orderbook_archive(runs, self.now))

    def test_recent_dispatch_cooldown_prevents_retry_storm(self):
        runs = [
            {"name": "Toobit Perpetual Order Book Archive", "event": "schedule",
             "head_branch": "main", "status": "completed", "conclusion": "failure",
             "created_at": (self.now - timedelta(minutes=25)).isoformat(), "id": 414},
            {"name": "Toobit Perpetual Order Book Archive", "event": "workflow_dispatch",
             "head_branch": "main", "status": "completed", "conclusion": "failure",
             "created_at": (self.now - timedelta(minutes=4)).isoformat(), "id": 415},
        ]
        self.assertFalse(should_dispatch_orderbook_archive(runs, self.now))

if __name__ == "__main__":
    unittest.main()
