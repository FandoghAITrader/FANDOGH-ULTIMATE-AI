import unittest

from edge_quality_engine import evaluate_edge_quality
from paper_metrics import PaperMetrics


def trade(net, day, market="BTC/USD", strategy="TREND", regime="TRENDING", timeframe="1h", funding=True):
    return {
        "status": "CLOSED", "market": market, "strategy": strategy,
        "regime": regime, "timeframe": timeframe,
        "entry_candle_time": day * 86_400_000,
        "risk_budget": 10,
        "costs": {"funding_included": funding, "net_pnl": net},
    }


def canonical_edge_trade(index, funding=True):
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


class EdgeQualityEngineTests(unittest.TestCase):
    def test_groups_by_market_strategy_regime_timeframe(self):
        rows = [trade(2, 19000), trade(-1, 19001),
                trade(3, 19002, market="XAU/USD")]
        result = evaluate_edge_quality(rows, minimum_group_trades=2)
        self.assertEqual(result["eligible_net_trade_count"], 3)
        self.assertEqual(len(result["segments"]), 2)
        self.assertEqual(result["segments"][0]["closed_trades"], 2)

    def test_excludes_missing_funding_and_invalid_timestamp(self):
        rows = [trade(2, 19000, funding=False), trade(1, 0)]
        result = evaluate_edge_quality(rows)
        self.assertEqual(result["eligible_net_trade_count"], 0)
        self.assertEqual(result["excluded_trade_count"], 2)

    def test_uses_nested_position_risk_budget_for_legacy_records(self):
        row = trade(2, 19000)
        row.pop("risk_budget")
        row["position_size"] = {"risk_budget": 10.0}
        result = evaluate_edge_quality([row])
        self.assertEqual(result["eligible_net_trade_count"], 1)
        self.assertEqual(result["overall_net_metrics"]["net_expectancy_r"], 0.2)

    def test_uses_actual_stop_risk_not_pre_rounding_budget(self):
        row = trade(2, 19000)
        row["risk_budget"] = 20.0
        row["position_size"] = {
            "risk_budget": 20.0,
            "estimated_stop_loss": 10.0,
        }
        result = evaluate_edge_quality([row])
        self.assertEqual(result["overall_net_metrics"]["net_expectancy_r"], 0.2)

    def test_no_closed_trades_is_safe_and_explicit(self):
        result = evaluate_edge_quality([{"status": "OPEN"}])
        self.assertEqual(result["closed_trade_count"], 0)
        self.assertEqual(result["profitability_evidence"]["status"], "NO_CLOSED_TRADES")

    def test_segment_small_sample_is_not_promoted(self):
        result = evaluate_edge_quality([trade(1, 19000)])
        self.assertEqual(result["segments"][0]["status"], "DESCRIPTIVE_ONLY")

    def test_segment_learning_requires_complete_costs_sample_and_independent_days(self):
        positive_rows = [
            trade(2.0, 19000 + day, market="BTC/USD", strategy="TREND")
            for day in range(10)
            for _ in range(3)
        ]
        rows = [trade(-0.5, 19000, market="BTC/USD", strategy="TREND")]
        rows.extend(positive_rows[1:])
        result = evaluate_edge_quality(rows, minimum_group_trades=10)
        segment = result["segments"][0]

        self.assertEqual(segment["closed_trades"], 30)
        self.assertEqual(
            segment["profitability_evidence"]["status"],
            "POSITIVE_EDGE_EVIDENCE_NOT_GUARANTEE",
        )
        self.assertEqual(
            segment["strategy_learning_status"],
            "PAPER_RESEARCH_CANDIDATE_ONLY",
        )
        self.assertIn("No signal threshold", segment["strategy_learning_policy"])

    def test_segment_learning_never_promotes_incomplete_funding(self):
        rows = [
            trade(2.0, 19000 + day, funding=False)
            for day in range(30)
        ]
        result = evaluate_edge_quality(rows, minimum_group_trades=10)
        segment = result["segments"][0]

        self.assertEqual(
            segment["profitability_evidence"]["status"],
            "NET_COST_FUNDING_COVERAGE_INCOMPLETE",
        )
        self.assertEqual(
            segment["strategy_learning_status"],
            "NO_AUTOMATIC_ADAPTATION",
        )

    def test_rejects_bad_minimum(self):
        with self.assertRaises(ValueError):
            evaluate_edge_quality([], minimum_group_trades=1)

    def test_real_toobit_records_are_measured_by_canonical_paper_metrics(self):
        rows = [canonical_edge_trade(i) for i in range(3)]
        result = evaluate_edge_quality(rows, minimum_group_trades=2)
        self.assertEqual(result["eligible_net_trade_count"], 3)
        expected = sum(PaperMetrics.trade_net_metrics(row)["net_r"] for row in rows) / len(rows)
        self.assertAlmostEqual(result["segments"][0]["net_expectancy_r"], expected)


if __name__ == "__main__":
    unittest.main()
