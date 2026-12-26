import unittest

import numpy as np
import pandas as pd

from indicators import TechnicalIndicators


class SessionVWAPTests(unittest.TestCase):

    def make_candles(self, include_time=True):
        periods = 250
        timestamps = pd.date_range(
            "2026-01-01T00:00:00Z",
            periods=periods,
            freq="h",
        )

        close = np.concatenate([
            np.linspace(100.0, 120.0, 240),
            np.array([200.0] * 10, dtype=float),
        ])

        data = {
            "open": close.copy(),
            "high": close + 1.0,
            "low": close - 1.0,
            "close": close.copy(),
            "volume": np.ones(periods, dtype=float),
        }

        if include_time:
            data["time"] = timestamps.astype("int64") // 10**6

        return pd.DataFrame(data)

    def test_vwap_resets_at_utc_day_boundary(self):
        candles = self.make_candles()

        result = TechnicalIndicators.calculate(candles)

        # The last session contains only the latest 10 candles,
        # all priced at 200. Previous sessions must not affect VWAP.
        self.assertAlmostEqual(result["vwap"], 200.0, places=8)

    def test_vwap_supports_second_timestamps(self):
        candles = self.make_candles()
        candles["time"] = candles["time"] // 1000

        result = TechnicalIndicators.calculate(candles)

        self.assertAlmostEqual(result["vwap"], 200.0, places=8)

    def test_invalid_timestamps_are_rejected(self):
        candles = self.make_candles()
        candles.loc[candles.index[-1], "time"] = np.nan

        with self.assertRaises(ValueError):
            TechnicalIndicators.calculate(candles)

    def test_timestamp_free_synthetic_data_remains_supported(self):
        candles = self.make_candles(include_time=False)

        result = TechnicalIndicators.calculate(candles)

        self.assertTrue(np.isfinite(result["vwap"]))
        self.assertGreater(result["vwap"], 100.0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
