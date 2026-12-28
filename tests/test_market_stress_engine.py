import unittest
import numpy as np
import pandas as pd

from market_stress_engine import MarketStressEngine


class MarketStressEngineTests(unittest.TestCase):
    def setUp(self):
        self.engine = MarketStressEngine()

    @staticmethod
    def calm_candles():
        close = np.full(80, 100.0)
        return pd.DataFrame({
            "open": close.copy(),
            "high": close + 0.2,
            "low": close - 0.2,
            "close": close.copy(),
            "volume": np.full(80, 10.0),
        })

    def test_normal_market_is_allowed_without_risk_reduction(self):
        result = self.engine.analyze(self.calm_candles(), {})
        self.assertEqual(result["status"], "NORMAL")
        self.assertTrue(result["allow_new_signals"])
        self.assertEqual(result["risk_multiplier"], 1.0)

    def test_extreme_price_shock_halts_new_entries(self):
        data = self.calm_candles()
        data.loc[data.index[-1], ["open", "high", "low", "close"]] = [
            100.0, 110.0, 99.8, 109.0,
        ]
        result = self.engine.analyze(data, {})
        self.assertEqual(result["status"], "HALT")
        self.assertFalse(result["allow_new_signals"])
        self.assertIn("EXTREME_CLOSE_TO_CLOSE_SHOCK", result["reasons"])

    def test_wide_spread_reduces_risk(self):
        result = self.engine.analyze(
            self.calm_candles(),
            {"best_bid": 99.0, "best_ask": 101.0, "book_age_seconds": 2},
        )
        self.assertEqual(result["status"], "HALT")
        self.assertIn("EXTREME_ORDER_BOOK_SPREAD", result["reasons"])

    def test_elevated_funding_reduces_risk(self):
        result = self.engine.analyze(
            self.calm_candles(), {"funding_rate": 0.0015},
        )
        self.assertEqual(result["status"], "WATCH")
        self.assertEqual(result["risk_multiplier"], 0.5)

    def test_insufficient_history_is_cautious_not_normal(self):
        result = self.engine.analyze(self.calm_candles().tail(5), {})
        self.assertEqual(result["status"], "WATCH")
        self.assertLess(result["risk_multiplier"], 1.0)


    def test_production_mode_does_not_treat_missing_live_context_as_normal(self):
        engine = MarketStressEngine(require_live_context=True)
        result = engine.analyze(self.calm_candles(), {})
        self.assertEqual(result["status"], "WATCH")
        self.assertLess(result["risk_multiplier"], 1.0)
        self.assertIn("LIVE_ORDER_BOOK_CONTEXT_UNAVAILABLE", result["reasons"])
        self.assertIn("LIVE_FUNDING_CONTEXT_UNAVAILABLE", result["reasons"])

    def test_mark_price_basis_stress_reduces_risk(self):
        result = self.engine.analyze(
            self.calm_candles(), {"mark_basis_bps": 32.0},
        )
        self.assertEqual(result["status"], "WATCH")
        self.assertIn("ABNORMAL_MARK_PRICE_BASIS", result["reasons"])

    def test_extreme_depth_imbalance_reduces_risk(self):
        result = self.engine.analyze(
            self.calm_candles(), {"depth_imbalance_5": -0.91},
        )
        self.assertEqual(result["status"], "WATCH")
        self.assertIn("EXTREME_ORDER_BOOK_IMBALANCE", result["reasons"])

    def test_multi_candle_volatility_expansion_is_detected(self):
        data = self.calm_candles()
        rows = [
            [100.0, 101.0, 99.9, 100.5],
            [100.5, 101.5, 100.4, 101.0],
            [101.0, 102.0, 100.9, 101.5],
        ]
        for idx, row in zip(data.index[-3:], rows):
            data.loc[idx, ["open", "high", "low", "close"]] = row
        result = self.engine.analyze(data, {})
        self.assertIn("three_bar_range_ratio", result["metrics"])
        self.assertIn(
            "MULTI_CANDLE_VOLATILITY_EXPANSION",
            result["reasons"],
        )
        self.assertEqual(result["status"], "WATCH")

    def test_extreme_volume_with_price_shock_halts_entries(self):
        data = self.calm_candles()
        data.loc[data.index[-1], ["open", "high", "low", "close"]] = [
            100.0, 102.0, 99.8, 101.5,
        ]
        data.loc[data.index[-1], "volume"] = 100.0
        result = self.engine.analyze(data, {})
        self.assertEqual(result["status"], "HALT")
        self.assertIn(
            "EXTREME_VOLUME_CONFIRMED_PRICE_SHOCK",
            result["reasons"],
        )

    def test_volume_spike_without_price_shock_is_watch_not_halt(self):
        data = self.calm_candles()
        data.loc[data.index[-1], "volume"] = 50.0
        result = self.engine.analyze(data, {})
        self.assertEqual(result["status"], "WATCH")
        self.assertIn("ABNORMAL_FUTURES_VOLUME_SPIKE", result["reasons"])

    def test_expanded_rejection_wick_is_flagged(self):
        data = self.calm_candles()
        data.loc[data.index[-1], ["open", "high", "low", "close"]] = [
            100.0, 102.0, 99.8, 100.1,
        ]
        result = self.engine.analyze(data, {})
        self.assertIn(
            "EXPANDED_CANDLE_WITH_EXTREME_REJECTION_WICK",
            result["reasons"],
        )

    def test_invalid_configuration_rejected(self):
        with self.assertRaises(ValueError):
            MarketStressEngine(watch_shock_atr=5, halt_shock_atr=4)


if __name__ == "__main__":
    unittest.main(verbosity=2)
