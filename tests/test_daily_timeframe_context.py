import unittest

from market_data import (
    INTERVALS,
    TIMEFRAME_MIN_CANDLES,
    TIMEFRAME_MAX_AGE_MINUTES,
)
from multi_timeframe import MultiTimeframeAnalyzer


class DailyTimeframeTests(unittest.TestCase):
    def test_daily_interval_has_explicit_validation_limits(self):
        self.assertEqual(INTERVALS["1d"], 86_400_000)
        self.assertEqual(TIMEFRAME_MIN_CANDLES["1d"], 60)
        self.assertEqual(TIMEFRAME_MAX_AGE_MINUTES["1d"], 1_560.0)

    @staticmethod
    def candles(rising=True, count=80):
        rows = []
        for i in range(count):
            close = 100.0 + i if rising else 200.0 - i
            rows.append({
                "open": close - 0.25,
                "high": close + 1.0,
                "low": close - 1.0,
                "close": close,
                "volume": 1000.0,
            })
        return rows

    def test_daily_trend_is_analyzed_without_becoming_a_directional_vote(self):
        data = {
            "1d": self.candles(rising=True),
            "4h": self.candles(rising=True),
            "1h": self.candles(rising=True),
            "15m": self.candles(rising=True),
            "5m": self.candles(rising=True),
        }

        result = MultiTimeframeAnalyzer().analyze(data)

        self.assertEqual(result["timeframes"]["1d"]["trend"], "BULLISH")
        self.assertEqual(result["directional_valid_timeframes"], 2)
        self.assertEqual(result["valid_timeframes"], 5)
        self.assertEqual(result["overall_trend"], "BULLISH")

    def test_missing_daily_data_does_not_invalidate_four_hour_and_hourly_votes(self):
        data = {
            "4h": self.candles(rising=True),
            "1h": self.candles(rising=True),
            "15m": self.candles(rising=True),
            "5m": self.candles(rising=True),
        }

        result = MultiTimeframeAnalyzer().analyze(data)

        self.assertEqual(result["directional_valid_timeframes"], 2)
        self.assertEqual(result["overall_trend"], "BULLISH")
        self.assertEqual(result["timeframes"]["1d"]["trend"], "INSUFFICIENT_DATA")


if __name__ == "__main__":
    unittest.main(verbosity=2)
