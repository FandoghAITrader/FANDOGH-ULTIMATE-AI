import unittest
from unittest.mock import Mock, patch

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

    def test_verified_futures_instrument_context_is_forwarded_to_lifecycle(self):
        self.ai.performance = Mock()
        self.ai.deliver_pending_notifications = Mock()
        context = {
            "data_source": "TOOBIT_PERPETUAL",
            "contract_symbol": "BTC-SWAP-USDT",
            "instrument_type": "USDT_PERPETUAL",
            "contract_multiplier": "0.001",
        }

        self.ai.evaluate_market_performance(
            "BTC/USD",
            self.make_candles(),
            timeframe="1h",
            instrument_context=context,
        )

        kwargs = self.ai.performance.evaluate_open_signals.call_args.kwargs
        expected_context = dict(context)
        expected_context["atr"] = TechnicalIndicators.calculate(
            self.make_candles()
        ).get("atr")
        self.assertEqual(kwargs["market"], "BTC/USD")
        self.assertEqual(kwargs["timeframe"], "1h")
        self.assertEqual(kwargs["instrument_context"], expected_context)
        self.assertNotIn("atr", context)
        self.ai.deliver_pending_notifications.assert_called_once()

    def test_spot_instrument_is_rejected_before_indicator_analysis(self):
        self.item.update({
            "data_source": "TOOBIT_SPOT",
            "source_symbol": "BTCUSDT",
            "trading_rules": {
                "symbol": "BTCUSDT",
                "instrument_type": "SPOT",
                "contract_multiplier": 1.0,
            },
        })
        with patch.object(TechnicalIndicators, "calculate") as calculate:
            with self.assertRaisesRegex(ValueError, "exact Toobit USDT perpetual"):
                self.ai.analyze_market("BTC/USD", self.item)
            calculate.assert_not_called()

    def test_wrong_perpetual_contract_symbol_is_rejected(self):
        self.item["source_symbol"] = "BTCUSDT"
        with patch.object(TechnicalIndicators, "calculate") as calculate:
            with self.assertRaisesRegex(ValueError, "exact Toobit USDT perpetual"):
                self.ai.analyze_market("BTC/USD", self.item)
            calculate.assert_not_called()

    def test_missing_contract_multiplier_is_rejected(self):
        self.item["trading_rules"]["contract_multiplier"] = None
        with patch.object(TechnicalIndicators, "calculate") as calculate:
            with self.assertRaisesRegex(ValueError, "multiplier is missing or invalid"):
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
