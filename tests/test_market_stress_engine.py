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

    def test_invalid_configuration_rejected(self):
        with self.assertRaises(ValueError):
            MarketStressEngine(watch_shock_atr=5, halt_shock_atr=4)


if __name__ == "__main__":
    unittest.main(verbosity=2)
