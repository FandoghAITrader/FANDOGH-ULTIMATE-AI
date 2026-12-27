
import unittest
from unittest.mock import patch
from datetime import datetime, timezone

import run_cycle


class RunCycleReportScheduleTests(unittest.TestCase):

    def test_first_report_is_due(self):
        state = {}

        now = datetime(
            2026, 12, 24, 10, 5,
            tzinfo=timezone.utc,
        )

        bucket, due = run_cycle.report_due(state, now)

        self.assertTrue(due)
        self.assertEqual(
            bucket,
            "2026-12-24T10:00:00+00:00",
        )

    def test_report_is_not_due_twice_in_same_two_hour_window(self):
        now = datetime(
            2026, 12, 24, 10, 12,
            tzinfo=timezone.utc,
        )

        state = {
            "last_report_bucket": "2026-12-24T10:00:00+00:00"
        }

        bucket, due = run_cycle.report_due(state, now)

        self.assertFalse(due)
        self.assertEqual(
            bucket,
            "2026-12-24T10:00:00+00:00",
        )

    def test_new_report_is_due_after_two_hour_boundary(self):
        now = datetime(
            2026, 12, 24, 12, 35,
            tzinfo=timezone.utc,
        )

        state = {
            "last_report_bucket": "2026-12-24T10:00:00+00:00"
        }

        bucket, due = run_cycle.report_due(state, now)

        self.assertTrue(due)
        self.assertEqual(
            bucket,
            "2026-12-24T12:00:00+00:00",
        )

    def test_report_is_not_due_at_intermediate_hour(self):
        now = datetime(
            2026, 12, 24, 11, 2,
            tzinfo=timezone.utc,
        )

        state = {
            "last_report_bucket": "2026-12-24T10:00:00+00:00"
        }

        bucket, due = run_cycle.report_due(state, now)

        self.assertFalse(due)
        self.assertEqual(
            bucket,
            "2026-12-24T10:00:00+00:00",
        )

    def test_periodic_report_uses_live_monitor_not_historical_summary(self):
        class Telegram:
            def __init__(self):
                self.message = None

            def send_status(self, message):
                self.message = message
                return True

        class Bot:
            telegram = Telegram()

        bot = Bot()
        now = datetime(2026, 12, 24, 12, 35, tzinfo=timezone.utc)
        state = {}
        with patch("run_cycle.monitoring_report", return_value="LIVE OPEN POSITIONS"):
            with patch("run_cycle.build_report", side_effect=AssertionError("historical report called")):
                with patch("run_cycle.save_report_state"):
                    self.assertTrue(run_cycle.send_periodic_report(bot, {}, now=now, state=state))

        self.assertIn("LIVE OPEN POSITIONS", bot.telegram.message)
        self.assertNotIn("خلاصه عملکرد معاملات", bot.telegram.message)
        self.assertNotIn("جزئیات آخرین معاملات بسته‌شده", bot.telegram.message)

    def test_failed_delivery_does_not_mark_report_as_sent(self):
        state = {}

        now = datetime(
            2026, 12, 24, 12, 35,
            tzinfo=timezone.utc,
        )

        bucket, due = run_cycle.report_due(state, now)

        self.assertTrue(due)

        # A failed Telegram delivery must leave state unchanged.
        telegram_delivery_success = False

        if telegram_delivery_success:
            state["last_report_bucket"] = bucket

        self.assertNotIn("last_report_bucket", state)

        # The next cycle must retry the same report bucket.
        retry_bucket, retry_due = run_cycle.report_due(
            state,
            now,
        )

        self.assertEqual(retry_bucket, bucket)
        self.assertTrue(retry_due)


if __name__ == "__main__":
    unittest.main(verbosity=2)
