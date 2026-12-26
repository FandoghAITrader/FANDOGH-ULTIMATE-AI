import unittest
import pandas as pd

from ultimate_ai import UltimateAI


class EntryConfirmationTests(unittest.TestCase):

    def test_long_continuation_is_accepted(self):
        timeframes = {
            "15m": {
                "trend": "BULLISH",
                "price_position": "ABOVE_EMA20",
                "is_pullback": False,
            }
        }
        accepted, reason = UltimateAI.validate_entry_confirmation(
            "LONG", timeframes
        )
        self.assertTrue(accepted)
        self.assertEqual(reason, "15M_CONTINUATION_CONFIRMED")

    def test_short_continuation_is_accepted(self):
        timeframes = {
            "15m": {
                "trend": "BEARISH",
                "price_position": "BELOW_EMA20",
                "is_pullback": False,
            }
        }
        accepted, reason = UltimateAI.validate_entry_confirmation(
            "SHORT", timeframes
        )
        self.assertTrue(accepted)
        self.assertEqual(reason, "15M_CONTINUATION_CONFIRMED")

    def test_long_pullback_requires_five_minute_recovery(self):
        timeframes = {
            "15m": {
                "trend": "BULLISH",
                "price_position": "BELOW_EMA20",
                "is_pullback": True,
            },
            "5m": {
                "trend": "BULLISH",
                "price_position": "ABOVE_EMA20",
                "is_pullback": False,
            },
        }
        accepted, reason = UltimateAI.validate_entry_confirmation(
            "LONG", timeframes
        )
        self.assertTrue(accepted)
        self.assertEqual(reason, "15M_PULLBACK_CONFIRMED_BY_5M")

    def test_short_pullback_requires_five_minute_recovery(self):
        timeframes = {
            "15m": {
                "trend": "BEARISH",
                "price_position": "ABOVE_EMA20",
                "is_pullback": True,
            },
            "5m": {
                "trend": "BEARISH",
                "price_position": "BELOW_EMA20",
                "is_pullback": False,
            },
        }
        accepted, reason = UltimateAI.validate_entry_confirmation(
            "SHORT", timeframes
        )
        self.assertTrue(accepted)
        self.assertEqual(reason, "15M_PULLBACK_CONFIRMED_BY_5M")

    def test_pullback_without_five_minute_recovery_is_rejected(self):
        timeframes = {
            "15m": {
                "trend": "BULLISH",
                "price_position": "BELOW_EMA20",
                "is_pullback": True,
            },
            "5m": {
                "trend": "BEARISH",
                "price_position": "BELOW_EMA20",
                "is_pullback": False,
            },
        }
        accepted, reason = UltimateAI.validate_entry_confirmation(
            "LONG", timeframes
        )
        self.assertFalse(accepted)
        self.assertEqual(reason, "5M_PULLBACK_RECOVERY_NOT_CONFIRMED")

    def test_four_hour_continuation_is_accepted_when_lower_timeframes_are_absent(self):
        timeframes = {
            "4h": {
                "trend": "BULLISH",
                "price_position": "ABOVE_EMA20",
                "is_pullback": False,
            }
        }
        accepted, reason = UltimateAI.validate_entry_confirmation(
            "LONG", timeframes
        )
        self.assertTrue(accepted)
        self.assertEqual(reason, "4H_CONTINUATION_CONFIRMED")

    def test_four_hour_pullback_is_rejected_without_lower_timeframe_trigger(self):
        timeframes = {
            "4h": {
                "trend": "BULLISH",
                "price_position": "BELOW_EMA20",
                "is_pullback": True,
            }
        }
        accepted, reason = UltimateAI.validate_entry_confirmation(
            "LONG", timeframes
        )
        self.assertFalse(accepted)
        self.assertEqual(reason, "4H_PULLBACK_REQUIRES_15M_5M_TRIGGER")

    def test_insufficient_15m_placeholder_falls_back_to_four_hour_continuation(self):
        timeframes = {
            "15m": {
                "trend": "INSUFFICIENT_DATA",
                "price_position": "UNKNOWN",
                "is_pullback": False,
                "price": None,
                "ema20": None,
                "ema50": None,
            },
            "4h": {
                "trend": "BULLISH",
                "price_position": "ABOVE_EMA20",
                "is_pullback": False,
                "price": 101.0,
                "ema20": 100.0,
                "ema50": 99.0,
            },
        }
        accepted, reason = UltimateAI.validate_entry_confirmation(
            "LONG", timeframes
        )
        self.assertTrue(accepted)
        self.assertEqual(reason, "4H_CONTINUATION_CONFIRMED")

    def test_insufficient_15m_placeholder_does_not_hide_four_hour_pullback(self):
        timeframes = {
            "15m": {
                "trend": "INSUFFICIENT_DATA",
                "price_position": "UNKNOWN",
                "is_pullback": False,
                "price": None,
                "ema20": None,
                "ema50": None,
            },
            "4h": {
                "trend": "BULLISH",
                "price_position": "BELOW_EMA20",
                "is_pullback": True,
                "price": 99.0,
                "ema20": 100.0,
                "ema50": 98.0,
            },
        }
        accepted, reason = UltimateAI.validate_entry_confirmation(
            "LONG", timeframes
        )
        self.assertFalse(accepted)
        self.assertEqual(reason, "4H_PULLBACK_REQUIRES_15M_5M_TRIGGER")

    def test_pullback_without_five_minute_data_is_rejected(self):
        timeframes = {
            "15m": {
                "trend": "BULLISH",
                "price_position": "BELOW_EMA20",
                "is_pullback": True,
            }
        }
        accepted, reason = UltimateAI.validate_entry_confirmation(
            "LONG", timeframes
        )
        self.assertFalse(accepted)
        self.assertEqual(reason, "MISSING_5M_PULLBACK_TRIGGER")


    def test_pullback_signal_uses_latest_15m_entry_candle_time(self):
        main = pd.DataFrame([{"time": 1_767_225_600_000}])
        timeframes = {
            "15m": [
                {"time": 1_767_225_600_000},
                {"time": 1_767_226_500_000},
            ]
        }
        result = UltimateAI.resolve_signal_candle_time(main, timeframes)
        self.assertEqual(result, 1_767_226_500_000)

    def test_signal_time_uses_four_hour_candle_when_fifteen_minute_data_is_absent(self):
        main = pd.DataFrame([{"time": 1_767_225_600_000}])
        timeframes = {"4h": [{"time": 1_767_240_000_000}]}
        result = UltimateAI.resolve_signal_candle_time(main, timeframes)
        self.assertEqual(result, 1_767_240_000_000)

    def test_signal_time_falls_back_to_main_candle_when_15m_time_missing(self):
        main = pd.DataFrame([{"time": 1_767_225_600_000}])
        timeframes = {"15m": [{"close": 100.0}]}
        result = UltimateAI.resolve_signal_candle_time(main, timeframes)
        self.assertEqual(result, 1_767_225_600_000)



if __name__ == "__main__":
    unittest.main()
