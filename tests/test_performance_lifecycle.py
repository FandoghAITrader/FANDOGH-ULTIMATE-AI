
import os
import tempfile
import unittest
from unittest.mock import Mock

from performance_engine import PerformanceEngine


class PerformanceLifecycleTests(unittest.TestCase):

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

        self.record = next(
            item for item in self.engine.records
            if item["id"] == self.signal_id
        )

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_tp1_is_detected_and_queued_durably(self):
        candle_time = (
            PerformanceEngine.timestamp_ms(
                self.record["created_at"]
            ) + 300_000
        )

        events = self.engine.evaluate_open_signals(
            market="BTC/USD",
            candles=[{
                "time": candle_time,
                "high": 106,
                "low": 99,
            }],
        )

        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["event"], "TARGET_HIT")
        self.assertEqual(events[0]["level"], "TP1")

        pending = self.engine.pending_event_notifications()

        self.assertEqual(len(pending), 1)
        self.assertEqual(pending[0]["notification_status"], "PENDING")

        restored = PerformanceEngine(self.filename)
        self.assertEqual(
            len(restored.pending_event_notifications()),
            1,
        )

    def test_tp1_notification_is_delivered_and_persisted(self):
        candle_time = (
            PerformanceEngine.timestamp_ms(
                self.record["created_at"]
            ) + 300_000
        )

        self.engine.evaluate_open_signals(
            market="BTC/USD",
            candles=[{
                "time": candle_time,
                "high": 106,
                "low": 99,
            }],
        )

        from ultimate_ai import UltimateAI

        bot = UltimateAI.__new__(UltimateAI)
        bot.performance = self.engine
        bot.telegram = Mock()
        bot.telegram.send_status.return_value = True
        bot.telegram.send_signal.return_value = True

        bot.deliver_pending_notifications()

        bot.telegram.send_status.assert_called_once()

        restored = PerformanceEngine(self.filename)

        self.assertEqual(
            restored.pending_event_notifications(),
            [],
        )

        saved_event = restored.records[0]["pending_events"][0]
        self.assertEqual(
            saved_event["notification_status"],
            "SENT",
        )

    def test_ambiguous_telegram_delivery_is_not_automatically_retried(self):
        candle_time = (
            PerformanceEngine.timestamp_ms(
                self.record["created_at"]
            ) + 300_000
        )

        self.engine.evaluate_open_signals(
            market="BTC/USD",
            candles=[{
                "time": candle_time,
                "high": 106,
                "low": 99,
            }],
        )

        from ultimate_ai import UltimateAI

        bot = UltimateAI.__new__(UltimateAI)
        bot.performance = self.engine
        bot.telegram = Mock()
        bot.telegram.send_status.return_value = False

        bot.deliver_pending_notifications()

        bot.telegram.send_status.assert_called_once()

        self.assertEqual(self.engine.pending_event_notifications(), [])
        saved = self.engine.records[0]["pending_events"][0]
        self.assertEqual(saved["notification_status"], "DELIVERY_UNKNOWN")

    def test_same_candle_stop_and_target_requires_review(self):
        candle_time = (
            PerformanceEngine.timestamp_ms(
                self.record["created_at"]
            ) + 300_000
        )

        events = self.engine.evaluate_open_signals(
            market="BTC/USD",
            candles=[{
                "time": candle_time,
                "high": 106,
                "low": 94,
            }],
        )

        self.assertEqual(self.record["status"], "REVIEW_REQUIRED")
        self.assertEqual(
            self.record["evaluation_status"],
            "AMBIGUOUS_SAME_CANDLE",
        )

        pending = self.engine.pending_event_notifications()
        self.assertEqual(len(pending), 1)
        self.assertEqual(
            pending[0]["event"],
            "REVIEW_REQUIRED",
        )


if __name__ == "__main__":
    unittest.main(verbosity=2)
