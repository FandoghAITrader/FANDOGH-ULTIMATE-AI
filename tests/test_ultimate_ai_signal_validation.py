import unittest
from unittest.mock import Mock, patch

from ultimate_ai import UltimateAI
from signal_validator import SignalValidator
from indicators import TechnicalIndicators


class UltimateAISignalValidationIntegrationTests(unittest.TestCase):

    def setUp(self):
        self.ai = UltimateAI.__new__(UltimateAI)
        self.ai.validator = SignalValidator()
        self.ai.strategy_engine = Mock()
        self.ai.signal_engine = Mock()

        self.item = {
            "candles": object(),
            "age_minutes": 5.0,
            "data_source": "TOOBIT_PERPETUAL",
            "source_symbol": "BTC-SWAP-USDT",
            "trading_rules": {
                "symbol": "BTC-SWAP-USDT",
                "instrument_type": "USDT_PERPETUAL",
                "contract_multiplier": "0.001",
            },
        }

    @staticmethod
    def valid_indicators():
        return {
            "price": 100,
            "rsi": 55,
            "ema20": 99,
            "ema50": 98,
            "ema100": 97,
            "ema200": 96,
            "atr": 2,
            "macd": 1.5,
            "macd_signal": 1.0,
            "macd_hist": 0.5,
            "bb_upper": 110,
            "bb_middle": 100,
            "bb_lower": 90,
            "stoch_k": 60,
            "stoch_d": 55,
            "vwap": 100,
        }

    @staticmethod
    def valid_strategy():
        names = (
            "TREND_FOLLOWING",
            "MOMENTUM",
            "MEAN_REVERSION",
            "BREAKOUT",
            "VOLUME_CONFIRMATION",
        )

        return {
            "signal": "WAIT",
            "long_score": 0,
            "short_score": 0,
            "long_votes": 0,
            "short_votes": 0,
            "strategies": [
                {
                    "name": name,
                    "direction": "WAIT",
                    "long_score": 0,
                    "short_score": 0,
                }
                for name in names
            ],
        }

    def run_until_validation(self, indicators, strategy):
        self.ai.strategy_engine.analyze.return_value = strategy

        with patch.object(
            UltimateAI,
            "normalize_candles",
            return_value=object(),
        ), patch.object(
            TechnicalIndicators,
            "calculate",
            return_value=indicators,
        ):
            return self.ai.analyze_market("BTC/USD", self.item)

    def test_invalid_indicators_are_blocked_before_signal_engine(self):
        indicators = self.valid_indicators()
        del indicators["rsi"]

        result = self.run_until_validation(
            indicators,
            self.valid_strategy(),
        )

        self.assertIsNone(result)
        self.ai.signal_engine.analyze.assert_not_called()
        self.assertTrue(self.ai.validator.last_errors)

    def test_invalid_strategy_is_blocked_before_signal_engine(self):
        strategy = self.valid_strategy()
        strategy["long_score"] = 7

        result = self.run_until_validation(
            self.valid_indicators(),
            strategy,
        )

        self.assertIsNone(result)
        self.ai.signal_engine.analyze.assert_not_called()
        self.assertTrue(self.ai.validator.last_errors)


if __name__ == "__main__":
    unittest.main(verbosity=2)
