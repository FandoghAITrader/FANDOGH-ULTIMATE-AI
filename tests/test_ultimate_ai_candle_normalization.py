import unittest

import pandas as pd

from ultimate_ai import UltimateAI


class TestUltimateAICandleNormalization(unittest.TestCase):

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

    def test_valid_dataframe_is_normalized(self):
        result = UltimateAI.normalize_candles(
            self.make_candles()
        )

        self.assertEqual(len(result), 300)
        self.assertTrue(
            all(
                column in result.columns
                for column in UltimateAI.REQUIRED_COLUMNS
            )
        )

    def test_column_names_are_case_insensitive(self):
        candles = self.make_candles()
        candles.columns = [
            column.upper()
            for column in candles.columns
        ]

        result = UltimateAI.normalize_candles(candles)

        self.assertIn("open", result.columns)
        self.assertIn("close", result.columns)

    def test_missing_required_column_is_rejected(self):
        candles = self.make_candles().drop(columns=["volume"])

        with self.assertRaisesRegex(
            ValueError,
            "Missing candle columns",
        ):
            UltimateAI.normalize_candles(candles)

    def test_insufficient_candles_are_rejected(self):
        candles = self.make_candles(100)

        with self.assertRaisesRegex(
            ValueError,
            "At least 250",
        ):
            UltimateAI.normalize_candles(candles)

    def test_invalid_ohlc_structure_is_rejected(self):
        candles = self.make_candles()
        candles.loc[0, "high"] = candles.loc[0, "low"] - 1

        with self.assertRaisesRegex(
            ValueError,
            "Invalid OHLC candle structure",
        ):
            UltimateAI.normalize_candles(candles)

    def test_negative_volume_is_rejected(self):
        candles = self.make_candles()
        candles.loc[0, "volume"] = -1

        with self.assertRaisesRegex(
            ValueError,
            "Negative candle volume",
        ):
            UltimateAI.normalize_candles(candles)

    def test_duplicate_timestamps_keep_latest_record(self):
        candles = self.make_candles()

        duplicate = candles.iloc[[10]].copy()
        duplicate["close"] = 999

        candles = pd.concat(
            [candles, duplicate],
            ignore_index=True,
        )

        result = UltimateAI.normalize_candles(candles)

        self.assertEqual(len(result), 300)
        self.assertEqual(
            result.loc[10, "close"],
            999,
        )

    def test_unsorted_candles_are_sorted_by_time(self):
        candles = self.make_candles().sample(
            frac=1,
            random_state=42,
        )

        result = UltimateAI.normalize_candles(candles)

        self.assertTrue(
            result["time"].is_monotonic_increasing
        )


if __name__ == "__main__":
    unittest.main()
