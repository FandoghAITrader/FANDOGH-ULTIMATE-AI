
import unittest

from signal_validator import SignalValidator


class SignalValidatorTests(unittest.TestCase):

    def setUp(self):
        self.validator = SignalValidator()

    def valid_indicators(self):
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

    def valid_strategy(self):
        names = [
            "TREND_FOLLOWING",
            "MOMENTUM",
            "MEAN_REVERSION",
            "BREAKOUT",
            "VOLUME_CONFIRMATION",
        ]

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

    def test_valid_indicators_are_accepted(self):
        self.assertTrue(
            self.validator.validate_indicators(
                self.valid_indicators()
            )
        )

    def test_missing_indicator_is_rejected(self):
        data = self.valid_indicators()
        del data["rsi"]

        errors = self.validator.validate_indicators_detailed(data)

        self.assertTrue(any("Missing indicator" in e for e in errors))

    def test_nan_indicator_is_rejected(self):
        data = self.valid_indicators()
        data["rsi"] = float("nan")

        errors = self.validator.validate_indicators_detailed(data)

        self.assertTrue(any("non-finite" in e for e in errors))

    def test_boolean_indicator_is_rejected(self):
        data = self.valid_indicators()
        data["price"] = True

        self.assertFalse(
            self.validator.validate_indicators(data)
        )

    def test_invalid_rsi_is_rejected(self):
        data = self.valid_indicators()
        data["rsi"] = 150

        self.assertFalse(
            self.validator.validate_indicators(data)
        )

    def test_invalid_bollinger_order_is_rejected(self):
        data = self.valid_indicators()
        data["bb_lower"] = 105

        self.assertFalse(
            self.validator.validate_indicators(data)
        )

    def test_macd_histogram_mismatch_is_rejected(self):
        data = self.valid_indicators()
        data["macd_hist"] = 9

        self.assertFalse(
            self.validator.validate_indicators(data)
        )

    def test_valid_strategy_is_accepted(self):
        self.assertTrue(
            self.validator.validate_strategy(
                self.valid_strategy()
            )
        )

    def test_duplicate_strategy_is_rejected(self):
        data = self.valid_strategy()
        data["strategies"][1]["name"] = (
            data["strategies"][0]["name"]
        )

        self.assertFalse(
            self.validator.validate_strategy(data)
        )

    def test_score_mismatch_is_rejected(self):
        data = self.valid_strategy()
        data["long_score"] = 10

        self.assertFalse(
            self.validator.validate_strategy(data)
        )

    def test_vote_mismatch_is_rejected(self):
        data = self.valid_strategy()
        data["long_votes"] = 2

        self.assertFalse(
            self.validator.validate_strategy(data)
        )

    def test_invalid_direction_is_rejected(self):
        data = self.valid_strategy()
        data["signal"] = "UNKNOWN"

        self.assertFalse(
            self.validator.validate_strategy(data)
        )

    def test_negative_score_is_rejected(self):
        data = self.valid_strategy()
        data["long_score"] = -1

        self.assertFalse(
            self.validator.validate_strategy(data)
        )

    def test_invalid_market_is_rejected(self):
        valid, errors = self.validator.validate_with_reasons(
            "",
            self.valid_indicators(),
            self.valid_strategy(),
        )

        self.assertFalse(valid)
        self.assertIn("Invalid market symbol", errors)

    def test_complete_valid_data_is_accepted(self):
        valid, errors = self.validator.validate_with_reasons(
            "BTC/USD",
            self.valid_indicators(),
            self.valid_strategy(),
        )

        self.assertTrue(valid)
        self.assertEqual(errors, [])
        self.assertEqual(self.validator.last_errors, [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
