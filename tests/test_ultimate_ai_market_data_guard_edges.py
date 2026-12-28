import unittest
from unittest.mock import patch

import pandas as pd

from ultimate_ai import UltimateAI, TechnicalIndicators


class TestUltimateAIMarketDataGuardEdges(unittest.TestCase):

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

    def setUp(self):
        self.ai = UltimateAI.__new__(UltimateAI)

        self.item = {
            "candles": self.make_candles(),
            "age_minutes": 5.0,
            "data_source": "TOOBIT_PERPETUAL",
            "source_symbol": "BTC-SWAP-USDT",
            "trading_rules": {
                "symbol": "BTC-SWAP-USDT",
                "instrument_type": "USDT_PERPETUAL",
                "contract_multiplier": "0.001",
            },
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

    def assert_accepted_by_age_guard(self, age):
        self.item["age_minutes"] = age

        with patch.object(
            TechnicalIndicators,
            "calculate",
            side_effect=RuntimeError("AGE_GUARD_PASSED"),
        ) as calculate:

            with self.assertRaisesRegex(
                RuntimeError,
                "AGE_GUARD_PASSED",
            ):
                self.ai.analyze_market("BTC/USD", self.item)

            calculate.assert_called_once()

    def test_zero_age_is_accepted(self):
        self.assert_accepted_by_age_guard(0)

    def test_exact_maximum_age_is_accepted(self):
        self.assert_accepted_by_age_guard(20.0)

    def test_numeric_string_age_is_accepted(self):
        self.assert_accepted_by_age_guard("5")

    def test_age_just_above_maximum_is_rejected(self):
        self.assert_rejected_before_analysis(20.0001)

    def test_positive_infinity_is_rejected(self):
        self.assert_rejected_before_analysis(float("inf"))

    def test_negative_infinity_is_rejected(self):
        self.assert_rejected_before_analysis(float("-inf"))

    def test_invalid_string_age_is_rejected(self):
        self.assert_rejected_before_analysis("invalid")


if __name__ == "__main__":
    unittest.main(verbosity=2)
