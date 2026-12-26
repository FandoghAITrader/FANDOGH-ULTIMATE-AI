
import unittest

from paper_metrics import PaperMetrics
from walk_forward_backtest import WalkForwardBacktester


def make_record(
    direction="LONG",
    status="CLOSED",
    result="WIN",
    evaluation="TP3_TOUCHED",
    highest=3,
):
    if direction == "LONG":
        entry = 100
        stop = 95
        targets = [105, 110, 115]
    else:
        entry = 100
        stop = 105
        targets = [95, 90, 85]

    return {
        "market": "BTC/USD",
        "direction": direction,
        "mode": "PAPER_ONLY",
        "status": status,
        "result": result,
        "evaluation_status": evaluation,
        "entry": entry,
        "stop_loss": stop,
        "take_profits": targets,
        "highest_target_hit": highest,
        "exit_price": targets[2],
    }


class PaperMetricsTests(unittest.TestCase):

    def test_long_tp3_returns_two_r(self):
        self.assertEqual(
            PaperMetrics.trade_r_multiple(make_record()),
            2.0,
        )

    def test_short_tp3_returns_two_r(self):
        self.assertEqual(
            PaperMetrics.trade_r_multiple(
                make_record(direction="SHORT")
            ),
            2.0,
        )

    def test_stop_before_any_target_returns_minus_one_r(self):
        record = make_record(
            result="LOSS",
            evaluation="STOP_LOSS_TOUCHED",
            highest=0,
        )
        self.assertEqual(
            PaperMetrics.trade_r_multiple(record),
            -1.0,
        )

    def test_tp1_then_stop_returns_negative_one_third_r(self):
        record = make_record(
            result="MIXED",
            evaluation="STOP_LOSS_TOUCHED",
            highest=1,
        )
        self.assertAlmostEqual(
            PaperMetrics.trade_r_multiple(record),
            -1 / 3,
        )

    def test_tp2_then_stop_returns_positive_two_thirds_r(self):
        record = make_record(
            result="MIXED",
            evaluation="STOP_LOSS_TOUCHED",
            highest=2,
        )
        self.assertAlmostEqual(
            PaperMetrics.trade_r_multiple(record),
            2 / 3,
        )

    def test_manual_close_without_target_uses_exit_price(self):
        record = make_record(
            result="BREAKEVEN",
            evaluation="MANUALLY_CLOSED",
            highest=0,
        )
        record["exit_price"] = 110

        self.assertEqual(
            PaperMetrics.trade_r_multiple(record),
            2.0,
        )

    def test_long_manual_close_after_tp1(self):
        record = make_record(
            result="BREAKEVEN",
            evaluation="MANUALLY_CLOSED",
            highest=1,
        )
        record["exit_price"] = 110

        self.assertAlmostEqual(
            PaperMetrics.trade_r_multiple(record),
            5 / 3,
        )

    def test_long_manual_close_after_tp2(self):
        record = make_record(
            result="BREAKEVEN",
            evaluation="MANUALLY_CLOSED",
            highest=2,
        )
        record["exit_price"] = 100

        self.assertAlmostEqual(
            PaperMetrics.trade_r_multiple(record),
            1.0,
        )

    def test_short_manual_close_after_tp1(self):
        record = make_record(
            direction="SHORT",
            result="BREAKEVEN",
            evaluation="MANUALLY_CLOSED",
            highest=1,
        )
        record["exit_price"] = 90

        self.assertAlmostEqual(
            PaperMetrics.trade_r_multiple(record),
            5 / 3,
        )

    def test_short_manual_close_after_tp2(self):
        record = make_record(
            direction="SHORT",
            result="BREAKEVEN",
            evaluation="MANUALLY_CLOSED",
            highest=2,
        )
        record["exit_price"] = 100

        self.assertAlmostEqual(
            PaperMetrics.trade_r_multiple(record),
            1.0,
        )

    def test_open_signal_is_not_measured(self):
        record = make_record(
            status="OPEN",
            result=None,
            evaluation="PENDING",
            highest=0,
        )
        self.assertIsNone(
            PaperMetrics.trade_r_multiple(record)
        )

    def test_non_paper_record_is_not_measured(self):
        record = make_record()
        record["mode"] = "LIVE"

        self.assertIsNone(
            PaperMetrics.trade_r_multiple(record)
        )

    def test_invalid_target_order_is_rejected(self):
        record = make_record()
        record["take_profits"] = [110, 105, 115]

        self.assertIsNone(
            PaperMetrics.trade_r_multiple(record)
        )

    def test_cost_model_requires_both_market_specific_inputs(self):
        self.assertIsNone(PaperMetrics.configured_cost_model("BTC/USD", {}))
        self.assertIsNone(PaperMetrics.configured_cost_model("BTC/USD", {
            "PAPER_BTC_FEE_RATE": "0.001",
        }))
        model = PaperMetrics.configured_cost_model("BTC/USD", {
            "PAPER_BTC_FEE_RATE": "0.001",
            "PAPER_BTC_SLIPPAGE_BPS": "8",
        })
        self.assertEqual(model["fee_rate"], 0.001)
        self.assertEqual(model["slippage_bps"], 8.0)
        self.assertIn("BTC", model["source"])

    def test_cost_models_are_isolated_by_market(self):
        env = {
            "PAPER_BTC_FEE_RATE": "0.001",
            "PAPER_BTC_SLIPPAGE_BPS": "8",
            "PAPER_XAU_FEE_RATE": "0.002",
            "PAPER_XAU_SLIPPAGE_BPS": "12",
        }
        btc = PaperMetrics.configured_cost_model("BTC/USD", env)
        xau = PaperMetrics.configured_cost_model("XAU/USD", env)
        self.assertEqual(btc["fee_rate"], 0.001)
        self.assertEqual(xau["fee_rate"], 0.002)
        self.assertEqual(xau["slippage_bps"], 12.0)

    def test_invalid_cost_configuration_is_rejected(self):
        with self.assertRaises(ValueError):
            PaperMetrics.configured_cost_model("BTC/USD", {
                "PAPER_BTC_FEE_RATE": "nan",
                "PAPER_BTC_SLIPPAGE_BPS": "8",
            })
        with self.assertRaises(ValueError):
            PaperMetrics.configured_cost_model("BTC/USD", {
                "PAPER_BTC_FEE_RATE": "0.001",
                "PAPER_BTC_SLIPPAGE_BPS": "1001",
            })

    def test_net_metrics_include_explicit_fees_and_slippage(self):
        record = make_record()
        record["position_size"] = {
            "underlying_quantity": 3.0,
            "estimated_stop_loss": 15.0,
        }
        record["cost_model"] = {
            "fee_rate": 0.001,
            "slippage_bps": 10,
            "source": "TEST_EXPLICIT_CONFIG",
        }
        net = PaperMetrics.trade_net_metrics(record)
        self.assertIsNotNone(net)
        self.assertLess(net["net_pnl"], net["gross_pnl"])
        self.assertGreater(net["fees"], 0)
        self.assertGreater(net["slippage_cost"], 0)
        self.assertLess(net["net_r"], 2.0)

    def test_net_metrics_are_unavailable_without_explicit_costs(self):
        record = make_record()
        record["position_size"] = {
            "underlying_quantity": 3.0,
            "estimated_stop_loss": 15.0,
        }
        self.assertIsNone(PaperMetrics.trade_net_metrics(record))
        summary = PaperMetrics.summarize([record])
        self.assertFalse(summary["costs_included"])
        self.assertIsNone(summary["total_net_r"])

    def test_summary_calculates_total_and_average_r(self):
        records = [
            make_record(),
            make_record(
                result="LOSS",
                evaluation="STOP_LOSS_TOUCHED",
                highest=0,
            ),
        ]

        summary = PaperMetrics.summarize(records)

        self.assertEqual(summary["measured_signals"], 2)
        self.assertEqual(summary["positive_r"], 1)
        self.assertEqual(summary["negative_r"], 1)
        self.assertEqual(summary["total_gross_r"], 1.0)
        self.assertEqual(summary["average_gross_r"], 0.5)

    def test_market_summary_keeps_markets_separate(self):
        btc = make_record()
        gold = make_record(direction="SHORT")
        gold["market"] = "XAU/USD"

        summary = PaperMetrics.summarize_by_market(
            [btc, gold]
        )

        self.assertIn("BTC/USD", summary)
        self.assertIn("XAU/USD", summary)
        self.assertEqual(
            summary["BTC/USD"]["measured_signals"],
            1,
        )
        self.assertEqual(
            summary["XAU/USD"]["measured_signals"],
            1,
        )

    def test_invalid_long_stop_is_rejected_for_loss(self):
        record = make_record(
            result="LOSS",
            evaluation="STOP_LOSS_TOUCHED",
            highest=0,
        )
        record["stop_loss"] = 105

        self.assertIsNone(
            PaperMetrics.trade_r_multiple(record)
        )

    def test_invalid_stop_is_rejected_for_manual_close(self):
        record = make_record(
            result="BREAKEVEN",
            evaluation="MANUALLY_CLOSED",
            highest=0,
        )
        record["stop_loss"] = 105
        record["exit_price"] = 110

        self.assertIsNone(
            PaperMetrics.trade_r_multiple(record)
        )

    def test_invalid_targets_are_rejected_even_for_loss(self):
        record = make_record(
            result="LOSS",
            evaluation="STOP_LOSS_TOUCHED",
            highest=0,
        )
        record["take_profits"] = [105, 104, 115]

        self.assertIsNone(
            PaperMetrics.trade_r_multiple(record)
        )

    def test_invalid_short_stop_is_rejected(self):
        record = make_record(
            direction="SHORT",
            result="LOSS",
            evaluation="STOP_LOSS_TOUCHED",
            highest=0,
        )
        record["stop_loss"] = 95

        self.assertIsNone(
            PaperMetrics.trade_r_multiple(record)
        )


    def test_summary_reports_expectancy_win_rate_and_drawdown(self):
        win = make_record()
        loss = make_record(
            result="LOSS",
            evaluation="STOP_LOSS_TOUCHED",
            highest=0,
        )
        breakeven = make_record(
            result="BREAKEVEN",
            evaluation="MANUALLY_CLOSED",
            highest=0,
        )
        breakeven["exit_price"] = 100

        summary = PaperMetrics.summarize([win, loss, breakeven])

        self.assertEqual(summary["measured_signals"], 3)
        self.assertAlmostEqual(summary["expectancy_gross_r"], 1 / 3, places=4)
        self.assertEqual(summary["win_rate_percent"], 50.0)
        self.assertEqual(summary["average_win_r"], 2.0)
        self.assertEqual(summary["average_loss_r"], -1.0)
        self.assertEqual(summary["max_drawdown_r"], 1.0)
        self.assertEqual(
            summary["drawdown_method"],
            "CLOSED_TRADE_EQUITY_IN_R",
        )

    def test_summary_groups_by_strategy_and_timeframe(self):
        trend = make_record()
        trend["strategy"] = "TREND_FOLLOWING"
        trend["market_context"] = {"timeframe": "1h"}

        momentum = make_record(
            result="LOSS",
            evaluation="STOP_LOSS_TOUCHED",
            highest=0,
        )
        momentum["strategy"] = "MOMENTUM"
        momentum["market_context"] = {"timeframe": "15m"}

        by_strategy = PaperMetrics.summarize_by_strategy(
            [trend, momentum]
        )
        by_timeframe = PaperMetrics.summarize_by_timeframe(
            [trend, momentum]
        )

        self.assertEqual(
            set(by_strategy),
            {"TREND_FOLLOWING", "MOMENTUM"},
        )
        self.assertEqual(set(by_timeframe), {"1h", "15m"})
        self.assertEqual(
            by_timeframe["1h"]["measured_signals"],
            1,
        )

    def test_summary_grouping_rejects_unsupported_fields(self):
        with self.assertRaises(ValueError):
            PaperMetrics.summarize_by_field([], "account_balance")


    def test_vip0_fee_and_slippage_scenarios_are_explicit(self):
        for slippage in (2, 5, 10):
            model = PaperMetrics.configured_cost_model("BTC/USD", {
                "PAPER_BTC_FEE_RATE": "0.0008",
                "PAPER_BTC_SLIPPAGE_BPS": str(slippage),
            })
            self.assertEqual(model["fee_rate"], 0.0008)
            self.assertEqual(model["slippage_bps"], float(slippage))

    def test_perpetual_costs_report_before_funding_but_withhold_final_net(self):
        costs = WalkForwardBacktester._trade_costs(
            direction="LONG",
            entry=100.0,
            exit_prices=[105.0, 110.0, 115.0],
            position_size={"underlying_quantity": 3.0},
            cost_model={"fee_rate": 0.0008, "slippage_bps": 5, "source": "TEST"},
            instrument_type="USDT_PERPETUAL",
        )
        self.assertIsNotNone(costs)
        self.assertGreater(costs["fees"], 0)
        self.assertGreater(costs["slippage_cost"], 0)
        self.assertIsNotNone(costs["net_pnl_before_funding"])
        self.assertIsNone(costs["net_pnl"])
        self.assertEqual(costs["net_pnl_status"], "FUNDING_NOT_INCLUDED")

    def test_spot_costs_can_report_net_after_fees_and_slippage(self):
        costs = WalkForwardBacktester._trade_costs(
            direction="SHORT",
            entry=100.0,
            exit_prices=[95.0, 90.0, 85.0],
            position_size={"underlying_quantity": 3.0},
            cost_model={"fee_rate": 0.0008, "slippage_bps": 2, "source": "TEST"},
            instrument_type="SPOT",
        )
        self.assertIsNotNone(costs)
        self.assertIsNotNone(costs["net_pnl"])
        self.assertEqual(costs["net_pnl"], costs["net_pnl_before_funding"])
        self.assertEqual(costs["net_pnl_status"], "SPOT_COSTS_APPLIED")

    def test_partial_exit_costs_charge_remaining_quantity_at_final_exit(self):
        costs = WalkForwardBacktester._trade_costs(
            direction="LONG",
            entry=100.0,
            exit_prices=[105.0, 95.0],
            position_size={"underlying_quantity": 3.0},
            cost_model={"fee_rate": 0.001, "slippage_bps": 0, "source": "TEST"},
            instrument_type="USDT_PERPETUAL",
        )
        self.assertAlmostEqual(costs["gross_pnl"], -5.0)
        self.assertAlmostEqual(costs["fees"], 0.595)
        self.assertAlmostEqual(costs["net_pnl_before_funding"], -5.595)
        self.assertIsNone(costs["net_pnl"])

    def test_stop_before_first_target_closes_full_quantity_for_costs(self):
        costs = WalkForwardBacktester._trade_costs(
            direction="SHORT",
            entry=100.0,
            exit_prices=[105.0],
            position_size={"underlying_quantity": 3.0},
            cost_model={"fee_rate": 0.001, "slippage_bps": 0, "source": "TEST"},
            instrument_type="USDT_PERPETUAL",
        )
        self.assertAlmostEqual(costs["gross_pnl"], -15.0)
        self.assertAlmostEqual(costs["fees"], 0.615)
        self.assertAlmostEqual(costs["net_pnl_before_funding"], -15.615)

if __name__ == "__main__":
    unittest.main(verbosity=2)
