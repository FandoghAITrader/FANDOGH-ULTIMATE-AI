
import unittest
from unittest.mock import patch

from opportunity_engine import OpportunityEngine


class OpportunityEngineTests(unittest.TestCase):

    @staticmethod
    def valid_indicators():
        return {
            "price": 100.0,
            "ema20": 105.0,
            "ema50": 103.0,
            "ema100": 101.0,
            "ema200": 98.0,
            "rsi": 62.0,
            "macd_hist": 1.5,
            "plus_di": 28.0,
            "minus_di": 15.0,
            "vwap": 99.0,
            "roc": 2.0,
            "adx": 30.0,
            "atr": 2.0,
        }

    @staticmethod
    def candles(count=250):
        return [
            {
                "open": 100.0,
                "high": 102.0,
                "low": 99.0,
                "close": 101.0,
                "volume": 10.0,
            }
            for _ in range(count)
        ]

    @patch(
        "opportunity_engine.TechnicalIndicators.calculate"
    )
    def test_evaluate_returns_expected_structure(
        self,
        calculate,
    ):
        calculate.return_value = self.valid_indicators()

        result = OpportunityEngine().evaluate(
            "BTC/USD",
            self.candles(),
        )

        self.assertIsInstance(result, dict)

        expected_keys = {
            "market",
            "bias",
            "status",
            "long_score",
            "short_score",
            "trend_strength",
            "price",
            "rsi",
            "adx",
            "atr",
            "reasons",
            "disclaimer",
        }

        self.assertTrue(expected_keys.issubset(result.keys()))
        self.assertEqual(result["market"], "BTC/USD")
        self.assertIn(
            result["bias"],
            ("BULLISH", "BEARISH", "NEUTRAL"),
        )

    @patch(
        "opportunity_engine.TechnicalIndicators.calculate"
    )
    def test_scores_are_bounded_between_zero_and_one_hundred(
        self,
        calculate,
    ):
        calculate.return_value = self.valid_indicators()

        result = OpportunityEngine().evaluate(
            "BTC/USD",
            self.candles(),
        )

        self.assertGreaterEqual(result["long_score"], 0)
        self.assertLessEqual(result["long_score"], 100)
        self.assertGreaterEqual(result["short_score"], 0)
        self.assertLessEqual(result["short_score"], 100)

    @patch(
        "opportunity_engine.TechnicalIndicators.calculate"
    )
    def test_insufficient_candles_are_rejected(
        self,
        calculate,
    ):
        with self.assertRaises(ValueError):
            OpportunityEngine().evaluate(
                "BTC/USD",
                self.candles(249),
            )

        calculate.assert_not_called()

    @patch(
        "opportunity_engine.TechnicalIndicators.calculate"
    )
    def test_invalid_market_data_is_rejected(
        self,
        calculate,
    ):
        calculate.side_effect = ValueError(
            "Invalid OHLCV data"
        )

        with self.assertRaises(ValueError):
            OpportunityEngine().evaluate(
                "BTC/USD",
                self.candles(),
            )

    @patch(
        "opportunity_engine.TechnicalIndicators.calculate"
    )
    def test_result_is_analysis_not_trade_signal(
        self,
        calculate,
    ):
        calculate.return_value = self.valid_indicators()

        result = OpportunityEngine().evaluate(
            "BTC/USD",
            self.candles(),
        )

        self.assertNotIn("entry", result)
        self.assertNotIn("stop_loss", result)
        self.assertNotIn("take_profit", result)
        self.assertNotIn("signal", result)

    @patch(
        "opportunity_engine.TechnicalIndicators.calculate"
    )
    def test_market_name_is_preserved(
        self,
        calculate,
    ):
        calculate.return_value = self.valid_indicators()

        result = OpportunityEngine().evaluate(
            "XAU/USD",
            self.candles(),
        )

        self.assertEqual(result["market"], "XAU/USD")


if __name__ == "__main__":
    unittest.main(verbosity=2)
