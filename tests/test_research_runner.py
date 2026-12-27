import unittest

from research_runner import build_research_report


def candles(count=150):
    rows = []
    for index in range(count):
        close = 100.0 + index * 0.1
        rows.append({
            "time": 1_800_000_000_000 + index * 900_000,
            "open": close - 0.05,
            "high": close + 0.5,
            "low": close - 0.5,
            "close": close,
            "volume": 10.0,
        })
    return rows


class ResearchRunnerTests(unittest.TestCase):
    def test_uses_actual_stop_for_matched_paper_trade_and_atr_proxy_for_rejected(self):
        rows = candles()
        signal_time = str(rows[5]["time"])
        opportunities = [
            {
                "opportunity_id": "BTC/USD|1h|LONG|" + signal_time,
                "market": "BTC/USD", "direction": "LONG", "timeframe": "1h",
                "signal_candle_time": signal_time,
                "latest_status": "APPROVED_PAPER_SIGNAL",
                "latest_context": {"price": 100.5, "atr": 2.0},
            },
            {
                "opportunity_id": "XAU/USD|1h|SHORT|" + signal_time,
                "market": "XAU/USD", "direction": "SHORT", "timeframe": "1h",
                "signal_candle_time": signal_time,
                "latest_status": "REJECTED_DECISION",
                "latest_context": {"price": 100.5, "atr": 1.5},
            },
        ]
        trades = [{
            "id": 7, "market": "BTC/USD", "direction": "LONG", "timeframe": "1h",
            "signal_candle_time": signal_time, "strategy": "FANDOGH_MULTI_FACTOR",
            "status": "CLOSED", "result": "WIN", "entry": 100.5,
            "stop_loss": 95.5, "exit_price": 110.5, "closed_at": "2026-01-01T00:00:00Z",
        }]
        report = build_research_report(
            opportunities, trades,
            {"BTC/USD": rows, "XAU/USD": rows},
            observed_at="2026-01-01T00:00:00+00:00",
        )
        self.assertEqual(report["opportunities"]["unique_records"], 2)
        self.assertEqual(report["opportunities"]["risk_distance_sources"]["ACTUAL_PAPER_STOP"], 1)
        self.assertEqual(report["opportunities"]["risk_distance_sources"]["ATR_PROXY"], 1)
        outcomes = report["opportunities"]["outcome_rows_preview"]
        self.assertTrue(any(row.get("risk_source") == "ACTUAL_PAPER_STOP" for row in outcomes))
        self.assertTrue(any(row.get("risk_source") == "ATR_PROXY" for row in outcomes))
        self.assertEqual(report["closed_paper_trades"]["gross_exit_r_total"], 2.0)
        self.assertIn("NOT_CALCULATED", report["closed_paper_trades"]["net_performance"])
        self.assertFalse(report["promotion"]["automatic_promotion"])
        self.assertFalse(report["production_policy_changed"])

    def test_missing_atr_and_no_matching_trade_are_not_given_fake_risk(self):
        rows = candles()
        signal_time = str(rows[5]["time"])
        opportunities = [{
            "opportunity_id": "BTC/USD|4h|SHORT|" + signal_time,
            "market": "BTC/USD", "direction": "SHORT", "timeframe": "4h",
            "signal_candle_time": signal_time, "latest_status": "REJECTED_DECISION",
            "latest_context": {"price": 100.0},
        }]
        report = build_research_report(
            opportunities, [], {"BTC/USD": rows, "XAU/USD": rows}
        )
        self.assertEqual(report["opportunities"]["not_evaluable_rows"], 3)
        self.assertEqual(report["opportunities"]["risk_distance_sources"], {"MISSING_RISK": 1})


if __name__ == "__main__":
    unittest.main()
