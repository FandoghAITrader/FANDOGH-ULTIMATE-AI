import unittest

from crisis_performance_evaluator import evaluate_crisis_effectiveness


def closed_trade(
    signal_id,
    measured_r=-1.0,
    stress="NORMAL",
    macro="NORMAL",
    crisis="NORMAL",
    multiplier=1.0,
    risk_budget=10.0,
):
    if measured_r < 0:
        result = "LOSS"
        evaluation = "STOP_LOSS_TOUCHED"
        highest = 0
    else:
        result = "WIN"
        evaluation = "TP3_TOUCHED"
        highest = 3
    return {
        "id": signal_id,
        "mode": "PAPER_ONLY",
        "status": "CLOSED",
        "market": "BTC/USD",
        "timeframe": "1h",
        "direction": "LONG",
        "entry": 100.0,
        "stop_loss": 90.0,
        "take_profits": [110.0, 120.0, 130.0],
        "highest_target_hit": highest,
        "result": result,
        "evaluation_status": evaluation,
        "created_at": "2026-12-28T10:00:00+00:00",
        "closed_at": "2026-12-28T11:00:00+00:00",
        "position_size": {
            "risk_budget": risk_budget,
            "estimated_stop_loss": risk_budget,
        },
        "market_context": {
            "market_stress_status": stress,
            "global_macro_status": macro,
            "global_crisis_status": crisis,
            "environment_risk_multiplier": multiplier,
        },
    }


class CrisisPerformanceEvaluatorTests(unittest.TestCase):
    def test_only_closed_paper_trades_enter_outcome_metrics(self):
        records = [
            closed_trade(1, measured_r=-1),
            {
                "id": 2, "mode": "PAPER_ONLY", "status": "OPEN",
                "market": "BTC/USD",
            },
            {
                "id": 3, "mode": "LIVE", "status": "CLOSED",
                "market": "BTC/USD",
            },
        ]
        report = evaluate_crisis_effectiveness(records)
        self.assertEqual(report["paper_records"], 2)
        self.assertEqual(report["closed_paper_signals"], 1)
        self.assertEqual(report["measured_closed_signals"], 1)

    def test_estimates_scaled_loss_avoided_without_claiming_realized_savings(self):
        trade = closed_trade(
            1, measured_r=-1.0, stress="WATCH",
            macro="HIGH", crisis="WATCH", multiplier=0.5,
            risk_budget=5.0,
        )
        report = evaluate_crisis_effectiveness([trade])
        counterfactual = report["risk_reduction_counterfactual"]
        self.assertAlmostEqual(
            counterfactual["estimated_loss_avoided_vs_full_risk"], 5.0
        )
        self.assertEqual(counterfactual["eligible_trades"], 1)
        self.assertIn("Hypothetical", counterfactual["interpretation"])

    def test_profit_not_taken_is_reported_separately_from_loss_avoided(self):
        trade = closed_trade(
            1, measured_r=3.0, stress="WATCH",
            multiplier=0.5, risk_budget=5.0,
        )
        report = evaluate_crisis_effectiveness([trade])
        counterfactual = report["risk_reduction_counterfactual"]
        self.assertEqual(counterfactual["estimated_loss_avoided_vs_full_risk"], 0)
        self.assertAlmostEqual(
            counterfactual["estimated_profit_not_taken_vs_full_risk"], 10.0
        )

    def test_status_cohorts_are_reported_separately(self):
        records = [
            closed_trade(1, -1.0, stress="HALT"),
            closed_trade(2, 3.0, stress="NORMAL"),
        ]
        report = evaluate_crisis_effectiveness(records)
        self.assertIn("HALT", report["by_market_stress_status"])
        self.assertIn("NORMAL", report["by_market_stress_status"])
        self.assertEqual(
            report["by_market_stress_status"]["HALT"]["measured_signals"], 1
        )

    def test_invalid_or_missing_multiplier_is_not_used_for_counterfactual(self):
        trade = closed_trade(1, -1.0, multiplier=0.0)
        report = evaluate_crisis_effectiveness([trade])
        self.assertEqual(
            report["risk_reduction_counterfactual"]["eligible_trades"], 0
        )

    def test_rejected_opportunities_are_counted_but_not_called_missed_winners(self):
        opportunities = [
            {
                "market": "BTC/USD",
                "timeframe": "4h",
                "latest_status": "REJECTED_MARKET_STRESS",
                "events": [{
                    "status": "REJECTED_MARKET_STRESS",
                    "context": {"market_stress_status": "HALT"},
                }],
            },
            {
                "market": "XAU/USD",
                "timeframe": "1h",
                "latest_status": "APPROVED_PAPER_SIGNAL",
                "events": [],
            },
        ]
        report = evaluate_crisis_effectiveness([], opportunities)
        filtering = report["opportunity_filtering"]
        self.assertEqual(filtering["crisis_guard_rejected_opportunities"], 1)
        self.assertEqual(
            filtering["overfilter_assessment"],
            "NOT_MEASURABLE_WITHOUT_FORWARD_PRICE_PATH",
        )
        self.assertEqual(
            filtering["blocked_opportunities_without_forward_outcome"], 1
        )

    def test_duplicate_rejection_event_is_counted_once_per_opportunity(self):
        opportunities = [{
            "market": "BTC/USD",
            "timeframe": "4h",
            "latest_status": "REJECTED_MARKET_STRESS",
            "events": [
                {"status": "REJECTED_MARKET_STRESS"},
                {"status": "REJECTED_MARKET_STRESS"},
            ],
        }]
        report = evaluate_crisis_effectiveness([], opportunities)
        self.assertEqual(
            report["opportunity_filtering"]["crisis_guard_rejected_opportunities"],
            1,
        )

    def test_invalid_inputs_are_rejected(self):
        with self.assertRaises(ValueError):
            evaluate_crisis_effectiveness({})
        with self.assertRaises(ValueError):
            evaluate_crisis_effectiveness([], {})


if __name__ == "__main__":
    unittest.main(verbosity=2)
