import unittest

import pandas as pd

from ultimate_ai import UltimateAI


class TestUltimateAICandlePriceSafety(unittest.TestCase):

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

    def test_zero_volume_is_accepted(self):
        candles = self.make_candles()
        candles.loc[0, "volume"] = 0

        result = UltimateAI.normalize_candles(candles)

        self.assertEqual(len(result), 300)
        self.assertEqual(result.loc[0, "volume"], 0)

    def test_small_positive_prices_are_accepted(self):
        candles = self.make_candles()

        candles.loc[0, ["open", "high", "low", "close"]] = [
            0.0001,
            0.0003,
            0.00005,
            0.0002,
        ]

        result = UltimateAI.normalize_candles(candles)

        self.assertEqual(len(result), 300)

    def test_high_below_open_is_rejected(self):
        candles = self.make_candles()
        candles.loc[0, "high"] = candles.loc[0, "open"] - 0.1

        with self.assertRaisesRegex(
            ValueError,
            "Invalid OHLC candle structure",
        ):
            UltimateAI.normalize_candles(candles)

    def test_high_below_close_is_rejected(self):
        candles = self.make_candles()
        candles.loc[0, "high"] = candles.loc[0, "close"] - 0.1

        with self.assertRaisesRegex(
            ValueError,
            "Invalid OHLC candle structure",
        ):
            UltimateAI.normalize_candles(candles)

    def test_low_above_open_is_rejected(self):
        candles = self.make_candles()
        candles.loc[0, "low"] = candles.loc[0, "open"] + 0.1

        with self.assertRaisesRegex(
            ValueError,
            "Invalid OHLC candle structure",
        ):
            UltimateAI.normalize_candles(candles)

    def test_low_above_close_is_rejected(self):
        candles = self.make_candles()
        candles.loc[0, "low"] = candles.loc[0, "close"] + 0.1

        with self.assertRaisesRegex(
            ValueError,
            "Invalid OHLC candle structure",
        ):
            UltimateAI.normalize_candles(candles)

    def test_infinite_ohlc_values_are_rejected(self):
        for column in ("open", "high", "low", "close"):
            with self.subTest(column=column):
                candles = self.make_candles()
                candles.loc[0, column] = float("inf")

                with self.assertRaisesRegex(
                    ValueError,
                    "Non-finite candle values",
                ):
                    UltimateAI.normalize_candles(candles)

    def test_negative_infinite_volume_is_rejected(self):
        candles = self.make_candles()
        candles.loc[0, "volume"] = float("-inf")

        with self.assertRaisesRegex(
            ValueError,
            "Non-finite candle values",
        ):
            UltimateAI.normalize_candles(candles)

    def test_extremely_large_finite_price_is_accepted(self):
        candles = self.make_candles()
        candles.loc[0, ["open", "high", "low", "close"]] = [
            1e100,
            1.1e100,
            0.9e100,
            1.05e100,
        ]

        result = UltimateAI.normalize_candles(candles)

        self.assertEqual(len(result), 300)


if __name__ == "__main__":
    unittest.main()
