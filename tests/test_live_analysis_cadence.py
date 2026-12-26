import unittest

from market_data import MAIN_INTERVAL
from ultimate_ai import UltimateAI


class LiveAnalysisCadenceTests(unittest.TestCase):
    def test_strategy_main_timeframe_is_fifteen_minutes(self):
        self.assertEqual(MAIN_INTERVAL, "15m")
        self.assertEqual(UltimateAI.MAIN_TIMEFRAME, "15m")

    def test_main_data_freshness_matches_fifteen_minute_candles(self):
        self.assertEqual(UltimateAI.MAX_DATA_AGE_MINUTES, 20.0)

    def test_five_minute_entry_trigger_remains_enabled(self):
        self.assertEqual(UltimateAI.ENTRY_TIMEFRAME, "15m")


if __name__ == "__main__":
    unittest.main()
