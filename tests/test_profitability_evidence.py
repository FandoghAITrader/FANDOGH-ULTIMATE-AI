import unittest
from unittest.mock import patch

from profitability_evidence import evaluate_profitability_evidence
from paper_metrics import PaperMetrics


def funded_trade(index, net_pnl):
    return {
        "status": "CLOSED",
        "entry_candle_time": 1_800_000_000_000 + index * 86_400_000,
        "risk_budget": 100.0,
        "costs": {"net_pnl": net_pnl, "funding_included": True},
    }


def canonical_toobit_trade(index, funding=True):
    stopped = index % 4 == 0
    return {
        "market": "BTC/USD", "direction": "LONG", "mode": "PAPER_ONLY",
        "status": "CLOSED",
        "evaluation_status": "STOP_LOSS_TOUCHED" if stopped else "TP3_TOUCHED",
        "entry": 100.0, "stop_loss": 95.0,
        "take_profits": [105.0, 110.0, 115.0],
        "highest_target_hit": 0 if stopped else 3,
        "exit_price": 95.0 if stopped else 115.0,
        "entry_candle_time": 1_800_000_000_000 + index * 86_400_000,
        "position_size": {
            "quantity": 3000.0, "quantity_unit": "CONTRACTS",
            "underlying_quantity": 3.0, "contract_multiplier": 0.001,
            "symbol": "BTC-SWAP-USDT", "instrument_type": "USDT_PERPETUAL",
            "contract_quantity_step": 1.0, "underlying_step_size": 0.01,
            "min_underlying_quantity": 0.01, "estimated_stop_loss": 15.0,
        },
        "cost_model": {"fee_rate": 0.001, "slippage_bps": 10.0, "source": "TEST"},
        "funding_included": funding,
        "funding_pnl": 0.0 if funding else None,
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
        trade["position_size"] = {"risk_budget": 10.0}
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

    def test_canonical_toobit_records_use_paper_metrics_without_parallel_costs_dict(self):
        trades = [canonical_toobit_trade(i) for i in range(30)]
        measured = [PaperMetrics.trade_net_metrics(item) for item in trades]
        self.assertTrue(all(item is not None for item in measured))
        with patch("profitability_evidence.evaluate_trade_sample") as evaluate:
            evaluate.return_value = {
                "bootstrap_day_count": 30,
                "statistical_status": "DEPENDENCE_AWARE_INTERVALS_AVAILABLE",
                "expectancy_95_ci_r": [0.001, 0.02],
            }
            result = evaluate_profitability_evidence(trades)
        self.assertTrue(result["net_cost_and_funding_complete"])
        self.assertEqual(result["status"], "POSITIVE_EDGE_EVIDENCE_NOT_GUARANTEE")
        self.assertAlmostEqual(evaluate.call_args.args[0][0], measured[0]["net_r"])

    def test_canonical_toobit_record_without_settled_funding_is_excluded(self):
        result = evaluate_profitability_evidence([canonical_toobit_trade(0, funding=False)])
        self.assertEqual(result["status"], "NET_COST_FUNDING_COVERAGE_INCOMPLETE")


if __name__ == "__main__":
    unittest.main(verbosity=2)
