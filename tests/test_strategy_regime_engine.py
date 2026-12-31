import unittest

import pandas as pd

from strategy_regime_engine import FakeBreakoutFilter, StrategyRegimeAdapter
from signal_validator import SignalValidator


def candles_for_breakout(direction="LONG", close=112.0, volume=200.0):
    rows = []
    for index in range(21):
        rows.append({
            "open": 100.0,
            "high": 110.0 if index < 20 else max(110.0, close),
            "low": 99.0,
            "close": 105.0 if index < 20 else close,
            "volume": 100.0 if index < 20 else volume,
        })
    if direction == "SHORT":
        for row in rows[:-1]:
            row.update({"open": 105.0, "high": 111.0, "low": 100.0, "close": 105.0})
        rows[-1].update({"open": 101.0, "high": 102.0, "low": min(100.0, close), "close": close})
    return pd.DataFrame(rows)


class FakeBreakoutFilterTests(unittest.TestCase):
    def setUp(self):
        self.engine = FakeBreakoutFilter()

    def test_confirms_close_and_relative_volume(self):
        result = self.engine.evaluate(candles_for_breakout(), "LONG", 2.0)
        self.assertTrue(result["confirmed"])
        self.assertEqual(result["status"], "CONFIRMED")

    def test_rejects_wick_without_close_confirmation(self):
        candles = candles_for_breakout(close=105.0, volume=250.0)
        candles.loc[candles.index[-1], "high"] = 115.0
        result = self.engine.evaluate(candles, "LONG", 2.0)
        self.assertFalse(result["confirmed"])
        self.assertIn("No completed-candle close", result["reasons"][0])

    def test_rejects_low_relative_volume(self):
        result = self.engine.evaluate(candles_for_breakout(volume=105.0), "LONG", 2.0)
        self.assertFalse(result["confirmed"])
        self.assertEqual(result["status"], "REJECTED")

    def test_fails_closed_when_atr_missing(self):
        result = self.engine.evaluate(candles_for_breakout(), "LONG", None)
        self.assertFalse(result["confirmed"])
        self.assertEqual(result["status"], "INVALID_DATA")

    def test_short_breakout_confirmation(self):
        result = self.engine.evaluate(candles_for_breakout("SHORT", close=98.0), "SHORT", 1.0)
        self.assertTrue(result["confirmed"])


class StrategyRegimeAdapterTests(unittest.TestCase):
    def setUp(self):
        self.engine = StrategyRegimeAdapter()

    def test_trending_regime_favors_trend_and_momentum(self):
        strategy = {
            "signal": "LONG", "long_score": 4, "short_score": 2,
            "long_votes": 2, "short_votes": 1,
            "strategies": [
                {"name": "TREND_FOLLOWING", "direction": "LONG",
                 "long_score": 2, "short_score": 0, "score": 2, "reasons": []},
                {"name": "MEAN_REVERSION", "direction": "SHORT",
                 "long_score": 0, "short_score": 2, "score": -2, "reasons": []},
            ],
        }
        result = self.engine.apply(strategy, {"status": "OK", "regime": "TRENDING"})
        rows = {row["name"]: row for row in result["strategies"]}
        self.assertGreater(rows["TREND_FOLLOWING"]["regime_weight"],
                           rows["MEAN_REVERSION"]["regime_weight"])
        self.assertEqual(result["signal"], "LONG")

    def test_regime_weighting_reports_raw_and_adjusted_scores(self):
        strategy = {
            "signal": "SHORT", "long_score": 1, "short_score": 3,
            "long_votes": 0, "short_votes": 1,
            "strategies": [
                {"name": "TREND_FOLLOWING", "direction": "SHORT",
                 "long_score": 1, "short_score": 3, "score": -3,
                 "reasons": ["Score breakdown: LONG 1.0 | SHORT 3.0"]},
            ],
        }
        result = self.engine.apply(
            strategy, {"status": "OK", "regime": "TRANSITIONAL"}
        )
        reasons = result["strategies"][0]["reasons"]
        self.assertIn("Score breakdown: LONG 1.0 | SHORT 3.0", reasons)
        self.assertTrue(any(
            "REGIME-ADJUSTED SCORE: LONG 1 | SHORT 2" in reason
            and "raw LONG 1.0" in reason
            and "raw SHORT 3.0" in reason
            and "weight 0.8" in reason
            for reason in reasons
        ))

    def test_range_disables_breakout_votes(self):
        strategy = {
            "signal": "LONG", "long_score": 2, "short_score": 0,
            "long_votes": 1, "short_votes": 0,
            "strategies": [
                {"name": "BREAKOUT", "direction": "LONG",
                 "long_score": 2, "short_score": 0, "score": 2, "reasons": []},
            ],
        }
        result = self.engine.apply(strategy, {"status": "OK", "regime": "RANGING"})
        self.assertEqual(result["signal"], "WAIT")
        self.assertEqual(result["long_votes"], 0)

    def test_compression_increases_breakout_weight_but_does_not_create_votes(self):
        strategy = {
            "signal": "LONG", "long_score": 2, "short_score": 0,
            "long_votes": 1, "short_votes": 0,
            "strategies": [
                {"name": "BREAKOUT", "direction": "LONG",
                 "long_score": 2, "short_score": 0, "score": 2, "reasons": []},
            ],
        }
        result = self.engine.apply(
            strategy,
            {"status": "OK", "regime": "VOLATILITY_COMPRESSION"},
        )
        self.assertEqual(result["signal"], "LONG")
        self.assertEqual(result["long_votes"], 1)
        self.assertEqual(
            result["strategies"][0]["regime_weight"],
            1.15,
        )

    def test_unknown_regime_preserves_original_directional_scores(self):
        strategy = {"signal": "LONG", "long_score": 3, "short_score": 1,
                    "long_votes": 1, "short_votes": 1, "strategies": []}
        result = self.engine.apply(strategy, {"status": "INSUFFICIENT_DATA",
                                              "regime": "UNKNOWN"})
        self.assertEqual(result["long_score"], 3)
        self.assertEqual(result["short_score"], 1)
        self.assertEqual(result["signal"], "LONG")


    def test_adapted_output_preserves_integer_validator_contract(self):
        rows = [
            {"name": "TREND_FOLLOWING", "direction": "LONG", "long_score": 2, "short_score": 0, "score": 2, "reasons": []},
            {"name": "MOMENTUM", "direction": "LONG", "long_score": 1, "short_score": 0, "score": 1, "reasons": []},
            {"name": "MEAN_REVERSION", "direction": "SHORT", "long_score": 0, "short_score": 2, "score": -2, "reasons": []},
            {"name": "BREAKOUT", "direction": "LONG", "long_score": 2, "short_score": 0, "score": 2, "reasons": []},
            {"name": "VOLUME_CONFIRMATION", "direction": "WAIT", "long_score": 0, "short_score": 0, "score": 0, "reasons": []},
        ]
        original = {"signal": "LONG", "long_score": 5, "short_score": 2,
                    "long_votes": 3, "short_votes": 1, "strategies": rows}
        adapted = self.engine.apply(original, {"status": "OK", "regime": "TRENDING"})
        errors = SignalValidator().validate_strategy_detailed(adapted)
        self.assertEqual(errors, [])


if __name__ == "__main__":
    unittest.main()
