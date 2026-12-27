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

    def test_ambiguous_delivery_is_not_retried_after_restart(self):
        self.assertTrue(
            self.engine.queue_event_notification(self.signal_id, self.event)
        )
        notification_id = self.engine.pending_event_notifications()[0]["notification_id"]

        first_bot = self.make_bot(self.engine)
        first_bot.telegram.send_status.side_effect = RuntimeError(
            "Simulated Telegram connection failure"
        )
        first_bot.deliver_pending_notifications()
        first_bot.telegram.send_status.assert_called_once()

        # Ambiguous delivery is persisted as unknown, not returned to the retry queue.
        saved = PerformanceEngine(self.filename)
        self.assertEqual(saved.pending_event_notifications(), [])
        event = saved.records[0]["pending_events"][0]
        self.assertEqual(event["notification_id"], notification_id)
        self.assertEqual(event["notification_status"], "DELIVERY_UNKNOWN")

        second_bot = self.make_bot(saved)
        second_bot.deliver_pending_notifications()
        second_bot.telegram.send_status.assert_not_called()



if __name__ == "__main__":
    unittest.main(verbosity=2)
