
import os
import tempfile
import unittest
from unittest.mock import Mock

from performance_engine import PerformanceEngine
from ultimate_ai import UltimateAI


class PerformanceRestartRecoveryTests(unittest.TestCase):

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
        bot.telegram.send_status.return_value = True
        bot.telegram.send_signal.return_value = True
        return bot

    def test_pending_event_is_delivered_after_restart(self):
        queued = self.engine.queue_event_notification(
            self.signal_id,
            self.event,
        )

        self.assertTrue(queued)

        original_pending = (
            self.engine.pending_event_notifications()
        )

        self.assertEqual(len(original_pending), 1)

        original_notification_id = (
            original_pending[0]["notification_id"]
        )

        # Simulate application restart by creating a new engine.
        restored = PerformanceEngine(self.filename)

        self.assertIsNone(restored.load_error)

        restored_pending = (
            restored.pending_event_notifications()
        )

        self.assertEqual(len(restored_pending), 1)
        self.assertEqual(
            restored_pending[0]["notification_id"],
            original_notification_id,
        )

        # Deliver the recovered notification.
        bot = self.make_bot(restored)
        bot.deliver_pending_notifications()

        bot.telegram.send_status.assert_called_once()

        # Verify that delivery status was persisted.
        after_delivery = PerformanceEngine(self.filename)

        self.assertEqual(
            after_delivery.pending_event_notifications(),
            [],
        )

        saved_event = (
            after_delivery.records[0]["pending_events"][0]
        )

        self.assertEqual(
            saved_event["notification_id"],
            original_notification_id,
        )
        self.assertEqual(
            saved_event["notification_status"],
            "SENT",
        )
        self.assertTrue(saved_event["sent_at"])

        # Simulate another restart.
        restarted_again = PerformanceEngine(self.filename)
        second_bot = self.make_bot(restarted_again)

        second_bot.deliver_pending_notifications()

        # A successfully delivered event must not be sent again.
        second_bot.telegram.send_status.assert_not_called()

        self.assertEqual(
            restarted_again.pending_event_notifications(),
            [],
        )


if __name__ == "__main__":
    unittest.main(verbosity=2)
