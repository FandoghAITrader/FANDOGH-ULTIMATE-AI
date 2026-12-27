import unittest

from market_data import MAIN_INTERVAL
from ultimate_ai import UltimateAI


class LiveAnalysisCadenceTests(unittest.TestCase):
    def test_strategy_main_timeframe_is_fifteen_minutes(self):
        self.assertEqual(MAIN_INTERVAL, "15m")
        self.assertEqual(UltimateAI.MAIN_TIMEFRAME, "15m")

    def test_main_data_freshness_matches_fifteen_minute_candles(self):
        self.assertEqual(UltimateAI.MAX_DATA_AGE_MINUTES, 20.0)

    def test_four_hour_signal_uses_one_hour_entry_confirmation(self):
        self.assertEqual(UltimateAI.TIMEFRAME_ENTRY_MAP["4h"], "1h")
        self.assertEqual(UltimateAI.TIMEFRAME_TRIGGER_MAP["4h"], "15m")

    def test_one_hour_signal_uses_fifteen_minute_entry_and_five_minute_trigger(self):
        self.assertEqual(UltimateAI.TIMEFRAME_ENTRY_MAP["1h"], "15m")
        self.assertEqual(UltimateAI.TIMEFRAME_TRIGGER_MAP["1h"], "5m")


if __name__ == "__main__":
    unittest.main()
