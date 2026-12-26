
import os
import tempfile
import unittest
from unittest.mock import Mock

from performance_engine import PerformanceEngine
from ultimate_ai import UltimateAI


class PerformanceEndToEndTests(unittest.TestCase):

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

        self.record = self.engine.records[0]

        self.created_ms = PerformanceEngine.timestamp_ms(
            self.record["created_at"]
        )

        self.bot = UltimateAI.__new__(UltimateAI)
        self.bot.performance = self.engine
        self.bot.telegram = Mock()
        self.bot.telegram.send_status.return_value = True
        self.bot.telegram.send_signal.return_value = True

    def tearDown(self):
        self.temp_dir.cleanup()

    def evaluate_target(self, offset, high):
        candle_time = self.created_ms + offset * 300000

        return self.engine.evaluate_open_signals(
            market="BTC/USD",
            candles=[{
                "time": candle_time,
                "high": high,
                "low": 99,
            }],
        )

    def test_complete_signal_lifecycle_and_durable_notifications(self):
        # TP1
        events = self.evaluate_target(1, 106)

        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["level"], "TP1")

        self.bot.deliver_pending_notifications()

        self.assertEqual(
            self.engine.records[0]["highest_target_hit"],
            1,
        )

        # TP2
        events = self.evaluate_target(2, 111)

        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["level"], "TP2")

        self.bot.deliver_pending_notifications()

        self.assertEqual(
            self.engine.records[0]["highest_target_hit"],
            2,
        )

        # TP3 and final WIN
        events = self.evaluate_target(3, 116)

        self.assertEqual(
            [event["event"] for event in events],
            ["TARGET_HIT", "WIN"],
        )

        self.bot.deliver_pending_notifications()

        record = self.engine.records[0]

        self.assertEqual(record["status"], "CLOSED")
        self.assertEqual(record["result"], "WIN")
        self.assertEqual(record["highest_target_hit"], 3)
        self.assertEqual(record["exit_price"], 115.0)

        # All four event notifications must be delivered.
        self.assertEqual(
            self.bot.telegram.send_status.call_count,
            4,
        )

        self.assertEqual(
            self.engine.pending_event_notifications(),
            [],
        )

        # Verify durable state after reloading storage.
        restored = PerformanceEngine(self.filename)

        self.assertIsNone(restored.load_error)
        self.assertEqual(len(restored.records), 1)

        saved = restored.records[0]

        self.assertEqual(saved["status"], "CLOSED")
        self.assertEqual(saved["result"], "WIN")
        self.assertEqual(saved["highest_target_hit"], 3)
        # Sent events remain in durable history for auditability;
        # only PENDING notifications should remain in the delivery queue.
        self.assertEqual(len(saved["pending_events"]), 4)
        self.assertTrue(all(
            event["notification_status"] == "SENT"
            for event in saved["pending_events"]
        ))
        self.assertEqual(
            len({
                event["notification_id"]
                for event in saved["pending_events"]
            }),
            4,
        )

    def test_reprocessing_same_candle_does_not_duplicate_events(self):
        candle_time = self.created_ms + 300000

        candle = {
            "time": candle_time,
            "high": 106,
            "low": 99,
        }

        first = self.engine.evaluate_open_signals(
            market="BTC/USD",
            candles=[candle],
        )

        second = self.engine.evaluate_open_signals(
            market="BTC/USD",
            candles=[candle],
        )

        self.assertEqual(len(first), 1)
        self.assertEqual(second, [])

        pending = self.engine.pending_event_notifications()

        self.assertEqual(len(pending), 1)
        self.assertEqual(pending[0]["level"], "TP1")


if __name__ == "__main__":
    unittest.main(verbosity=2)
