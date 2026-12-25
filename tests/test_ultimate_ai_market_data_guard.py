import unittest
from unittest.mock import patch

import pandas as pd

from ultimate_ai import UltimateAI, TechnicalIndicators


class TestUltimateAIMarketDataGuard(unittest.TestCase):

    def make_candles(self, count=300):
        rows = []

        for index in range(count):
            price = 100 + index * 0.1

            rows.append({
                "time": 1_700_000_000_000 + index * 3_600_000,
                "open": price,
                "high": price + 1,
                "low": price - 1,
                "close": price + 0.5,
                "volume": 10,
            })

        return pd.DataFrame(rows)

    def setUp(self):
        self.ai = UltimateAI.__new__(UltimateAI)

        self.item = {
            "candles": self.make_candles(),
            "age_minutes": 5.0,
        }

    def assert_rejected_before_analysis(self, age):
        self.item["age_minutes"] = age

        with patch.object(
            TechnicalIndicators,
            "calculate",
        ) as calculate:

            with self.assertRaisesRegex(
                ValueError,
                "Invalid market data age|Market data is stale",
            ):
                self.ai.analyze_market("BTC/USD", self.item)

            calculate.assert_not_called()

    def test_stale_market_data_is_rejected(self):
        self.assert_rejected_before_analysis(81.0)

    def test_negative_market_data_age_is_rejected(self):
        self.assert_rejected_before_analysis(-1.0)

    def test_missing_market_data_age_is_rejected(self):
        self.assert_rejected_before_analysis(None)

    def test_boolean_market_data_age_is_rejected(self):
        self.assert_rejected_before_analysis(True)

    def test_non_finite_market_data_age_is_rejected(self):
        self.assert_rejected_before_analysis(float("nan"))


if __name__ == "__main__":
    unittest.main()
