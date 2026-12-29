import os
import tempfile
import unittest

from performance_engine import PerformanceEngine


class PerformanceDirectionalOutcomesTests(unittest.TestCase):

    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.filename = os.path.join(
            self.temp_dir.name,
            "performance.json",
        )
        self.engine = PerformanceEngine(self.filename)

    def tearDown(self):
        self.temp_dir.cleanup()

    def register_signal(self, direction):
        number = len(self.engine.records) + 1
        market = f"TEST-MARKET-{number}"

        if direction == "LONG":
            risk = {
                "entry": 100,
                "stop_loss": 95,
                "take_profits": [105, 110, 115],
            }
        else:
            risk = {
                "entry": 100,
                "stop_loss": 105,
                "take_profits": [95, 90, 85],
            }

        signal_id = self.engine.register_signal({
            "market": market,
            "signal": direction,
            "strategy": "DIRECTIONAL_OUTCOME_TEST",
            "quality_score": 80,
            "risk": risk,
        })

        record = next(
            item for item in self.engine.records
            if item["id"] == signal_id
        )

        created_ms = PerformanceEngine.timestamp_ms(
            record["created_at"]
        )

        return record, created_ms

    def evaluate(self, market, created_ms, offset, high, low):
        return self.engine.evaluate_open_signals(
            market=market,
            candles=[{
                "time": created_ms + offset * 300000,
                "open": max(low, min(100, high)),
                "high": high,
                "low": low,
            }],
        )

    def test_short_signal_reaches_all_targets_and_closes_win(self):
        record, created_ms = self.register_signal("SHORT")
        market = record["market"]

        first = self.evaluate(
            market, created_ms, 1, 99, 94
        )
        self.assertEqual(first[0]["level"], "TP1")

        second = self.evaluate(
            market, created_ms, 2, 94, 89
        )
        self.assertEqual(second[0]["level"], "TP2")

        third = self.evaluate(
            market, created_ms, 3, 89, 84
        )

        self.assertEqual(
            [(e["event"], e.get("level")) for e in third],
            [
                ("TARGET_HIT", "TP3"),
                ("WIN", "TP3"),
            ],
        )

        self.assertEqual(record["direction"], "SHORT")
        self.assertEqual(record["status"], "CLOSED")
        self.assertEqual(record["result"], "WIN")
        self.assertEqual(record["highest_target_hit"], 3)
        self.assertEqual(record["exit_price"], 85.0)

        self.assertEqual(
            len(self.engine.pending_event_notifications()),
            4,
        )

        restored = PerformanceEngine(self.filename)

        self.assertIsNone(restored.load_error)
        self.assertEqual(restored.records[0]["result"], "WIN")
        self.assertEqual(
            restored.records[0]["highest_target_hit"],
            3,
        )

    def test_short_signal_stop_only_closes_loss(self):
        record, created_ms = self.register_signal("SHORT")

        events = self.evaluate(
            record["market"], created_ms, 1, 106, 99
        )

        self.assertEqual(
            [(e["event"], e.get("level")) for e in events],
            [("LOSS", "STOP_LOSS")],
        )

        self.assertEqual(record["status"], "CLOSED")
        self.assertEqual(record["result"], "LOSS")
        self.assertEqual(record["highest_target_hit"], 0)
        self.assertEqual(record["exit_price"], 105.0)

    def test_long_target_then_stop_closes_mixed(self):
        record, created_ms = self.register_signal("LONG")
        market = record["market"]

        first = self.evaluate(
            market, created_ms, 1, 106, 99
        )

        self.assertEqual(first[0]["level"], "TP1")
        self.assertEqual(record["highest_target_hit"], 1)
        self.assertEqual(record["status"], "OPEN")

        # Stop is touched without touching another target.
        second = self.evaluate(
            market, created_ms, 2, 104, 94
        )

        self.assertEqual(
            [(e["event"], e.get("level")) for e in second],
            [("MIXED", "STOP_LOSS")],
        )

        self.assertEqual(record["status"], "CLOSED")
        self.assertEqual(record["result"], "MIXED")
        self.assertEqual(record["highest_target_hit"], 1)
        self.assertEqual(record["exit_price"], 95.0)

    def test_outcomes_are_counted_and_persisted_correctly(self):

        # SHORT WIN
        win_record, win_time = self.register_signal("SHORT")
        win_market = win_record["market"]

        self.evaluate(win_market, win_time, 1, 99, 94)
        self.evaluate(win_market, win_time, 2, 94, 89)
        self.evaluate(win_market, win_time, 3, 89, 84)

        # SHORT LOSS
        loss_record, loss_time = self.register_signal("SHORT")

        self.evaluate(
            loss_record["market"],
            loss_time,
            1,
            106,
            99,
        )

        # LONG MIXED
        mixed_record, mixed_time = self.register_signal("LONG")
        mixed_market = mixed_record["market"]

        self.evaluate(mixed_market, mixed_time, 1, 106, 99)
        self.evaluate(mixed_market, mixed_time, 2, 104, 94)

        stats = self.engine.statistics()

        self.assertEqual(stats["total_signals"], 3)
        self.assertEqual(stats["closed_signals"], 3)
        self.assertEqual(stats["open_signals"], 0)

        self.assertEqual(stats["wins"], 1)
        self.assertEqual(stats["losses"], 1)
        self.assertEqual(stats["mixed"], 1)
        self.assertEqual(stats["breakeven"], 0)

        self.assertAlmostEqual(
            stats["win_rate_percent"],
            33.33,
        )

        restored = PerformanceEngine(self.filename)
        restored_stats = restored.statistics()

        self.assertEqual(restored_stats["wins"], 1)
        self.assertEqual(restored_stats["losses"], 1)
        self.assertEqual(restored_stats["mixed"], 1)
        self.assertEqual(restored_stats["closed_signals"], 3)


if __name__ == "__main__":
    unittest.main(verbosity=2)
