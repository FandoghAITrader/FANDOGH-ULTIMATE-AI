import unittest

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


if __name__ == "__main__":
    unittest.main()
