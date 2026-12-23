
import unittest
from unittest.mock import Mock

from ultimate_ai import UltimateAI


class NotificationDeliveryTests(unittest.TestCase):

    def setUp(self):
        self.bot = UltimateAI.__new__(UltimateAI)
        self.bot.telegram = Mock()
        self.bot.performance = Mock()

    def test_failed_signal_notification_remains_pending(self):
        record = {
            "id": 1,
            "market": "BTC/USD",
            "direction": "LONG",
            "entry": 100.0,
            "stop_loss": 95.0,
            "take_profits": [105.0, 110.0, 115.0],
            "confidence": 85.0,
            "notification_status": "PENDING",
            "notification_reasons": ["Test notification"],
        }

        self.bot.performance.records = [record]
        self.bot.telegram.send_signal.return_value = False
        self.bot.performance.pending_event_notifications.return_value = []

        self.bot.deliver_pending_notifications()

        self.bot.telegram.send_signal.assert_called_once()
        self.bot.performance.save.assert_not_called()
        self.assertEqual(record["notification_status"], "PENDING")

    def test_successful_signal_notification_is_marked_sent(self):
        record = {
            "id": 2,
            "market": "BTC/USD",
            "direction": "LONG",
            "entry": 100.0,
            "stop_loss": 95.0,
            "take_profits": [105.0, 110.0, 115.0],
            "confidence": 85.0,
            "notification_status": "PENDING",
            "notification_reasons": ["Test notification"],
        }

        self.bot.performance.records = [record]
        self.bot.telegram.send_signal.return_value = True
        self.bot.performance.pending_event_notifications.return_value = []

        self.bot.deliver_pending_notifications()

        self.bot.telegram.send_signal.assert_called_once()
        self.bot.performance.save.assert_called_once()
        self.assertEqual(record["notification_status"], "SENT")
        self.assertIsNotNone(record["telegram_sent_at"])

    def test_failed_performance_event_remains_pending(self):
        event = {
            "notification_id": "1:TARGET_HIT:123:TP1",
            "event": "TARGET_HIT",
            "signal_id": 1,
            "market": "BTC/USD",
            "level": "TP1",
            "price": 105.0,
            "notification_status": "PENDING",
        }

        self.bot.performance.records = []
        self.bot.performance.pending_event_notifications.return_value = [event]
        self.bot.telegram.send_status.return_value = False

        self.bot.deliver_pending_notifications()

        self.bot.telegram.send_status.assert_called_once()
        self.bot.performance.mark_event_notification_sent.assert_not_called()

    def test_successful_performance_event_is_marked_sent(self):
        event = {
            "notification_id": "1:TARGET_HIT:123:TP1",
            "event": "TARGET_HIT",
            "signal_id": 1,
            "market": "BTC/USD",
            "level": "TP1",
            "price": 105.0,
            "notification_status": "PENDING",
        }

        self.bot.performance.records = []
        self.bot.performance.pending_event_notifications.return_value = [event]
        self.bot.telegram.send_status.return_value = True
        self.bot.performance.mark_event_notification_sent.return_value = True

        self.bot.deliver_pending_notifications()

        self.bot.telegram.send_status.assert_called_once()
        self.bot.performance.mark_event_notification_sent.assert_called_once_with(
            event["notification_id"]
        )


if __name__ == "__main__":
    unittest.main(verbosity=2)
