import unittest

from opportunity_assessment import OpportunityAssessmentEngine


def evidence(direction="LONG", sweep="LOW_SWEEP", quality="STRONG_CONFIRMED",
             four_hour="BULLISH", one_hour="BULLISH", spread=0.01, adverse=0.01):
    liquidity = {
        "status": "OK",
        "liquidity_sweep": sweep,
        "sweep_quality": quality,
    }
    regime = {
        "status": "ALIGNED",
        "timeframe_regimes": {
            "4h": {"direction": four_hour},
            "1h": {"direction": one_hour},
        },
    }
    cost = {
        "entry_quote_status": "OK",
        "entry_spread_atr": spread,
        "entry_adverse_vs_plan_atr": adverse,
    }
    return direction, liquidity, regime, cost


class OpportunityAssessmentTests(unittest.TestCase):
    def setUp(self):
        self.engine = OpportunityAssessmentEngine()

    def test_complete_assessment_is_weighted_and_read_only(self):
        result = self.engine.evaluate(*evidence())

        self.assertEqual(result["status"], "COMPLETE")
        self.assertEqual(result["score"], 100.0)
        self.assertEqual(result["coverage"], 1.0)
        self.assertTrue(result["read_only"])
        self.assertFalse(result["signal_impact"])
        self.assertFalse(result["live_orders"])

    def test_opposing_liquidity_sweep_scores_zero_without_reversing_signal(self):
        result = self.engine.evaluate(*evidence(direction="LONG", sweep="HIGH_SWEEP"))

        self.assertEqual(result["components"]["liquidity"]["score"], 0.0)
        self.assertEqual(result["status"], "COMPLETE")

    def test_partial_evidence_never_publishes_composite_score(self):
        direction, liquidity, regime, cost = evidence()
        cost["entry_quote_status"] = "STALE_OR_FUTURE_BOOK"

        result = self.engine.evaluate(direction, liquidity, regime, cost)

        self.assertEqual(result["status"], "PARTIAL")
        self.assertIsNone(result["score"])
        self.assertEqual(result["coverage"], 0.6667)

    def test_missing_sweep_is_not_misclassified_as_directional(self):
        direction, liquidity, regime, cost = evidence()
        liquidity["liquidity_sweep"] = "NONE"

        result = self.engine.evaluate(direction, liquidity, regime, cost)

        self.assertIsNone(result["components"]["liquidity"]["score"])
        self.assertIsNone(result["score"])
        self.assertEqual(result["status"], "PARTIAL")

    def test_conflicting_higher_timeframes_are_neutral(self):
        result = self.engine.evaluate(*evidence(one_hour="BEARISH"))

        self.assertEqual(result["components"]["regime"]["score"], 50.0)
        self.assertEqual(result["score"], 80.0)

    def test_invalid_direction_fails_closed(self):
        result = self.engine.evaluate("WAIT", {}, {}, {})

        self.assertEqual(result["status"], "INVALID_DIRECTION")
        self.assertIsNone(result["score"])
        self.assertFalse(result["signal_impact"])

    def test_invalid_execution_spread_is_unavailable(self):
        direction, liquidity, regime, cost = evidence()
        cost["entry_spread_atr"] = float("nan")

        result = self.engine.evaluate(direction, liquidity, regime, cost)

        self.assertEqual(result["components"]["execution_cost"]["status"], "UNAVAILABLE")
        self.assertIsNone(result["score"])


    def test_missing_adverse_cost_does_not_count_as_complete_evidence(self):
        direction, liquidity, regime, cost = evidence()
        cost["entry_adverse_vs_plan_atr"] = None

        result = self.engine.evaluate(direction, liquidity, regime, cost)

        self.assertEqual(result["components"]["execution_cost"]["status"], "UNAVAILABLE")
        self.assertEqual(result["components"]["execution_cost"]["reason"], "ADVERSE_ATR_UNAVAILABLE")
        self.assertEqual(result["status"], "PARTIAL")
        self.assertIsNone(result["score"])
        self.assertEqual(result["coverage"], 0.6667)

    def test_actual_liquidity_engine_labels_are_handled_conservatively(self):
        direction, liquidity, regime, cost = evidence()
        liquidity["sweep_quality"] = "INSUFFICIENT_ATR_HISTORY"

        result = self.engine.evaluate(direction, liquidity, regime, cost)

        self.assertEqual(result["components"]["liquidity"]["status"], "UNAVAILABLE")
        self.assertEqual(result["status"], "PARTIAL")
        self.assertIsNone(result["score"])

    def test_actual_regime_consensus_snapshot_shape_is_supported(self):
        direction, liquidity, regime, cost = evidence()
        regime["timeframe_regimes"] = {
            "4h": {
                "regime": "TRENDING",
                "direction": "BULLISH",
                "transition_state": "NONE",
                "transition_direction": "UNKNOWN",
                "transition_strength": "UNKNOWN",
            },
            "1h": {
                "regime": "TRENDING",
                "direction": "BULLISH",
                "transition_state": "NONE",
                "transition_direction": "UNKNOWN",
                "transition_strength": "UNKNOWN",
            },
        }

        result = self.engine.evaluate(direction, liquidity, regime, cost)

        self.assertEqual(result["components"]["regime"]["score"], 100.0)
        self.assertEqual(result["status"], "COMPLETE")

    def test_invalid_adverse_cost_is_not_silently_ignored(self):
        direction, liquidity, regime, cost = evidence()
        cost["entry_adverse_vs_plan_atr"] = float("nan")

        result = self.engine.evaluate(direction, liquidity, regime, cost)

        self.assertEqual(result["components"]["execution_cost"]["status"], "UNAVAILABLE")
        self.assertEqual(result["components"]["execution_cost"]["reason"], "INVALID_ADVERSE_ATR")
        self.assertIsNone(result["score"])


if __name__ == "__main__":
    unittest.main()
