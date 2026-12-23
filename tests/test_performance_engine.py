import json
import os
import tempfile
import time
import unittest

from performance_engine import PerformanceEngine


class PerformanceEngineTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.filename = os.path.join(self.temp_dir.name, "performance.json")
        self.engine = PerformanceEngine(filename=self.filename)

    def tearDown(self):
        self.temp_dir.cleanup()

    def register_long(self):
        return self.engine.register_signal({
            "market": "BTC/USD",
            "signal": "LONG",
            "strategy": "UNIT_TEST",
            "quality_score": 85,
            "risk": {
                "entry": 100.0,
                "stop_loss": 95.0,
                "take_profits": [105.0, 110.0, 115.0],
            },
        })

    def candle(self, high, low, stamp=None):
        # The candle starts shortly after registration, so its close is
        # safely later than the signal creation time.
        if stamp is None:
            stamp = int(time.time() * 1000) + 60_000
        return {"time": stamp, "high": high, "low": low}

    def test_signal_is_saved_and_reloaded(self):
        signal_id = self.register_long()
        self.assertEqual(signal_id, 1)

        reloaded = PerformanceEngine(filename=self.filename)
        self.assertEqual(len(reloaded.records), 1)
        self.assertEqual(reloaded.records[0]["status"], "OPEN")
        self.assertEqual(reloaded.records[0]["mode"], "PAPER_ONLY")

    def test_target_event_includes_price_and_candle_time(self):
        self.register_long()
        candle = self.candle(high=106.0, low=99.0)

        events = self.engine.evaluate_open_signals(
            "BTC/USD", [candle], interval_ms=300_000
        )

        target_events = [event for event in events if event["event"] == "TARGET_HIT"]
        self.assertEqual(len(target_events), 1)
        self.assertEqual(target_events[0]["level"], "TP1")
        self.assertEqual(target_events[0]["price"], 105.0)
        self.assertEqual(target_events[0]["candle_time"], candle["time"])

    def test_stop_loss_closes_signal_as_loss(self):
        self.register_long()
        events = self.engine.evaluate_open_signals(
            "BTC/USD", [self.candle(high=101.0, low=94.0)],
            interval_ms=300_000
        )

        self.assertTrue(any(event["event"] == "LOSS" for event in events))
        record = self.engine.records[0]
        self.assertEqual(record["status"], "CLOSED")
        self.assertEqual(record["result"], "LOSS")
        self.assertEqual(record["exit_price"], 95.0)

    def test_stop_and_target_in_same_candle_requires_review(self):
        self.register_long()
        events = self.engine.evaluate_open_signals(
            "BTC/USD", [self.candle(high=106.0, low=94.0)],
            interval_ms=300_000
        )

        self.assertTrue(any(event["event"] == "REVIEW_REQUIRED" for event in events))
        record = self.engine.records[0]
        self.assertEqual(record["status"], "REVIEW_REQUIRED")
        self.assertEqual(record["evaluation_status"], "AMBIGUOUS_SAME_CANDLE")

    def test_tp3_closes_signal_as_win(self):
        self.register_long()
        events = self.engine.evaluate_open_signals(
            "BTC/USD", [self.candle(high=116.0, low=99.0)],
            interval_ms=300_000
        )

        self.assertTrue(any(event["event"] == "WIN" for event in events))
        record = self.engine.records[0]
        self.assertEqual(record["status"], "CLOSED")
        self.assertEqual(record["result"], "WIN")
        self.assertEqual(record["exit_price"], 115.0)

    def test_same_candle_is_not_evaluated_twice(self):
        self.register_long()
        candle = self.candle(high=106.0, low=99.0)

        first_events = self.engine.evaluate_open_signals(
            "BTC/USD", [candle], interval_ms=300_000
        )
        second_events = self.engine.evaluate_open_signals(
            "BTC/USD", [candle], interval_ms=300_000
        )

        self.assertTrue(first_events)
        self.assertEqual(second_events, [])
        self.assertEqual(self.engine.records[0]["highest_target_hit"], 1)

    def test_candle_started_before_signal_is_ignored_even_if_it_closes_after_signal(self):
        self.register_long()
        record = self.engine.records[0]
        created_ms = self.engine.timestamp_ms(record["created_at"])

        # This candle starts before signal creation, but its five-minute
        # interval would close after the signal was registered.
        pre_signal_candle = self.candle(
            high=106.0,
            low=99.0,
            stamp=created_ms - 60_000,
        )

        events = self.engine.evaluate_open_signals(
            "BTC/USD", [pre_signal_candle], interval_ms=300_000
        )

        self.assertEqual(events, [])
        self.assertEqual(record["highest_target_hit"], 0)
        self.assertIsNone(record["last_evaluated_candle_time"])
        self.assertEqual(record["status"], "OPEN")

        # A candle that starts after signal creation is eligible.
        post_signal_candle = self.candle(
            high=106.0,
            low=99.0,
            stamp=created_ms + 1_000,
        )
        events = self.engine.evaluate_open_signals(
            "BTC/USD", [post_signal_candle], interval_ms=300_000
        )

        target_events = [event for event in events if event["event"] == "TARGET_HIT"]
        self.assertEqual(len(target_events), 1)
        self.assertEqual(target_events[0]["level"], "TP1")
        self.assertEqual(record["highest_target_hit"], 1)
        self.assertEqual(
            record["last_evaluated_candle_time"],
            post_signal_candle["time"],
        )


if __name__ == "__main__":
    unittest.main(verbosity=2)
