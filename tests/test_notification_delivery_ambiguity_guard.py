import json
import os
import tempfile
import unittest
from unittest.mock import Mock, patch

from performance_engine import PerformanceEngine
from ultimate_ai import UltimateAI


class DeliveryAmbiguityGuardTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.temp.name, "performance.json")
        self.engine = PerformanceEngine(self.path)
        self.signal_id = self.engine.register_signal({
            "market": "BTC/USD",
            "direction": "LONG",
            "entry": 100.0,
            "stop_loss": 95.0,
            "take_profits": [105.0, 110.0, 115.0],
            "confidence": 85.0,
            "notification_status": "PENDING",
            "mode": "PAPER_ONLY",
        })

    def tearDown(self):
        self.temp.cleanup()

    def make_bot(self, engine):
        bot = UltimateAI.__new__(UltimateAI)
        bot.performance = engine
        bot.telegram = Mock()
        return bot

    def test_deferred_mode_does_not_send_pending_notifications(self):
        bot = self.make_bot(self.engine)
        with patch.dict(os.environ, {"PAPER_DEFER_TELEGRAM_DELIVERY": "1"}):
            bot.deliver_pending_notifications()
        bot.telegram.send_signal.assert_not_called()
        self.assertEqual(self.engine.records[0]["notification_status"], "PENDING")

    def test_claimed_notifications_can_be_delivered_after_checkpoint(self):
        bot = self.make_bot(self.engine)
        claimed = bot.claim_pending_notifications()
        self.assertEqual(claimed["signals"], 1)
        with open(self.path, "r", encoding="utf-8") as handle:
            persisted = json.load(handle)
        self.assertEqual(persisted[0]["notification_status"], "IN_FLIGHT")

        delivered = bot.deliver_claimed_notifications()
        self.assertEqual(delivered["signals"], 1)
        bot.telegram.send_signal.assert_called_once()
        self.assertEqual(self.engine.records[0]["notification_status"], "SENT")

    def test_claim_is_durable_before_signal_network_send(self):
        bot = self.make_bot(self.engine)

        def inspect_before_send(_message):
            with open(self.path, "r", encoding="utf-8") as handle:
                persisted = json.load(handle)
            self.assertEqual(persisted["records"][0]["notification_status"], "IN_FLIGHT")
            return False

        bot.telegram.send_signal.side_effect = inspect_before_send
        bot.deliver_pending_notifications()

        self.assertEqual(bot.telegram.send_signal.call_count, 1)
        self.assertEqual(self.engine.records[0]["notification_status"], "DELIVERY_UNKNOWN")

    def test_restart_converts_ambiguous_signal_to_unknown_without_retry(self):
        self.assertTrue(self.engine.claim_signal_notification(self.signal_id))
        restored = PerformanceEngine(self.path)

        self.assertEqual(restored.records[0]["notification_status"], "DELIVERY_UNKNOWN")
        bot = self.make_bot(restored)
        bot.deliver_pending_notifications()
        bot.telegram.send_signal.assert_not_called()

    def test_claim_is_durable_before_event_network_send(self):
        event = {
            "event": "TARGET_HIT",
            "level": "TP1",
            "price": 105.0,
            "candle_time": 123456789,
        }
        self.assertTrue(self.engine.queue_event_notification(self.signal_id, event))
        pending = self.engine.pending_event_notifications()
        notification_id = pending[0]["notification_id"]

        bot = self.make_bot(self.engine)

        def inspect_before_send(_message):
            with open(self.path, "r", encoding="utf-8") as handle:
                persisted = json.load(handle)
            saved = persisted["records"][0]["pending_events"][0]
            self.assertEqual(saved["notification_status"], "IN_FLIGHT")
            return False

        bot.telegram.send_status.side_effect = inspect_before_send
        bot.deliver_pending_notifications()

        self.assertEqual(bot.telegram.send_status.call_count, 1)
        self.assertEqual(
            self.engine.records[0]["pending_events"][0]["notification_id"],
            notification_id,
        )

    def test_restart_converts_ambiguous_event_to_unknown_without_retry(self):
        event = {
            "event": "TARGET_HIT",
            "level": "TP1",
            "price": 105.0,
            "candle_time": 123456789,
        }
        self.assertTrue(self.engine.queue_event_notification(self.signal_id, event))
        notification_id = self.engine.pending_event_notifications()[0]["notification_id"]
        self.assertTrue(self.engine.claim_event_notification(notification_id))

        restored = PerformanceEngine(self.path)
        saved = restored.records[0]["pending_events"][0]
        self.assertEqual(saved["notification_status"], "DELIVERY_UNKNOWN")
        self.assertEqual(restored.pending_event_notifications(), [])

        bot = self.make_bot(restored)
        bot.deliver_pending_notifications()
        bot.telegram.send_status.assert_not_called()

    def test_claim_persistence_failure_prevents_network_send(self):
        bot = self.make_bot(self.engine)
        bot.performance.claim_signal_notification = Mock(
            side_effect=OSError("disk unavailable")
        )

        bot.deliver_pending_notifications()

        bot.telegram.send_signal.assert_not_called()


if __name__ == "__main__":
    unittest.main(verbosity=2)
