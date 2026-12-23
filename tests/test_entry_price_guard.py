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
