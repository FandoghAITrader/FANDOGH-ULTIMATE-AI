import tempfile
import unittest
from pathlib import Path

from scripts.run_available_history_research import (
    FEEDS, adx_regimes, build_console_summary, evaluate, load_feed, resolve_bar_exit, summarize_trades,
)


class AvailableHistoryResearchTests(unittest.TestCase):
    def make_rows(self, count=140):
        rows = []
        price = 100.0
        for index in range(count):
            price += 0.15 if index < 70 else -0.22
            rows.append({
                "time": (index + 1) * 300_000,
                "open": price - 0.05, "high": price + 0.5,
                "low": price - 0.5, "close": price, "volume": 10.0,
            })
        return rows

    def test_console_summary_exposes_oos_and_directional_diagnostics(self):
        report = {
            "status": "RESEARCH_ONLY",
            "candles": 200,
            "closed_trade_metrics": {"trades": 12},
            "direction_breakdown": {"LONG": {"trades": 7}},
            "regime_direction_breakdown": {"TREND:LONG": {"trades": 5}},
            "cost_sensitivity_only_not_actual_costs": [{"is_actual_fee_estimate": False}],
            "chronological_validation": {
                "method": "70/30 chronological split",
                "split_time_utc": "2026-01-01T00:00:00+00:00",
                "in_sample": {
                    "status": "RESEARCH_ONLY",
                    "closed_trade_metrics": {"trades": 8},
                    "regime_direction_breakdown": {"TREND:LONG": {"trades": 4}},
                },
                "out_of_sample": {
                    "status": "RESEARCH_ONLY",
                    "closed_trade_metrics": {"trades": 4},
                    "regime_direction_breakdown": {"TREND:SHORT": {"trades": 2}},
                },
            },
        }
        result = build_console_summary({"BTC:5m": report})
        feed = result["feeds"]["BTC:5m"]
        self.assertFalse(result["production_signal_engine_used"])
        self.assertFalse(result["actual_exchange_costs_applied"])
        self.assertEqual(feed["direction_breakdown"]["LONG"]["trades"], 7)
        self.assertEqual(
            feed["chronological_validation"]["out_of_sample"]["closed_trade_metrics"]["trades"],
            4,
        )
        self.assertIn("TREND:SHORT",
                      feed["chronological_validation"]["out_of_sample"]["regime_direction_breakdown"])


    def test_short_history_is_not_misreported_as_backtest(self):
        result = evaluate(self.make_rows(50))
        self.assertEqual(result["status"], "INSUFFICIENT_SAMPLE")
        self.assertEqual(result["trades"], [])

    def test_valid_history_is_labeled_research_only(self):
        result = evaluate(self.make_rows())
        self.assertEqual(result["status"], "RESEARCH_ONLY")
        self.assertIn("NOT the production", result["limitations"][0])
        self.assertIn("cost_sensitivity_only_not_actual_costs", result)
        self.assertNotIn("net_pnl", result)

    def test_long_stop_gap_fills_at_open_not_stop(self):
        bar = {"open": 98.0, "high": 100.0, "low": 97.0, "close": 99.0}
        price, reason, pnl_r = resolve_bar_exit("LONG", bar, 100.0, 99.0, 102.0, 1.0)
        self.assertEqual((price, reason), (98.0, "GAP_STOP"))
        self.assertEqual(pnl_r, -2.0)

    def test_short_target_gap_fills_at_open(self):
        bar = {"open": 97.0, "high": 99.0, "low": 96.0, "close": 98.0}
        price, reason, pnl_r = resolve_bar_exit("SHORT", bar, 100.0, 101.0, 98.0, 1.0)
        self.assertEqual((price, reason), (97.0, "GAP_TARGET"))
        self.assertEqual(pnl_r, 3.0)

    def test_intrabar_double_touch_is_stop_first(self):
        bar = {"open": 100.0, "high": 103.0, "low": 98.0, "close": 101.0}
        price, reason, pnl_r = resolve_bar_exit("LONG", bar, 100.0, 99.0, 102.0, 1.0)
        self.assertEqual((price, reason, pnl_r), (99.0, "AMBIGUOUS_STOP_FIRST", -1.0))

    def test_cost_sensitivity_is_separate_from_actual_fees(self):
        trades = [
            {"direction": "LONG", "exit_reason": "TARGET", "gross_r": 2.0},
            {"direction": "SHORT", "exit_reason": "STOP", "gross_r": -1.0},
        ]
        report = summarize_trades(trades)
        self.assertEqual(report["closed_trade_metrics"]["gross_r_total"], 1.0)
        self.assertEqual(report["cost_sensitivity_only_not_actual_costs"][0]["net_r_sensitivity"], 0.96)
        self.assertFalse(report["cost_sensitivity_only_not_actual_costs"][0]["is_actual_fee_estimate"])

    def test_regime_labels_are_causal_and_complete(self):
        rows = self.make_rows(140)
        labels = adx_regimes(rows)
        self.assertEqual(len(labels), len(rows))
        changed_future = [dict(row) for row in rows]
        for row in changed_future[100:]:
            row["high"] += 500
            row["low"] -= 500
        changed_labels = adx_regimes(changed_future)
        self.assertEqual(labels[:100], changed_labels[:100])
        self.assertTrue(set(labels).issubset({"UNKNOWN", "TREND", "RANGE", "TRANSITION"}))

    def test_regime_breakdown_is_descriptive_and_complete(self):
        trades = [
            {"direction": "LONG", "regime": "TREND", "exit_reason": "TARGET", "gross_r": 2.0},
            {"direction": "SHORT", "regime": "RANGE", "exit_reason": "STOP", "gross_r": -1.0},
        ]
        report = summarize_trades(trades)
        self.assertEqual(report["regime_breakdown"]["TREND"]["trades"], 1)
        self.assertEqual(report["regime_breakdown"]["RANGE"]["gross_r_total"], -1.0)
        self.assertEqual(report["regime_breakdown"]["TRANSITION"]["trades"], 0)

    def test_regime_direction_crosstab_and_evidence_thresholds(self):
        trades = (
            [{"direction": "LONG", "regime": "TREND", "exit_reason": "TARGET", "gross_r": 2.0}
             for _ in range(10)]
            + [{"direction": "SHORT", "regime": "RANGE", "exit_reason": "STOP", "gross_r": -1.0}
               for _ in range(3)]
        )
        report = summarize_trades(trades)
        trend_long = report["regime_direction_breakdown"]["TREND:LONG"]
        range_short = report["regime_direction_breakdown"]["RANGE:SHORT"]
        self.assertEqual(trend_long["trades"], 10)
        self.assertEqual(trend_long["evidence_level"], "EXPLORATORY_ONLY")
        self.assertEqual(range_short["trades"], 3)
        self.assertEqual(range_short["evidence_level"], "INSUFFICIENT_SAMPLE")
        self.assertEqual(
            report["regime_direction_breakdown"]["TREND:SHORT"]["evidence_level"],
            "INSUFFICIENT_SAMPLE",
        )

    def test_chronological_oos_excludes_pre_split_entries(self):
        rows = self.make_rows(180)
        split = 70
        result = evaluate(rows, start_index=split)
        self.assertEqual(result["status"], "RESEARCH_ONLY")
        self.assertTrue(result["trades"])
        split_time = rows[split]["time"]
        self.assertTrue(all(
            int(__import__("datetime").datetime.fromisoformat(
                trade["signal_time_utc"].replace("Z", "+00:00")
            ).timestamp() * 1000) >= split_time
            for trade in result["trades"]
        ))

    def test_chronological_segment_never_uses_future_exit_candles(self):
        rows = self.make_rows(180)
        end = 100
        result = evaluate(rows, end_index=end)
        self.assertEqual(result["status"], "RESEARCH_ONLY")
        cutoff = rows[end-1]["time"]
        self.assertTrue(all(
            int(__import__("datetime").datetime.fromisoformat(
                trade["exit_time_utc"].replace("Z", "+00:00")
            ).timestamp() * 1000) <= cutoff
            for trade in result["trades"]
        ))


    def test_configured_research_feeds_are_only_toobit_perpetual_contracts(self):
        markets = {market for market, _interval in FEEDS}
        self.assertEqual(markets, {"BTC_USDT_PERPETUAL", "XAU_USDT_PERPETUAL"})
        self.assertTrue(all(market.endswith("_PERPETUAL") for market, _ in FEEDS))

    def test_archive_gap_fails_closed(self):
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp) / "BTC_USDT_PERPETUAL" / "5m"
            folder.mkdir(parents=True)
            path = folder / "2026-01-01.csv"
            path.write_text(
                "time,open,high,low,close,volume\n"
                "300000,100,101,99,100,1\n"
                "900000,100,101,99,100,1\n",
                encoding="utf-8",
            )
            with self.assertRaisesRegex(ValueError, "gap"):
                load_feed(temp, "BTC_USDT_PERPETUAL", "5m", 300_000)


if __name__ == "__main__":
    unittest.main()
