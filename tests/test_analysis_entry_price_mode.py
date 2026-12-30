import unittest

from ultimate_ai import UltimateAI


class AnalysisEntryPriceModeTests(unittest.TestCase):
    def test_historical_paper_uses_completed_candle_without_live_quote(self):
        result = UltimateAI.resolve_analysis_entry_price(
            item={"paper_backtest_mode": True},
            main_timeframe_price=100.0,
            entry_timeframe_result={"price": 100.4},
            atr=1.0,
            direction="LONG",
        )
        self.assertEqual(result, 100.4)

    def test_historical_paper_keeps_one_atr_deviation_guard(self):
        with self.assertRaisesRegex(ValueError, "diverges too far"):
            UltimateAI.resolve_analysis_entry_price(
                item={"paper_backtest_mode": True},
                main_timeframe_price=100.0,
                entry_timeframe_result={"price": 101.01},
                atr=1.0,
                direction="LONG",
            )

    def test_live_paper_still_requires_fresh_directional_quote(self):
        with self.assertRaisesRegex(ValueError, "Fresh executable"):
            UltimateAI.resolve_analysis_entry_price(
                item={},
                main_timeframe_price=100.0,
                entry_timeframe_result={"price": 100.1},
                atr=1.0,
                direction="LONG",
            )

    def test_live_paper_uses_ask_for_long_and_bid_for_short(self):
        long_entry = UltimateAI.resolve_analysis_entry_price(
            item={
                "best_bid": 100.2,
                "best_ask": 100.3,
                "book_age_seconds": 2.0,
            },
            main_timeframe_price=100.0,
            entry_timeframe_result={"price": 100.1},
            atr=1.0,
            direction="LONG",
        )
        short_entry = UltimateAI.resolve_analysis_entry_price(
            item={
                "best_bid": 99.7,
                "best_ask": 99.8,
                "book_age_seconds": 2.0,
            },
            main_timeframe_price=100.0,
            entry_timeframe_result={"price": 99.9},
            atr=1.0,
            direction="SHORT",
        )
        self.assertEqual(long_entry, 100.3)
        self.assertEqual(short_entry, 99.7)


if __name__ == "__main__":
    unittest.main()
