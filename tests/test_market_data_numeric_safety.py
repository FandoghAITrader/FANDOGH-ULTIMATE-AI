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


    def test_rejects_missing_ohlcv_value_instead_of_dropping_candle(self):
        frame, now = self.make_frame()
        frame.loc[frame.index[-1], "close"] = float("nan")

        with self.assertRaisesRegex(ValueError, "missing candle values"):
            validate_data(frame, "BTC/USD", "5m", now_ms=now)

    def test_rejects_malformed_exchange_row_instead_of_silently_skipping(self):
        from market_data import _normalize_candle_rows

        rows = [
            [1_999_999_940_000, "100", "102", "99", "101", "10"],
            [1_999_999_945_000, "100", "102", "99", "NaN", "10"],
        ]

        with self.assertRaisesRegex(ValueError, "malformed Toobit candle row"):
            _normalize_candle_rows(rows, "BTC/USD")

if __name__ == "__main__":
    unittest.main(verbosity=2)
