import os
import tempfile
import unittest
from unittest.mock import Mock

from performance_engine import PerformanceEngine
from ultimate_ai import UltimateAI


class FailedDeliveryRecoveryTests(unittest.TestCase):

    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.filename = os.path.join(
            self.temp_dir.name,
            "performance.json",
        )

        self.engine = PerformanceEngine(self.filename)

        self.signal_id = self.engine.register_signal({
            "market": "BTC/USD",
            "direction": "LONG",
            "entry": 100,
            "stop_loss": 95,
            "take_profits": [105, 110, 115],
            "confidence": 85,
        })

        self.event = {
            "event": "TARGET_HIT",
            "level": "TP1",
            "price": 105,
            "candle_time": 123456789,
        }

    def tearDown(self):
        self.temp_dir.cleanup()

    def make_bot(self, engine):
        bot = UltimateAI.__new__(UltimateAI)
        bot.performance = engine
        bot.telegram = Mock()
        return bot

    def test_failed_delivery_recovers_after_restart(self):

        # Queue a paper performance notification.
        self.assertTrue(
            self.engine.queue_event_notification(
                self.signal_id,
                self.event,
            )
        )

        original_pending = (
            self.engine.pending_event_notifications()
        )

        self.assertEqual(len(original_pending), 1)

        original_id = original_pending[0]["notification_id"]

        # First delivery fails with a simulated Telegram exception.
        first_bot = self.make_bot(self.engine)

        first_bot.telegram.send_status.side_effect = (
            RuntimeError("Simulated Telegram connection failure")
        )

        first_bot.deliver_pending_notifications()

        first_bot.telegram.send_status.assert_called_once()

        # The notification must remain pending.
        pending_after_failure = (
            self.engine.pending_event_notifications()
        )

        self.assertEqual(len(pending_after_failure), 1)

        self.assertEqual(
            pending_after_failure[0]["notification_id"],
            original_id,
        )

        self.assertEqual(
            pending_after_failure[0]["notification_status"],
            "PENDING",
        )

        # Simulate application restart.
        restored = PerformanceEngine(self.filename)

        self.assertIsNone(restored.load_error)

        restored_pending = (
            restored.pending_event_notifications()
        )

        self.assertEqual(len(restored_pending), 1)

        self.assertEqual(
            restored_pending[0]["notification_id"],
            original_id,
        )

        # Retry delivery after restart.
        second_bot = self.make_bot(restored)
        second_bot.telegram.send_status.return_value = True

        second_bot.deliver_pending_notifications()

        second_bot.telegram.send_status.assert_called_once()

        # Verify persisted SENT status.
        after_success = PerformanceEngine(self.filename)

        self.assertEqual(
            after_success.pending_event_notifications(),
            [],
        )

        saved_event = (
            after_success.records[0]["pending_events"][0]
        )

        self.assertEqual(
            saved_event["notification_id"],
            original_id,
        )

        self.assertEqual(
            saved_event["notification_status"],
            "SENT",
        )

        self.assertTrue(saved_event["sent_at"])

        # A further restart must not send it again.
        final_engine = PerformanceEngine(self.filename)
        final_bot = self.make_bot(final_engine)

        final_bot.deliver_pending_notifications()

        final_bot.telegram.send_status.assert_not_called()

        self.assertEqual(
            final_engine.pending_event_notifications(),
            [],
        )


if __name__ == "__main__":
    unittest.main(verbosity=2)
