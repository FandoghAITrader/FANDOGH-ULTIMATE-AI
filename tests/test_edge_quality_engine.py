import unittest

from edge_quality_engine import evaluate_edge_quality


def trade(net, day, market="BTC/USD", strategy="TREND", regime="TRENDING", timeframe="1h", funding=True):
    return {
        "status": "CLOSED", "market": market, "strategy": strategy,
        "regime": regime, "timeframe": timeframe,
        "entry_candle_time": day * 86_400_000,
        "risk_budget": 10,
        "costs": {"funding_included": funding, "net_pnl": net},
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
        row["position_size"] = {"risk_budget": 10}
        result = evaluate_edge_quality([row])
        self.assertEqual(result["eligible_net_trade_count"], 1)
        self.assertEqual(result["overall_net_metrics"]["net_expectancy_r"], 0.2)

    def test_uses_actual_stop_risk_not_pre_rounding_budget(self):
        row = trade(2, 19000)
        row["risk_budget"] = 20
        row["position_size"] = {
            "risk_budget": 20,
            "estimated_stop_loss": 10,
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


if __name__ == "__main__":
    unittest.main()
