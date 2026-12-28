import unittest

from signal_context_diagnostics import summarize_signal_context


class SignalContextDiagnosticsTests(unittest.TestCase):
    def test_groups_closed_and_unresolved_trades_by_recorded_context(self):
        trades = [
            {
                "status": "CLOSED", "direction": "SHORT", "gross_r": 1.5,
                "quality_score": 82,
                "signal_context": {
                    "market_regime": "TRANSITIONAL",
                    "market_regime_direction": "BEARISH",
                    "is_pullback": True,
                    "adx": 27.0,
                    "market_regime_atr_ratio": 1.2,
                    "four_hour_trend": "BEARISH",
                    "one_hour_trend": "BEARISH",
                    "entry_timeframe_trend": "BEARISH",
                    "entry_quote_status": "OK",
                },
            },
            {
                "status": "CLOSED", "direction": "SHORT", "gross_r": -1.0,
                "quality_score": 68,
                "signal_context": {
                    "market_regime": "TRANSITIONAL",
                    "market_regime_direction": "BEARISH",
                    "is_pullback": False,
                    "adx": 17.0,
                    "market_regime_atr_ratio": 0.6,
                    "four_hour_trend": "BEARISH",
                    "one_hour_trend": "BEARISH",
                    "entry_timeframe_trend": "BEARISH",
                    "entry_quote_status": "OK",
                },
            },
            {
                "status": "UNRESOLVED", "direction": "LONG", "gross_r": None,
                "quality_score": 75,
                "signal_context": {
                    "market_regime": "HIGH_VOLATILITY",
                    "market_regime_direction": "UNKNOWN",
                    "is_pullback": False,
                    "adx": 30.0,
                    "market_regime_atr_ratio": 2.0,
                    "four_hour_trend": "BEARISH",
                    "one_hour_trend": "BULLISH",
                    "entry_timeframe_trend": "BULLISH",
                },
            },
            {"status": "CLOSED", "direction": "LONG", "gross_r": 2.0},
        ]

        result = summarize_signal_context(trades)
        self.assertEqual(result["signals_with_context"], 3)
        self.assertEqual(result["signals_missing_context"], 1)
        transitional = result["dimensions"]["market_regime"]["TRANSITIONAL"]
        self.assertEqual(transitional["signals"], 2)
        self.assertEqual(transitional["closed_trades"], 2)
        self.assertEqual(transitional["wins"], 1)
        self.assertEqual(transitional["losses"], 1)
        self.assertAlmostEqual(transitional["expectancy_gross_r"], 0.25)
        self.assertEqual(
            result["dimensions"]["timeframe_alignment"]["ALIGNED"]["closed_trades"], 2
        )
        self.assertEqual(
            result["dimensions"]["timeframe_alignment"]["MIXED"]["unresolved_trades"], 1
        )
        self.assertIsNone(transitional["funding_adjusted_net_pnl"])

    def test_empty_input_is_safe(self):
        result = summarize_signal_context([])
        self.assertEqual(result["signals_with_context"], 0)
        self.assertEqual(result["dimensions"], {})


if __name__ == "__main__":
    unittest.main()
