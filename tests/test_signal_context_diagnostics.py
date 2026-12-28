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

    def test_attributes_strategy_votes_without_treating_them_as_independent_trades(self):
        trades = [
            {
                "id": 1, "status": "CLOSED", "direction": "LONG", "gross_r": 1.5,
                "signal_context": {
                    "strategy_votes": [
                        {"name": "TREND_FOLLOWING", "direction": "LONG",
                         "raw_direction": "LONG", "regime_weight": 1.25},
                        {"name": "MOMENTUM", "direction": "SHORT",
                         "raw_direction": "SHORT", "regime_weight": 0.8},
                        {"name": "BREAKOUT", "direction": "WAIT",
                         "raw_direction": "LONG", "regime_weight": 0.0,
                         "breakout_validation_status": "REJECTED"},
                    ]
                },
            },
            {
                "id": 2, "status": "CLOSED", "direction": "SHORT", "gross_r": -1.0,
                "signal_context": {
                    "strategy_votes": [
                        {"name": "TREND_FOLLOWING", "direction": "SHORT",
                         "raw_direction": "SHORT", "regime_weight": 1.25},
                        {"name": "MOMENTUM", "direction": "SHORT",
                         "raw_direction": "SHORT", "regime_weight": 0.8},
                    ]
                },
            },
            {
                "id": 3, "status": "UNRESOLVED", "direction": "LONG", "gross_r": None,
                "signal_context": {
                    "strategy_votes": [
                        {"name": "TREND_FOLLOWING", "direction": "LONG",
                         "raw_direction": "LONG", "regime_weight": 1.0},
                    ]
                },
            },
            {"id": 4, "status": "CLOSED", "direction": "LONG", "gross_r": 0.5},
        ]
        result = summarize_signal_context(trades)
        attribution = result["strategy_vote_attribution"]
        self.assertEqual(attribution["status"], "AVAILABLE")
        self.assertEqual(attribution["trade_records_with_votes"], 3)
        self.assertEqual(attribution["trade_records_missing_votes"], 1)
        self.assertEqual(attribution["vote_observations"], 6)
        trend = attribution["by_strategy_and_alignment"]["TREND_FOLLOWING"]
        self.assertEqual(trend["ALIGNED"]["closed_trade_observations"], 2)
        self.assertEqual(trend["ALIGNED"]["wins"], 1)
        self.assertEqual(trend["ALIGNED"]["losses"], 1)
        self.assertEqual(trend["ALIGNED"]["unresolved_or_nonclosed_observations"], 1)
        momentum = attribution["by_strategy_and_alignment"]["MOMENTUM"]
        self.assertEqual(momentum["OPPOSED"]["expectancy_gross_r"], 1.5)
        self.assertEqual(momentum["ALIGNED"]["expectancy_gross_r"], -1.0)
        breakout = attribution["by_strategy_and_alignment"]["BREAKOUT"]
        self.assertEqual(breakout["NEUTRAL"]["vote_observations"], 1)
        self.assertEqual(
            breakout["NEUTRAL"]["raw_direction_counts"],
            {"LONG": 1},
        )
        self.assertEqual(
            breakout["NEUTRAL"]["effective_direction_counts"],
            {"WAIT": 1},
        )
        self.assertEqual(
            breakout["NEUTRAL"]["breakout_validation_status_counts"],
            {"REJECTED": 1},
        )
        self.assertIsNone(breakout["NEUTRAL"]["funding_adjusted_net_pnl"])

    def test_empty_input_is_safe(self):
        result = summarize_signal_context([])
        self.assertEqual(result["signals_with_context"], 0)
        self.assertEqual(result["dimensions"], {})


if __name__ == "__main__":
    unittest.main()
