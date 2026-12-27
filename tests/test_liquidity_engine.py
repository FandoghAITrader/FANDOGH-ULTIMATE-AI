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

    def test_zero_average_volume_does_not_create_infinite_ratio(self):
        data = self.candles()
        data["volume"] = [0.0] * 30
        result = self.engine.analyze(data)
        self.assertIsNone(result["relative_volume"])
        self.assertFalse(result["volume_expansion"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
