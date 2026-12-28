import unittest

import numpy as np
import pandas as pd

from market_regime_engine import MarketRegimeEngine


class MarketRegimeEngineTests(unittest.TestCase):

    def setUp(self):
        self.engine = MarketRegimeEngine()

    @staticmethod
    def candles(close, spread=0.5):
        close = np.asarray(close, dtype=float)
        return pd.DataFrame({
            "high": close + spread,
            "low": close - spread,
            "close": close,
        })

    def test_classifies_directional_trend_when_independent_evidence_aligns(self):
        close = np.linspace(100.0, 130.0, 80)
        result = self.engine.analyze(
            self.candles(close),
            {
                "adx": 32.0,
                "ema20": 128.0,
                "ema50": 124.0,
                "ema200": 115.0,
                "plus_di": 35.0,
                "minus_di": 12.0,
            },
        )
        self.assertEqual(result["status"], "OK")
        self.assertEqual(result["regime"], "TRENDING")
        self.assertEqual(result["direction"], "BULLISH")
        self.assertGreaterEqual(result["trend_efficiency"], 0.35)

    def test_classifies_compressed_low_efficiency_market_as_range(self):
        close = 100.0 + 0.08 * np.sin(np.arange(80) * 1.7)
        result = self.engine.analyze(
            self.candles(close, spread=0.15),
            {
                "adx": 11.0,
                "ema20": 100.01,
                "ema50": 100.00,
                "ema200": 99.99,
                "plus_di": 18.0,
                "minus_di": 17.0,
            },
        )
        self.assertEqual(result["regime"], "RANGING")
        self.assertEqual(result["direction"], "UNKNOWN")

    def test_detects_atr_expansion_as_high_volatility(self):
        close = np.full(80, 100.0)
        data = self.candles(close, spread=0.1)
        data.loc[data.index[-1], "high"] = 110.0
        data.loc[data.index[-1], "low"] = 90.0
        result = self.engine.analyze(
            data,
            {
                "adx": 30.0,
                "ema20": 101.0,
                "ema50": 100.5,
                "ema200": 99.0,
                "plus_di": 30.0,
                "minus_di": 10.0,
            },
        )
        self.assertEqual(result["regime"], "HIGH_VOLATILITY")
        self.assertGreaterEqual(result["atr_ratio"], 1.8)

    def test_detects_volatility_compression_after_contraction(self):
        phase_one = 100.0 + 1.2 * np.sin(np.arange(50) * 1.5)
        phase_two = 100.0 + 0.1 * np.sin(np.arange(30) * 1.5)
        close = np.concatenate([phase_one, phase_two])
        result = self.engine.analyze(
            self.candles(close, spread=0.1),
            {
                "adx": 12.0,
                "ema20": 100.01,
                "ema50": 100.00,
                "ema200": 99.99,
                "plus_di": 18.0,
                "minus_di": 17.0,
            },
        )
        self.assertEqual(result["status"], "OK")
        self.assertEqual(result["regime"], "VOLATILITY_COMPRESSION")
        self.assertEqual(result["direction"], "UNKNOWN")
        self.assertEqual(result["volatility_state"], "COMPRESSED")
        self.assertLessEqual(result["atr_ratio"], 0.75)

    def test_regime_transition_diagnostics_are_present_and_not_probability(self):
        close = np.concatenate([
            100.0 + 0.08 * np.sin(np.arange(55) * 1.7),
            100.0 + np.linspace(0.0, 18.0, 25),
        ])
        result = self.engine.analyze(
            self.candles(close, spread=0.25),
            {
                "adx": 27.0,
                "ema20": 116.0,
                "ema50": 112.0,
                "ema200": 105.0,
                "plus_di": 34.0,
                "minus_di": 11.0,
            },
        )
        self.assertIn("transition_state", result)
        self.assertIn("transition_direction", result)
        self.assertIn("transition_strength", result)
        self.assertIn("adx_delta_5_candles", result["transition_metrics"])
        self.assertNotIn("probability", result)
        self.assertNotIn("risk_multiplier", result)

    def test_insufficient_transition_history_is_explicit(self):
        close = np.linspace(100.0, 110.0, 80)
        data = self.candles(close)
        atr = pd.Series(np.full(len(data), 0.5), index=data.index)
        transition = self.engine._transition_diagnostics(
            data, atr, "TRENDING"
        )
        self.assertEqual(
            transition["transition_state"], "INSUFFICIENT_HISTORY"
        )
        self.assertEqual(transition["transition_direction"], "UNKNOWN")

    def test_missing_or_insufficient_data_is_unknown_not_fabricated(self):
        result = self.engine.analyze(
            self.candles(np.linspace(100.0, 110.0, 20)),
            {"adx": 30.0},
        )
        self.assertEqual(result["status"], "INSUFFICIENT_DATA")
        self.assertEqual(result["regime"], "UNKNOWN")

    def test_invalid_configuration_is_rejected(self):
        with self.assertRaises(ValueError):
            MarketRegimeEngine(trend_adx=10, range_adx=16)


if __name__ == "__main__":
    unittest.main(verbosity=2)
