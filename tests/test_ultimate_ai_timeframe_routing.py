import unittest

from ultimate_ai import UltimateAI


class IndependentSignalTimeframeRoutingTests(unittest.TestCase):

    def test_four_hour_signal_uses_one_hour_entry_confirmation(self):
        timeframes = {
            "1h": {
                "trend": "BULLISH",
                "price_position": "ABOVE_EMA20",
                "is_pullback": False,
            },
            "15m": {
                "trend": "BULLISH",
                "price_position": "ABOVE_EMA20",
                "is_pullback": False,
            },
        }
        accepted, reason = UltimateAI.validate_entry_confirmation(
            "LONG",
            timeframes,
            entry_timeframe="1h",
            trigger_timeframe="15m",
        )
        self.assertTrue(accepted)
        self.assertEqual(reason, "1H_CONTINUATION_CONFIRMED")

    def test_one_hour_signal_uses_fifteen_minute_entry_confirmation(self):
        timeframes = {
            "15m": {
                "trend": "BEARISH",
                "price_position": "BELOW_EMA20",
                "is_pullback": False,
            },
            "5m": {
                "trend": "BEARISH",
                "price_position": "BELOW_EMA20",
                "is_pullback": False,
            },
        }
        accepted, reason = UltimateAI.validate_entry_confirmation(
            "SHORT",
            timeframes,
            entry_timeframe="15m",
            trigger_timeframe="5m",
        )
        self.assertTrue(accepted)
        self.assertEqual(reason, "15M_CONTINUATION_CONFIRMED")

    def test_four_hour_pullback_requires_fifteen_minute_recovery(self):
        timeframes = {
            "1h": {
                "trend": "BULLISH",
                "price_position": "BELOW_EMA20",
                "is_pullback": True,
            },
            "15m": {
                "trend": "BULLISH",
                "price_position": "ABOVE_EMA20",
                "is_pullback": False,
            },
        }
        accepted, reason = UltimateAI.validate_entry_confirmation(
            "LONG",
            timeframes,
            entry_timeframe="1h",
            trigger_timeframe="15m",
        )
        self.assertTrue(accepted)
        self.assertEqual(reason, "1H_PULLBACK_CONFIRMED_BY_15M")

    def test_signal_candle_key_uses_its_own_timeframe(self):
        timeframe_data = {
            "1h": [{"time": 1_800_000_000_000}],
            "4h": [{"time": 1_799_985_600_000}],
        }
        self.assertEqual(
            UltimateAI.resolve_signal_candle_time(
                [], timeframe_data, timeframe="4h"
            ),
            1_799_985_600_000,
        )


if __name__ == "__main__":
    unittest.main(verbosity=2)
