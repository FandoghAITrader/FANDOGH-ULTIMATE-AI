import unittest

import pandas as pd

from liquidity_engine import LiquidityEngine


class LiquidityRelativeVolumeTests(unittest.TestCase):

    def setUp(self):
        self.engine = LiquidityEngine()

    @staticmethod
    def candles(with_volume=True, current_volume=20.0):
        data = {
            "high": [101.0] * 29 + [102.0],
            "low": [99.0] * 30,
            "close": [100.0] * 30,
        }
        if with_volume:
            data["volume"] = [10.0] * 29 + [current_volume]
        return pd.DataFrame(data)

    def test_invalid_close_outside_candle_range_fails_closed(self):
        data = self.candles()
        data.loc[data.index[-1], "close"] = 105.0

        result = self.engine.analyze(data)

        self.assertEqual(result["status"], "UNAVAILABLE")
        self.assertIn("Invalid OHLC candle structure", result["reasons"])

    def test_negative_volume_fails_closed(self):
        data = self.candles()
        data.loc[data.index[-1], "volume"] = -1.0

        result = self.engine.analyze(data)

        self.assertEqual(result["status"], "UNAVAILABLE")
        self.assertIn("Negative candle volume", result["reasons"])

    def test_relative_volume_is_reported_for_confirmed_volume(self):
        result = self.engine.analyze(self.candles())
        self.assertEqual(result["relative_volume"], 2.0)
        self.assertTrue(result["volume_expansion"])
        self.assertEqual(result["liquidity_sweep"], "HIGH_SWEEP")

    def test_missing_volume_is_unknown_not_zero(self):
        result = self.engine.analyze(self.candles(with_volume=False))
        self.assertIsNone(result["relative_volume"])
        self.assertFalse(result["volume_expansion"])

    def test_invalid_current_volume_is_unknown(self):
        result = self.engine.analyze(self.candles(current_volume=float("nan")))
        self.assertIsNone(result["relative_volume"])
        self.assertFalse(result["volume_expansion"])

    def test_sweep_quality_uses_prior_atr_and_reports_reclaim_strength(self):
        data = self.candles(current_volume=20.0)
        data.loc[data.index[-1], "high"] = 103.0
        data.loc[data.index[-1], "close"] = 100.5

        result = self.engine.analyze(data)

        self.assertEqual(result["liquidity_sweep"], "HIGH_SWEEP")
        self.assertGreater(result["buy_sweep_depth_atr"], 0)
        self.assertGreater(result["buy_reclaim_atr"], 0)
        self.assertEqual(result["sweep_quality"], "STRONG_CONFIRMED")
        self.assertEqual(result["close_location_in_range"], 0.375)

    def test_shallow_sweep_is_not_mislabeled_as_strong_reclaim(self):
        data = self.candles(current_volume=10.0)
        data.loc[data.index[-1], "high"] = 101.01
        data.loc[data.index[-1], "close"] = 100.999

        result = self.engine.analyze(data)

        self.assertEqual(result["liquidity_sweep"], "HIGH_SWEEP")
        self.assertEqual(result["sweep_quality"], "WEAK_RECLAIM")
        self.assertLess(result["buy_reclaim_atr"], 0.10)

    def test_zero_average_volume_does_not_create_infinite_ratio(self):
        data = self.candles()
        data["volume"] = [0.0] * 30
        result = self.engine.analyze(data)
        self.assertIsNone(result["relative_volume"])
        self.assertFalse(result["volume_expansion"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
