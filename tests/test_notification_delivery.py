
import os
import tempfile
import unittest
from unittest.mock import Mock

from ultimate_ai import UltimateAI
from performance_engine import PerformanceEngine


class NotificationDeliveryTests(unittest.TestCase):

    def setUp(self):
        self.bot = UltimateAI.__new__(UltimateAI)
        self.bot.telegram = Mock()
        self.bot.performance = Mock()

    def make_signal_record(self):
        return {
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

    def make_event(self):
        return {
            "notification_id": "1:TARGET_HIT:123:TP1",
            "event": "TARGET_HIT",
            "signal_id": 1,
            "market": "BTC/USD",
            "level": "TP1",
            "price": 105.0,
            "notification_status": "PENDING",
        }

    def test_failed_signal_notification_remains_pending(self):
        record = self.make_signal_record()
        self.bot.performance.records = [record]
        self.bot.telegram.send_signal.return_value = False
        self.bot.performance.pending_event_notifications.return_value = []

        self.bot.deliver_pending_notifications()

        self.bot.telegram.send_signal.assert_called_once()
        self.bot.performance.save.assert_not_called()
        self.assertEqual(record["notification_status"], "PENDING")

    def test_successful_signal_notification_is_marked_sent(self):
        record = self.make_signal_record()
        self.bot.performance.records = [record]
        self.bot.telegram.send_signal.return_value = True
        self.bot.performance.pending_event_notifications.return_value = []

        self.bot.deliver_pending_notifications()

        self.bot.telegram.send_signal.assert_called_once()
        self.bot.performance.save.assert_called_once()
        self.assertEqual(record["notification_status"], "SENT")
        self.assertIsNotNone(record["telegram_sent_at"])

    def test_signal_save_failure_restores_pending_status(self):
        record = self.make_signal_record()
        self.bot.performance.records = [record]
        self.bot.telegram.send_signal.return_value = True
        self.bot.performance.pending_event_notifications.return_value = []
        self.bot.performance.save.side_effect = OSError("Disk failure")

        self.bot.deliver_pending_notifications()

        self.bot.telegram.send_signal.assert_called_once()
        self.assertEqual(record["notification_status"], "PENDING")
        self.assertNotIn("telegram_sent_at", record)

    def test_signal_is_retried_after_save_failure(self):
        record = self.make_signal_record()
        self.bot.performance.records = [record]
        self.bot.telegram.send_signal.return_value = True
        self.bot.performance.pending_event_notifications.return_value = []
        self.bot.performance.save.side_effect = [
            OSError("Disk failure"),
            None,
        ]

        self.bot.deliver_pending_notifications()

        self.assertEqual(record["notification_status"], "PENDING")

        self.bot.deliver_pending_notifications()

        self.assertEqual(record["notification_status"], "SENT")
        self.assertEqual(self.bot.telegram.send_signal.call_count, 2)
        self.assertEqual(self.bot.performance.save.call_count, 2)

    def test_failed_performance_event_remains_pending(self):
        event = self.make_event()
        self.bot.performance.records = []
        self.bot.performance.pending_event_notifications.return_value = [event]
        self.bot.telegram.send_status.return_value = False

        self.bot.deliver_pending_notifications()

        self.bot.telegram.send_status.assert_called_once()
        self.bot.performance.mark_event_notification_sent.assert_not_called()

    def test_successful_performance_event_is_marked_sent(self):
        event = self.make_event()
        self.bot.performance.records = []
        self.bot.performance.pending_event_notifications.return_value = [event]
        self.bot.telegram.send_status.return_value = True
        self.bot.performance.mark_event_notification_sent.return_value = True

        self.bot.deliver_pending_notifications()

        self.bot.telegram.send_status.assert_called_once()
        self.bot.performance.mark_event_notification_sent.assert_called_once_with(
            event["notification_id"]
        )

    def test_event_save_failure_keeps_notification_pending(self):
        event = self.make_event()
        self.bot.performance.records = []
        self.bot.performance.pending_event_notifications.return_value = [event]
        self.bot.telegram.send_status.return_value = True
        self.bot.performance.mark_event_notification_sent.side_effect = (
            OSError("Disk failure")
        )

        self.bot.deliver_pending_notifications()

        self.bot.telegram.send_status.assert_called_once()
        self.bot.performance.mark_event_notification_sent.assert_called_once_with(
            event["notification_id"]
        )

    def test_event_is_retried_after_save_failure(self):
        event = self.make_event()
        self.bot.performance.records = []
        self.bot.performance.pending_event_notifications.return_value = [event]
        self.bot.telegram.send_status.return_value = True
        self.bot.performance.mark_event_notification_sent.side_effect = [
            OSError("Disk failure"),
            True,
        ]

        self.bot.deliver_pending_notifications()

        self.assertEqual(
            self.bot.telegram.send_status.call_count,
            1,
        )

        self.bot.deliver_pending_notifications()

        self.assertEqual(
            self.bot.telegram.send_status.call_count,
            2,
        )
        self.assertEqual(
            self.bot.performance.mark_event_notification_sent.call_count,
            2,
        )

    def test_signal_and_notification_are_saved_atomically(self):
        with tempfile.TemporaryDirectory() as directory:
            filename = os.path.join(directory, "performance.json")
            performance = PerformanceEngine(filename=filename)

            save_spy = Mock(wraps=performance.save)
            performance.save = save_spy

            bot = UltimateAI.__new__(UltimateAI)
            bot.performance = performance
            bot.telegram = Mock()
            bot.deliver_pending_notifications = Mock()

            payload = {
                "market": "BTC/USD",
                "signal": "LONG",
                "strategy": "TEST",
                "risk": {
                    "direction": "LONG",
                    "entry": 100.0,
                    "stop_loss": 95.0,
                    "take_profits": [105.0, 110.0, 115.0],
                    "position_size": {
                        "quantity": 0.01,
                        "quantity_unit": "BASE_ASSET",
                        "underlying_quantity": 0.01,
                        "estimated_stop_loss": 0.05,
                        "risk_budget": 0.05,
                        "instrument_type": "SPOT",
                    },
                },
                "quality_score": 85.0,
                "reasons": ["Atomic notification test"],
                "timeframe": "15m",
                "signal_candle_time": 1234567890000,
            }

            bot.register_and_send(payload)

            self.assertEqual(save_spy.call_count, 1)

            reloaded = PerformanceEngine(filename=filename)
            self.assertEqual(len(reloaded.records), 1)

            record = reloaded.records[0]

            self.assertEqual(
                record.get("notification_status"),
                "PENDING",
            )
            self.assertEqual(
                record.get("notification_reasons"),
                ["Atomic notification test"],
            )
            self.assertEqual(
                record.get("signal_candle_time"),
                "1234567890000",
            )


if __name__ == "__main__":
    unittest.main(verbosity=2)
