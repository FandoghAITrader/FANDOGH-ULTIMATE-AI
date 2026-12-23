
import unittest
import pandas as pd

from market_data import INTERVALS, TIMEFRAME_MIN_CANDLES, validate_data


class MarketDataValidationTests(unittest.TestCase):
    def make_frame(self, interval, now_ms, count=None):
        step = INTERVALS[interval]
        count = count or TIMEFRAME_MIN_CANDLES[interval]
        latest_open = now_ms - step - 60_000
        times = [latest_open - step * i for i in reversed(range(count))]
        return pd.DataFrame({
            "time": times,
            "open": [100.0] * count,
            "high": [102.0] * count,
            "low": [99.0] * count,
            "close": [101.0] * count,
            "volume": [10.0] * count,
        })

    def test_accepts_fresh_closed_5m_candles(self):
        now = 2_000_000_000_000
        frame = self.make_frame("5m", now)
        result = validate_data(frame, "BTC/USD", "5m", now_ms=now)
        self.assertEqual(len(result), TIMEFRAME_MIN_CANDLES["5m"])

    def test_discards_unfinished_latest_candle(self):
        now = 2_000_000_000_000
        frame = self.make_frame("5m", now)
        frame.loc[len(frame)] = [now - 60_000, 100, 102, 99, 101, 10]
        result = validate_data(frame, "BTC/USD", "5m", now_ms=now)
        self.assertLess(int(result["time"].iloc[-1]) + INTERVALS["5m"], now)

    def test_rejects_stale_5m_data(self):
        now = 2_000_000_000_000
        frame = self.make_frame("5m", now)
        frame["time"] -= 11 * 60_000
        with self.assertRaisesRegex(ValueError, "stale 5m"):
            validate_data(frame, "BTC/USD", "5m", now_ms=now)

    def test_rejects_large_recent_candle_gap(self):
        now = 2_000_000_000_000
        frame = self.make_frame("5m", now, count=65)
        frame = frame.drop(index=[61, 62]).reset_index(drop=True)
        with self.assertRaisesRegex(ValueError, "gap in recent candles"):
            validate_data(frame, "BTC/USD", "5m", now_ms=now)

    def test_rejects_invalid_ohlc(self):
        now = 2_000_000_000_000
        frame = self.make_frame("5m", now)
        frame.loc[frame.index[-1], "high"] = 90
        with self.assertRaisesRegex(ValueError, "invalid OHLCV"):
            validate_data(frame, "BTC/USD", "5m", now_ms=now)

    def test_rejects_unsupported_interval(self):
        with self.assertRaisesRegex(ValueError, "Unsupported interval"):
            validate_data(pd.DataFrame(), "BTC/USD", "2m", now_ms=2_000_000_000_000)


if __name__ == "__main__":
    unittest.main()
