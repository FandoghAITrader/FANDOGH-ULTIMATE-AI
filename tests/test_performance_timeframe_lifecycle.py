import os
import tempfile
import unittest

from performance_engine import PerformanceEngine


class PerformanceTimeframeLifecycleTests(unittest.TestCase):

    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.filename = os.path.join(
            self.temp_dir.name, "performance.json"
        )
        self.engine = PerformanceEngine(self.filename)

    def tearDown(self):
        self.temp_dir.cleanup()

    def register_position(self, timeframe):
        signal_id = self.engine.register_signal({
            "market": "BTC/USD",
            "direction": "LONG",
            "timeframe": timeframe,
            "entry": 100,
            "stop_loss": 95,
            "take_profits": [105, 110, 115],
            "confidence": 85,
        })
        return next(
            item for item in self.engine.records
            if item["id"] == signal_id
        )

    @staticmethod
    def future_candle(record, offset_ms=60_000, high=106, low=99):
        created_ms = PerformanceEngine.timestamp_ms(
            record["created_at"]
        )
        return {
            "time": created_ms + offset_ms,
            "high": high,
            "low": low,
        }

    def test_evaluation_isolated_to_requested_timeframe(self):
        one_hour = self.register_position("1h")
        four_hour = self.register_position("4h")

        candle = self.future_candle(one_hour)
        events = self.engine.evaluate_open_signals(
            market="BTC/USD",
            candles=[candle],
            timeframe="1h",
        )

        self.assertEqual(
            [event["level"] for event in events],
            ["TP1"],
        )
        self.assertEqual(one_hour["highest_target_hit"], 1)
        self.assertEqual(one_hour["status"], "OPEN")
        self.assertEqual(four_hour["highest_target_hit"], 0)
        self.assertIsNone(
            four_hour.get("last_evaluated_candle_time")
        )

    def test_replaying_same_candle_cannot_upgrade_target_progress(self):
        position = self.register_position("1h")
        candle = self.future_candle(position, high=106)

        first_events = self.engine.evaluate_open_signals(
            "BTC/USD", [candle], timeframe="1h"
        )
        replay_events = self.engine.evaluate_open_signals(
            "BTC/USD",
            [{**candle, "high": 112}],
            timeframe="1h",
        )

        self.assertEqual(
            [event["level"] for event in first_events],
            ["TP1"],
        )
        self.assertEqual(replay_events, [])
        self.assertEqual(position["highest_target_hit"], 1)
        self.assertEqual(position["evaluation_status"], "TP1_TOUCHED")
        self.assertEqual(
            len(self.engine.pending_event_notifications()),
            1,
        )

    def test_newer_candle_advances_progress_once(self):
        position = self.register_position("4h")
        first = self.future_candle(position, high=106)
        second = {
            **first,
            "time": first["time"] + 4 * 60 * 60 * 1000,
            "high": 112,
        }

        first_events = self.engine.evaluate_open_signals(
            "BTC/USD", [first], timeframe="4h"
        )
        second_events = self.engine.evaluate_open_signals(
            "BTC/USD", [first, second], timeframe="4h"
        )
        replay_events = self.engine.evaluate_open_signals(
            "BTC/USD", [first, second], timeframe="4h"
        )

        self.assertEqual(
            [event["level"] for event in first_events],
            ["TP1"],
        )
        self.assertEqual(
            [event["level"] for event in second_events],
            ["TP2"],
        )
        self.assertEqual(replay_events, [])
        self.assertEqual(position["highest_target_hit"], 2)
        self.assertEqual(position["evaluation_status"], "TP2_TOUCHED")
        pending = self.engine.pending_event_notifications()
        self.assertEqual(
            [event["level"] for event in pending],
            ["TP1", "TP2"],
        )


if __name__ == "__main__":
    unittest.main(verbosity=2)
