import unittest
import pandas as pd

from market_data import INTERVALS, TIMEFRAME_MIN_CANDLES, validate_data


class MarketDataNumericSafetyTests(unittest.TestCase):

    def make_frame(self):
        now = 2_000_000_000_000
        interval = "5m"
        step = INTERVALS[interval]
        count = TIMEFRAME_MIN_CANDLES[interval]

        latest_open = now - step - 60_000
        times = [
            latest_open - step * i
            for i in reversed(range(count))
        ]

        frame = pd.DataFrame({
            "time": times,
            "open": [100.0] * count,
            "high": [102.0] * count,
            "low": [99.0] * count,
            "close": [101.0] * count,
            "volume": [10.0] * count,
        })

        return frame, now

    def test_rejects_infinite_open(self):
        frame, now = self.make_frame()
        frame.loc[frame.index[-1], "open"] = float("inf")

        with self.assertRaisesRegex(ValueError, "non-finite"):
            validate_data(frame, "BTC/USD", "5m", now_ms=now)

    def test_rejects_infinite_high(self):
        frame, now = self.make_frame()
        frame.loc[frame.index[-1], "high"] = float("inf")

        with self.assertRaisesRegex(ValueError, "non-finite"):
            validate_data(frame, "BTC/USD", "5m", now_ms=now)

    def test_rejects_infinite_low(self):
        frame, now = self.make_frame()
        frame.loc[frame.index[-1], "low"] = float("-inf")

        with self.assertRaisesRegex(ValueError, "non-finite"):
            validate_data(frame, "BTC/USD", "5m", now_ms=now)

    def test_rejects_infinite_close(self):
        frame, now = self.make_frame()
        frame.loc[frame.index[-1], "close"] = float("inf")

        with self.assertRaisesRegex(ValueError, "non-finite"):
            validate_data(frame, "BTC/USD", "5m", now_ms=now)

    def test_rejects_infinite_volume(self):
        frame, now = self.make_frame()
        frame.loc[frame.index[-1], "volume"] = float("inf")

        with self.assertRaisesRegex(ValueError, "non-finite"):
            validate_data(frame, "BTC/USD", "5m", now_ms=now)

    def test_rejects_infinite_timestamp(self):
        frame, now = self.make_frame()
        frame.loc[frame.index[-1], "time"] = float("inf")

        with self.assertRaisesRegex(ValueError, "non-finite"):
            validate_data(frame, "BTC/USD", "5m", now_ms=now)


if __name__ == "__main__":
    unittest.main(verbosity=2)
