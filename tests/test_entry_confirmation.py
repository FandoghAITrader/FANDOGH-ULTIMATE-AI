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

    def test_rejected_setup_logs_all_entry_timeframe_context(self):
        timeframes = {
            "4h": {
                "trend": "BULLISH",
                "price_position": "ABOVE_EMA20",
                "is_pullback": False,
            },
            "1h": {
                "trend": "BULLISH",
                "price_position": "ABOVE_EMA20",
                "is_pullback": False,
            },
            "15m": {
                "trend": "BEARISH",
                "price_position": "BELOW_EMA20",
                "is_pullback": False,
            },
            "5m": {
                "trend": "BULLISH",
                "price_position": "ABOVE_EMA20",
                "is_pullback": False,
            },
        }

        with self.assertLogs("FANDOGH_ULTIMATE_AI", level="INFO") as captured:
            accepted, reason = UltimateAI.validate_entry_confirmation(
                "LONG", timeframes, market="BTC/USD"
            )

        self.assertFalse(accepted)
        self.assertEqual(reason, "15M_DIRECTION_NOT_CONFIRMED")
        log_text = "\n".join(captured.output)
        self.assertIn("BTC/USD: ENTRY CONTEXT", log_text)
        self.assertIn("4h[trend=BULLISH", log_text)
        self.assertIn("15m[trend=BEARISH", log_text)
        self.assertIn("5m[trend=BULLISH", log_text)



    @staticmethod
    def reversal_context(direction):
        if direction == "LONG":
            return {
                "structure": {
                    "structure_event": "CHOCH_BULLISH",
                    "liquidity_sweep": "LOW_SWEEP",
                },
                "liquidity": {"liquidity_sweep": "LOW_SWEEP"},
            }
        return {
            "structure": {
                "structure_event": "CHOCH_BEARISH",
                "liquidity_sweep": "HIGH_SWEEP",
            },
            "liquidity": {"liquidity_sweep": "HIGH_SWEEP"},
        }

    def test_long_reversal_is_accepted_only_after_choch_sweep_and_5m_trigger(self):
        timeframes = {
            "15m": {
                "trend": "BEARISH",
                "price_position": "BELOW_EMA20",
                "is_pullback": False,
            },
            "5m": {
                "trend": "BULLISH",
                "price_position": "ABOVE_EMA20",
                "is_pullback": False,
            },
        }
        accepted, reason = UltimateAI.validate_entry_confirmation(
            "LONG", timeframes, reversal_context=self.reversal_context("LONG")
        )
        self.assertTrue(accepted)
        self.assertEqual(
            reason,
            "15M_REVERSAL_CONFIRMED_BY_CHOCH_BULLISH_AND_LOW_SWEEP_AND_5M",
        )

    def test_short_reversal_is_accepted_only_after_choch_sweep_and_5m_trigger(self):
        timeframes = {
            "15m": {
                "trend": "BULLISH",
                "price_position": "ABOVE_EMA20",
                "is_pullback": False,
            },
            "5m": {
                "trend": "BEARISH",
                "price_position": "BELOW_EMA20",
                "is_pullback": False,
            },
        }
        accepted, reason = UltimateAI.validate_entry_confirmation(
            "SHORT", timeframes, reversal_context=self.reversal_context("SHORT")
        )
        self.assertTrue(accepted)
        self.assertEqual(
            reason,
            "15M_REVERSAL_CONFIRMED_BY_CHOCH_BEARISH_AND_HIGH_SWEEP_AND_5M",
        )

    def test_reversal_is_rejected_when_structure_and_liquidity_sweeps_disagree(self):
        context = self.reversal_context("LONG")
        context["liquidity"]["liquidity_sweep"] = "HIGH_SWEEP"
        timeframes = {
            "15m": {
                "trend": "BEARISH",
                "price_position": "BELOW_EMA20",
                "is_pullback": False,
            },
            "5m": {
                "trend": "BULLISH",
                "price_position": "ABOVE_EMA20",
                "is_pullback": False,
            },
        }
        accepted, reason = UltimateAI.validate_entry_confirmation(
            "LONG", timeframes, reversal_context=context
        )
        self.assertFalse(accepted)
        self.assertEqual(reason, "15M_REVERSAL_EVIDENCE_INCOMPLETE")

    def test_reversal_is_rejected_without_lower_timeframe_trigger(self):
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
            "LONG", timeframes, reversal_context=self.reversal_context("LONG")
        )
        self.assertFalse(accepted)
        self.assertEqual(reason, "15M_REVERSAL_EVIDENCE_INCOMPLETE")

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

    def test_signal_time_falls_back_to_main_candle_when_15m_time_missing(self):
        main = pd.DataFrame([{"time": 1_767_225_600_000}])
        timeframes = {"15m": [{"close": 100.0}]}
        result = UltimateAI.resolve_signal_candle_time(main, timeframes)
        self.assertEqual(result, 1_767_225_600_000)



if __name__ == "__main__":
    unittest.main()
