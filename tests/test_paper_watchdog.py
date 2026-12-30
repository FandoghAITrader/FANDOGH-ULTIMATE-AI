import unittest
from pathlib import Path
from datetime import datetime, timedelta, timezone

from paper_watchdog import evaluate_schedule_health


class PaperWatchdogTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 12, 30, 12, 0, tzinfo=timezone.utc)

    def test_github_outputs_and_telegram_message_use_real_newlines(self):
        source = (Path(__file__).resolve().parents[1] / "paper_watchdog.py").read_text(
            encoding="utf-8"
        )
        self.assertIn(String := 'output.write("alert=false\\n")', source)
        self.assertNotIn('output.write("alert=false\\\\n")', source)
        self.assertIn('"🚨 FANDOGH ULTIMATE AI — PAPER WATCHDOG\\n"', source)
        self.assertNotIn('"🚨 FANDOGH ULTIMATE AI — PAPER WATCHDOG\\\\n"', source)

    def test_recent_success_is_healthy(self):
        runs = [{
            "id": 11,
            "event": "schedule",
            "status": "completed",
            "conclusion": "success",
            "created_at": (self.now - timedelta(minutes=8)).isoformat(),
        }]
        result = evaluate_schedule_health(runs, now=self.now)
        self.assertFalse(result["stale"])
        self.assertEqual(result["last_success_id"], 11)

    def test_stale_success_returns_deterministic_alert_key(self):
        runs = [{
            "id": 12,
            "event": "schedule",
            "status": "completed",
            "conclusion": "success",
            "created_at": (self.now - timedelta(minutes=35)).isoformat(),
        }]
        first = evaluate_schedule_health(runs, now=self.now)
        second = evaluate_schedule_health(runs, now=self.now)
        self.assertTrue(first["stale"])
        self.assertEqual(first["alert_key"], second["alert_key"])
        self.assertEqual(first["last_success_id"], 12)

    def test_recent_in_progress_run_prevents_false_overdue_alert(self):
        runs = [
            {
                "id": 13,
                "event": "schedule",
                "status": "in_progress",
                "conclusion": None,
                "created_at": (self.now - timedelta(minutes=4)).isoformat(),
            },
            {
                "id": 12,
                "event": "schedule",
                "status": "completed",
                "conclusion": "success",
                "created_at": (self.now - timedelta(minutes=28)).isoformat(),
            },
        ]
        result = evaluate_schedule_health(runs, now=self.now)
        self.assertFalse(result["stale"])
        self.assertEqual(result["reason"], "scheduled run is currently in progress")

    def test_no_successful_run_is_stale(self):
        runs = [{
            "id": 14,
            "event": "schedule",
            "status": "completed",
            "conclusion": "failure",
            "created_at": (self.now - timedelta(minutes=25)).isoformat(),
        }]
        result = evaluate_schedule_health(runs, now=self.now)
        self.assertTrue(result["stale"])
        self.assertIsNone(result["last_success_id"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
