import unittest
from unittest.mock import patch

from profitability_evidence import evaluate_profitability_evidence


def funded_trade(index, net_pnl):
    return {
        "status": "CLOSED",
        "entry_candle_time": 1_800_000_000_000 + index * 86_400_000,
        "risk_budget": 100.0,
        "costs": {"net_pnl": net_pnl, "funding_included": True},
    }


class ProfitabilityEvidenceTests(unittest.TestCase):
    def test_no_closed_trades_are_not_interpreted_as_edge(self):
        result = evaluate_profitability_evidence([])
        self.assertEqual(result["status"], "NO_CLOSED_TRADES")
        self.assertFalse(result["edge_confirmed"])

    def test_missing_funding_or_cost_data_blocks_profitability_claim(self):
        trade = funded_trade(0, 2.0)
        trade["costs"]["funding_included"] = False
        result = evaluate_profitability_evidence([trade])
        self.assertEqual(result["status"], "NET_COST_FUNDING_COVERAGE_INCOMPLETE")
        self.assertFalse(result["net_cost_and_funding_complete"])

    def test_nested_position_risk_budget_is_supported_for_legacy_records(self):
        trade = funded_trade(0, 2.0)
        trade.pop("risk_budget")
        trade["position_size"] = {"risk_budget": 100.0}
        result = evaluate_profitability_evidence([trade])
        self.assertEqual(result["status"], "INSUFFICIENT_SAMPLE")
        self.assertTrue(result["net_cost_and_funding_complete"])

    @patch("profitability_evidence.evaluate_trade_sample")
    def test_profitability_uses_actual_stop_risk_not_risk_allowance(self, evaluate):
        evaluate.return_value = {
            "bootstrap_day_count": 1,
            "statistical_status": "INSUFFICIENT_INDEPENDENT_TIME_CLUSTERS",
            "expectancy_95_ci_r": None,
        }
        trades = [funded_trade(i, 2.0) for i in range(30)]
        for trade in trades:
            trade["risk_budget"] = 100.0
            trade["position_size"] = {
                "risk_budget": 100.0,
                "estimated_stop_loss": 50.0,
            }
        result = evaluate_profitability_evidence(trades)
        self.assertEqual(result["net_expectancy_r"], 0.04)

    def test_small_fully_costed_sample_remains_insufficient(self):
        trades = [funded_trade(i, 2.0 if i % 3 else -1.0) for i in range(29)]
        result = evaluate_profitability_evidence(trades)
        self.assertEqual(result["status"], "INSUFFICIENT_SAMPLE")
        self.assertTrue(result["net_cost_and_funding_complete"])

    @patch("profitability_evidence.evaluate_trade_sample")
    def test_positive_edge_requires_independent_days_and_positive_lower_interval(self, evaluate):
        evaluate.return_value = {
            "bootstrap_day_count": 35,
            "statistical_status": "DEPENDENCE_AWARE_INTERVALS_AVAILABLE",
            "expectancy_95_ci_r": [0.005, 0.02],
        }
        trades = [funded_trade(i, 2.0 if i % 4 else -1.0) for i in range(35)]
        result = evaluate_profitability_evidence(trades)
        self.assertEqual(result["status"], "POSITIVE_EDGE_EVIDENCE_NOT_GUARANTEE")
        self.assertTrue(result["edge_confirmed"])
        self.assertEqual(result["independent_utc_days"], 35)
        self.assertEqual(result["net_expectancy_95_ci_r"], [0.005, 0.02])

    @patch("profitability_evidence.evaluate_trade_sample")
    def test_insufficient_independent_days_prevent_edge_confirmation(self, evaluate):
        evaluate.return_value = {
            "bootstrap_day_count": 2,
            "statistical_status": "INSUFFICIENT_INDEPENDENT_TIME_CLUSTERS",
            "expectancy_95_ci_r": None,
        }
        trades = [funded_trade(i, 2.0 if i % 4 else -1.0) for i in range(35)]
        result = evaluate_profitability_evidence(trades)
        self.assertEqual(result["status"], "INSUFFICIENT_INDEPENDENT_TIME_CLUSTERS")
        self.assertFalse(result["edge_confirmed"])

    @patch("profitability_evidence.evaluate_trade_sample")
    def test_nonpositive_lower_confidence_bound_does_not_confirm_edge(self, evaluate):
        evaluate.return_value = {
            "bootstrap_day_count": 35,
            "statistical_status": "DEPENDENCE_AWARE_INTERVALS_AVAILABLE",
            "expectancy_95_ci_r": [-0.01, 0.02],
        }
        trades = [funded_trade(i, 2.0 if i % 4 else -1.0) for i in range(35)]
        result = evaluate_profitability_evidence(trades)
        self.assertEqual(result["status"], "EDGE_NOT_CONFIRMED")
        self.assertFalse(result["edge_confirmed"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
