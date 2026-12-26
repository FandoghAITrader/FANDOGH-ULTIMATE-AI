
import os
import tempfile
import unittest
from unittest.mock import Mock

from performance_engine import PerformanceEngine
from ultimate_ai import UltimateAI


class SignalCycleIntegrationTests(unittest.TestCase):

    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.filename = os.path.join(
            self.temp_dir.name,
            "performance.json",
        )

        self.engine = PerformanceEngine(self.filename)
        self.bot = self.make_bot(self.engine)

        self.payload = {
            "market": "BTC/USD",
            "signal": "LONG",
            "strategy": "FANDOGH_MULTI_FACTOR",
            "risk": {
                "direction": "LONG",
                "entry": 100,
                "stop_loss": 95,
                "take_profits": [105, 110, 115],
                "mode": "PAPER_ONLY",
                "position_size": {
                    "quantity": 0.01,
                    "quantity_unit": "BASE_ASSET",
                    "underlying_quantity": 0.01,
                    "estimated_stop_loss": 0.05,
                    "risk_budget": 0.05,
                    "instrument_type": "SPOT",
                },
            },
            "quality_score": 85,
            "timeframe": "15m",
            "signal_candle_time": "TEST_CANDLE_001",
            "market_context": {
                "price": 100,
                "trend": "BULLISH",
            },
            "reasons": ["Integration test only"],
        }

    def tearDown(self):
        self.temp_dir.cleanup()

    @staticmethod
    def make_bot(engine):
        bot = UltimateAI.__new__(UltimateAI)
        bot.performance = engine
        bot.telegram = Mock()
        bot.telegram.send_signal.return_value = True
        bot.telegram.send_status.return_value = True
        return bot

    def register_signal(self):
        self.bot.register_and_send(self.payload)

        self.bot.telegram.send_signal.assert_called_once()

        self.assertEqual(len(self.engine.records), 1)

        record = self.engine.records[0]

        self.assertEqual(record["status"], "OPEN")
        self.assertEqual(record["mode"], "PAPER_ONLY")
        self.assertEqual(record["notification_status"], "SENT")

        return record

    def evaluate_candle(self, created_ms, offset, high, low):
        return self.engine.evaluate_open_signals(
            market="BTC/USD",
            candles=[{
                "time": created_ms + offset * 300000,
                "high": high,
                "low": low,
            }],
        )

    def test_complete_signal_cycle_registration_to_final_win(self):
        record = self.register_signal()

        created_ms = PerformanceEngine.timestamp_ms(
            record["created_at"]
        )

        first = self.evaluate_candle(
            created_ms, 1, 106, 99
        )
        self.assertEqual(first[0]["level"], "TP1")
        self.bot.deliver_pending_notifications()

        second = self.evaluate_candle(
            created_ms, 2, 111, 106
        )
        self.assertEqual(second[0]["level"], "TP2")
        self.bot.deliver_pending_notifications()

        third = self.evaluate_candle(
            created_ms, 3, 116, 111
        )

        self.assertEqual(
            [event["event"] for event in third],
            ["TARGET_HIT", "WIN"],
        )

        self.bot.deliver_pending_notifications()

        saved = self.engine.records[0]

        self.assertEqual(saved["status"], "CLOSED")
        self.assertEqual(saved["result"], "WIN")
        self.assertEqual(saved["highest_target_hit"], 3)
        self.assertEqual(saved["exit_price"], 115.0)

        self.assertEqual(
            self.bot.telegram.send_status.call_count,
            4,
        )

        self.assertEqual(
            self.engine.pending_event_notifications(),
            [],
        )

        restored = PerformanceEngine(self.filename)

        self.assertIsNone(restored.load_error)
        self.assertEqual(len(restored.records), 1)

        recovered = restored.records[0]

        self.assertEqual(recovered["status"], "CLOSED")
        self.assertEqual(recovered["result"], "WIN")
        self.assertEqual(len(recovered["pending_events"]), 4)

        self.assertTrue(
            all(
                event["notification_status"] == "SENT"
                for event in recovered["pending_events"]
            )
        )

    def test_failed_event_delivery_recovers_after_restart(self):
        record = self.register_signal()

        created_ms = PerformanceEngine.timestamp_ms(
            record["created_at"]
        )

        events = self.evaluate_candle(
            created_ms, 1, 106, 99
        )

        self.assertEqual(len(events), 1)

        self.bot.telegram.send_status.return_value = False
        self.bot.deliver_pending_notifications()

        pending = self.engine.pending_event_notifications()

        self.assertEqual(len(pending), 1)
        self.assertEqual(
            pending[0]["notification_status"],
            "PENDING",
        )

        restored = PerformanceEngine(self.filename)

        self.assertIsNone(restored.load_error)
        self.assertEqual(
            len(restored.pending_event_notifications()),
            1,
        )

        restarted_bot = self.make_bot(restored)
        restarted_bot.deliver_pending_notifications()

        self.assertEqual(
            restarted_bot.telegram.send_status.call_count,
            1,
        )

        self.assertEqual(
            restored.pending_event_notifications(),
            [],
        )

        saved_event = restored.records[0]["pending_events"][0]

        self.assertEqual(
            saved_event["notification_status"],
            "SENT",
        )

    def test_same_candle_stop_and_target_requires_manual_review(self):
        record = self.register_signal()

        created_ms = PerformanceEngine.timestamp_ms(
            record["created_at"]
        )

        events = self.evaluate_candle(
            created_ms, 1, 106, 94
        )

        self.assertEqual(len(events), 1)
        self.assertEqual(
            events[0]["event"],
            "REVIEW_REQUIRED",
        )

        self.bot.deliver_pending_notifications()

        saved = self.engine.records[0]

        self.assertEqual(saved["status"], "REVIEW_REQUIRED")
        self.assertEqual(
            saved["evaluation_status"],
            "AMBIGUOUS_SAME_CANDLE",
        )

        self.assertEqual(
            self.engine.pending_event_notifications(),
            [],
        )

        self.assertEqual(
            self.bot.telegram.send_status.call_count,
            1,
        )


if __name__ == "__main__":
    unittest.main(verbosity=2)
