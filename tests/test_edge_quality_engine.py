import unittest

from edge_quality_engine import evaluate_edge_quality


def trade(net, day, market="BTC/USD", strategy="TREND", regime="TRENDING", timeframe="1h", funding=True):
    return {
        "status": "CLOSED", "market": market, "strategy": strategy,
        "regime": regime, "timeframe": timeframe,
        "entry_candle_time": day * 86400,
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

    def test_no_closed_trades_is_safe_and_explicit(self):
        result = evaluate_edge_quality([{"status": "OPEN"}])
        self.assertEqual(result["closed_trade_count"], 0)
        self.assertEqual(result["profitability_evidence"]["status"], "NO_CLOSED_TRADES")

    def test_segment_small_sample_is_not_promoted(self):
        result = evaluate_edge_quality([trade(1, 19000)])
        self.assertEqual(result["segments"][0]["status"], "DESCRIPTIVE_ONLY")

    def test_rejects_bad_minimum(self):
        with self.assertRaises(ValueError):
            evaluate_edge_quality([], minimum_group_trades=1)


if __name__ == "__main__":
    unittest.main()
