import unittest

from entry_price_guard import resolve_entry_price


class EntryPriceGuardTests(unittest.TestCase):
    def test_uses_latest_entry_timeframe_price(self):
        result = resolve_entry_price(
            main_timeframe_price=100.0,
            entry_timeframe_result={"price": 100.4},
            atr=1.0,
        )
        self.assertEqual(result, 100.4)

    def test_historical_paper_reference_does_not_require_live_quote(self):
        # Historical PAPER uses the completed entry-timeframe candle as a
        # reference; the walk-forward engine supplies the next-candle-open fill.
        result = resolve_entry_price(
            main_timeframe_price=100.0,
            entry_timeframe_result={"price": 100.4},
            atr=1.0,
            direction=None,
            best_bid=None,
            best_ask=None,
            book_age_seconds=None,
        )
        self.assertEqual(result, 100.4)

    def test_long_uses_fresh_ask_instead_of_candle_close(self):
        result = resolve_entry_price(
            main_timeframe_price=100.0,
            entry_timeframe_result={"price": 100.1},
            atr=1.0,
            direction="LONG",
            best_bid=100.2,
            best_ask=100.3,
            book_age_seconds=2.0,
        )
        self.assertEqual(result, 100.3)

    def test_short_uses_fresh_bid_instead_of_candle_close(self):
        result = resolve_entry_price(
            main_timeframe_price=100.0,
            entry_timeframe_result={"price": 99.9},
            atr=1.0,
            direction="SHORT",
            best_bid=99.7,
            best_ask=99.8,
            book_age_seconds=2.0,
        )
        self.assertEqual(result, 99.7)

    def test_executable_quote_is_required_when_direction_is_supplied(self):
        with self.assertRaisesRegex(ValueError, "Fresh executable"):
            resolve_entry_price(
                main_timeframe_price=100.0,
                entry_timeframe_result={"price": 100.1},
                atr=1.0,
                direction="LONG",
                best_bid=None,
                best_ask=None,
                book_age_seconds=None,
            )

    def test_rejects_stale_executable_quote(self):
        with self.assertRaisesRegex(ValueError, "stale or invalid"):
            resolve_entry_price(
                main_timeframe_price=100.0,
                entry_timeframe_result={"price": 100.1},
                atr=1.0,
                direction="LONG",
                best_bid=100.0,
                best_ask=100.1,
                book_age_seconds=31.0,
            )

    def test_rejects_price_divergence_over_one_atr(self):
        with self.assertRaisesRegex(ValueError, "diverges too far"):
            resolve_entry_price(
                main_timeframe_price=100.0,
                entry_timeframe_result={"price": 101.01},
                atr=1.0,
            )

    def test_accepts_exactly_one_atr_divergence(self):
        result = resolve_entry_price(
            main_timeframe_price=100.0,
            entry_timeframe_result={"price": 101.0},
            atr=1.0,
        )
        self.assertEqual(result, 101.0)

    def test_rejects_missing_entry_price(self):
        with self.assertRaisesRegex(ValueError, "Missing entry timeframe price"):
            resolve_entry_price(
                main_timeframe_price=100.0,
                entry_timeframe_result={},
                atr=1.0,
            )

    def test_rejects_invalid_atr(self):
        with self.assertRaisesRegex(ValueError, "Invalid ATR"):
            resolve_entry_price(
                main_timeframe_price=100.0,
                entry_timeframe_result={"price": 100.2},
                atr=0,
            )

    def test_rejects_invalid_reference_price(self):
        with self.assertRaisesRegex(ValueError, "Invalid main timeframe price"):
            resolve_entry_price(
                main_timeframe_price=float("nan"),
                entry_timeframe_result={"price": 100.2},
                atr=1.0,
            )

    def test_rejects_invalid_deviation_limit(self):
        with self.assertRaisesRegex(ValueError, "Invalid maximum deviation"):
            resolve_entry_price(
                main_timeframe_price=100.0,
                entry_timeframe_result={"price": 100.2},
                atr=1.0,
                max_deviation_atr=0,
            )


if __name__ == "__main__":
    unittest.main()
