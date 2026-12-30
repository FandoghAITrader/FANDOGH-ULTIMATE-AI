import json
import os
import tempfile
import unittest
from datetime import datetime, timezone
from unittest.mock import Mock

import run_cycle


class DeferredTelegramOutboxTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.previous_cwd = os.getcwd()
        os.chdir(self.temp.name)
        with open("report_state.json", "w", encoding="utf-8") as handle:
            json.dump({}, handle)

    def tearDown(self):
        os.chdir(self.previous_cwd)
        self.temp.cleanup()

    def test_queue_is_deduplicated_by_notification_id(self):
        first = run_cycle.queue_deferred_status_notification(
            "status message", "PERIODIC_REPORT:2026-12-30T00:00:00+00:00",
            "PERIODIC_REPORT", bucket="2026-12-30T00:00:00+00:00",
        )
        second = run_cycle.queue_deferred_status_notification(
            "status message", "PERIODIC_REPORT:2026-12-30T00:00:00+00:00",
            "PERIODIC_REPORT", bucket="2026-12-30T00:00:00+00:00",
        )
        state = run_cycle.load_report_state()
        self.assertTrue(first)
        self.assertFalse(second)
        self.assertEqual(len(state["pending_telegram_status"]), 1)

    def test_claim_is_persisted_before_status_send(self):
        state = run_cycle.load_report_state()
        run_cycle.queue_deferred_status_notification(
            "status message", "PERIODIC_REPORT:bucket-1",
            "PERIODIC_REPORT", bucket="bucket-1",
        )
        state = run_cycle.load_report_state()
        self.assertEqual(run_cycle.claim_deferred_status_notifications(state), 1)
        with open("report_state.json", "r", encoding="utf-8") as handle:
            persisted = json.load(handle)
        self.assertEqual(persisted["pending_telegram_status"][0]["status"], "IN_FLIGHT")

    def test_successful_report_delivery_advances_bucket(self):
        run_cycle.queue_deferred_status_notification(
            "status message", "PERIODIC_REPORT:bucket-2",
            "PERIODIC_REPORT", bucket="bucket-2",
        )
        state = run_cycle.load_report_state()
        run_cycle.claim_deferred_status_notifications(state)
        telegram = Mock()
        telegram.send_status.return_value = True
        result = run_cycle.deliver_claimed_status_notifications(telegram, state)
        self.assertEqual(result, {"sent": 1, "unknown": 0})
        self.assertEqual(state["last_report_bucket"], "bucket-2")
        self.assertEqual(state["pending_telegram_status"][0]["status"], "SENT")

    def test_failed_delivery_becomes_unknown_and_is_not_retried(self):
        run_cycle.queue_deferred_status_notification(
            "status message", "WATCH_ONLY:stable-id", "WATCH_ONLY"
        )
        state = run_cycle.load_report_state()
        self.assertEqual(run_cycle.claim_deferred_status_notifications(state), 1)
        telegram = Mock()
        telegram.send_status.return_value = False
        result = run_cycle.deliver_claimed_status_notifications(telegram, state)
        self.assertEqual(result, {"sent": 0, "unknown": 1})
        self.assertEqual(run_cycle.claim_deferred_status_notifications(state), 0)
        self.assertEqual(state["pending_telegram_status"][0]["status"], "DELIVERY_UNKNOWN")

    def test_restart_converts_in_flight_status_to_unknown(self):
        run_cycle.queue_deferred_status_notification(
            "status message", "WATCH_ONLY:restart", "WATCH_ONLY"
        )
        state = run_cycle.load_report_state()
        run_cycle.claim_deferred_status_notifications(state)
        restored = run_cycle.load_report_state()
        self.assertEqual(restored["pending_telegram_status"][0]["status"], "DELIVERY_UNKNOWN")


if __name__ == "__main__":
    unittest.main(verbosity=2)
