import unittest

import pandas as pd

from ultimate_ai import UltimateAI


class TestUltimateAICandleNormalizationEdges(unittest.TestCase):

    def make_candles(self, count=300):
        rows = []

        for index in range(count):
            price = 100 + index * 0.1

            rows.append({
                "time": 1_700_000_000_000 + index * 900_000,
                "open": price,
                "high": price + 1,
                "low": price - 1,
                "close": price + 0.5,
                "volume": 10,
            })

        return pd.DataFrame(rows)

    def test_list_of_candle_dicts_is_accepted(self):
        candles = self.make_candles().to_dict("records")

        result = UltimateAI.normalize_candles(candles)

        self.assertEqual(len(result), 300)

    def test_tuple_of_candle_dicts_is_accepted(self):
        candles = tuple(
            self.make_candles().to_dict("records")
        )

        result = UltimateAI.normalize_candles(candles)

        self.assertEqual(len(result), 300)

    def test_invalid_collection_is_rejected(self):
        for candles in (None, "invalid", 123, {"open": 100}):
            with self.subTest(candles=type(candles).__name__):
                with self.assertRaisesRegex(
                    ValueError,
                    "Invalid candle collection",
                ):
                    UltimateAI.normalize_candles(candles)

    def test_non_numeric_ohlcv_rows_are_dropped(self):
        candles = self.make_candles()
        candles.loc[0, "close"] = "invalid"

        result = UltimateAI.normalize_candles(candles)

        self.assertEqual(len(result), 299)

    def test_nan_ohlcv_rows_are_dropped(self):
        candles = self.make_candles()
        candles.loc[0, "volume"] = float("nan")

        result = UltimateAI.normalize_candles(candles)

        self.assertEqual(len(result), 299)

    def test_insufficient_rows_after_cleaning_are_rejected(self):
        candles = self.make_candles(250)
        candles.loc[:0, "close"] = "invalid"

        with self.assertRaisesRegex(
            ValueError,
            "At least 250 valid",
        ):
            UltimateAI.normalize_candles(candles)

    def test_zero_ohlc_price_is_rejected(self):
        candles = self.make_candles()
        candles.loc[0, "close"] = 0

        with self.assertRaisesRegex(
            ValueError,
            "Invalid OHLC prices",
        ):
            UltimateAI.normalize_candles(candles)

    def test_negative_ohlc_price_is_rejected(self):
        candles = self.make_candles()
        candles.loc[0, "open"] = -1

        with self.assertRaisesRegex(
            ValueError,
            "Invalid OHLC prices",
        ):
            UltimateAI.normalize_candles(candles)

    def test_infinite_ohlcv_value_is_rejected_or_cleaned(self):
        candles = self.make_candles()
        candles.loc[0, "volume"] = float("inf")

        with self.assertRaises(ValueError):
            UltimateAI.normalize_candles(candles)

    def test_invalid_timestamp_rows_are_dropped(self):
        candles = self.make_candles()
        candles.loc[0, "time"] = "invalid"

        result = UltimateAI.normalize_candles(candles)

        self.assertEqual(len(result), 299)

    def test_insufficient_unique_timestamps_are_rejected(self):
        candles = self.make_candles()

        candles["time"] = 1_700_000_000_000

        with self.assertRaisesRegex(
            ValueError,
            "Insufficient unique candles",
        ):
            UltimateAI.normalize_candles(candles)

    def test_whitespace_in_column_names_is_normalized(self):
        candles = self.make_candles()
        candles.columns = [
            f" {column.upper()} "
            for column in candles.columns
        ]

        result = UltimateAI.normalize_candles(candles)

        self.assertIn("open", result.columns)
        self.assertIn("close", result.columns)


if __name__ == "__main__":
    unittest.main()
