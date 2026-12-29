
import unittest

from paper_metrics import PaperMetrics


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

    def test_gross_r_uses_lot_weighted_partial_exit_allocation(self):
        record = make_record()
        record["position_size"] = {
            "quantity": 3001.0,
            "quantity_unit": "CONTRACTS",
            "underlying_quantity": 3.001,
            "contract_multiplier": 0.001,
            "contract_quantity_step": 0.1,
            "underlying_step_size": 0.0001,
            "min_underlying_quantity": 0.0001,
            "symbol": "BTC-SWAP-USDT",
            "instrument_type": "USDT_PERPETUAL",
        }
        self.assertAlmostEqual(
            PaperMetrics.trade_r_multiple(record),
            6.0021 / 3.001,
        )

    def test_mixed_r_uses_lot_weighted_remaining_stop_quantity(self):
        record = make_record(
            result="MIXED",
            evaluation="STOP_LOSS_TOUCHED",
            highest=1,
        )
        record["position_size"] = {
            "quantity": 3001.0,
            "quantity_unit": "CONTRACTS",
            "underlying_quantity": 3.001,
            "contract_multiplier": 0.001,
            "contract_quantity_step": 0.1,
            "underlying_step_size": 0.0001,
            "min_underlying_quantity": 0.0001,
            "symbol": "BTC-SWAP-USDT",
            "instrument_type": "USDT_PERPETUAL",
        }
        self.assertAlmostEqual(
            PaperMetrics.trade_r_multiple(record),
            2 * (1.0003 / 3.001) - 1,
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

    def test_stop_gap_uses_actual_adverse_fill_for_gross_r(self):
        record = make_record(
            result="LOSS",
            evaluation="STOP_LOSS_TOUCHED",
            highest=0,
        )
        record["exit_price"] = 90.0
        record["stop_gap_filled"] = True
        self.assertEqual(PaperMetrics.trade_r_multiple(record), -2.0)

    def test_mixed_stop_gap_uses_actual_fill_for_remaining_quantity(self):
        record = make_record(
            result="MIXED",
            evaluation="STOP_LOSS_TOUCHED",
            highest=1,
        )
        record["exit_price"] = 90.0
        record["stop_gap_filled"] = True
        self.assertAlmostEqual(PaperMetrics.trade_r_multiple(record), -1.0)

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

    def test_net_pnl_uses_adverse_stop_gap_fill(self):
        record = make_record(
            result="LOSS",
            evaluation="STOP_LOSS_TOUCHED",
            highest=0,
        )
        record["exit_price"] = 90.0
        record["stop_gap_filled"] = True
        record["position_size"] = {
            "quantity": 3000.0,
            "quantity_unit": "CONTRACTS",
            "underlying_quantity": 3.0,
            "contract_multiplier": 0.001,
            "contract_quantity_step": 0.1,
            "underlying_step_size": 0.0001,
            "min_underlying_quantity": 0.0001,
            "symbol": "BTC-SWAP-USDT",
            "estimated_stop_loss": 15.0,
            "instrument_type": "USDT_PERPETUAL",
        }
        record["cost_model"] = {
            "fee_rate": 0.001,
            "slippage_bps": 0,
            "source": "TEST_EXPLICIT_CONFIG",
        }
        record["funding_included"] = True
        record["funding_pnl"] = 0.0
        net = PaperMetrics.trade_net_metrics(record)
        self.assertIsNotNone(net)
        self.assertEqual(net["gross_pnl"], -30.0)

    def test_net_metrics_include_explicit_fees_and_slippage(self):
        record = make_record()
        record["market"] = "ETH/USD"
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

    def test_btc_net_metrics_use_lot_valid_partial_quantities(self):
        record = make_record()
        record["position_size"] = {
            "quantity": 3001.0,
            "quantity_unit": "CONTRACTS",
            "underlying_quantity": 3.001,
            "contract_multiplier": 0.001,
            "contract_quantity_step": 0.1,
            "underlying_step_size": 0.0001,
            "min_underlying_quantity": 0.0001,
            "symbol": "BTC-SWAP-USDT",
            "estimated_stop_loss": 15.005,
            "instrument_type": "USDT_PERPETUAL",
        }
        record["cost_model"] = {
            "fee_rate": 0.001,
            "slippage_bps": 0,
            "source": "TEST_EXPLICIT_CONFIG",
        }
        record["funding_included"] = True
        record["funding_pnl"] = 0.0
        net = PaperMetrics.trade_net_metrics(record)
        self.assertIsNotNone(net)
        self.assertAlmostEqual(net["gross_pnl"], 30.0105)

    def test_btc_net_metrics_withhold_when_lot_metadata_is_missing(self):
        record = make_record()
        record["position_size"] = {
            "quantity": 3000.0,
            "quantity_unit": "CONTRACTS",
            "underlying_quantity": 3.0,
            "contract_multiplier": 0.001,
            "symbol": "BTC-SWAP-USDT",
            "estimated_stop_loss": 15.0,
            "instrument_type": "USDT_PERPETUAL",
        }
        record["cost_model"] = {
            "fee_rate": 0.001,
            "slippage_bps": 10,
            "source": "TEST_EXPLICIT_CONFIG",
        }
        record["funding_included"] = True
        record["funding_pnl"] = 0.0
        self.assertIsNone(PaperMetrics.trade_net_metrics(record))

    def test_btc_and_xau_legacy_records_without_instrument_type_are_not_reported_as_net(self):
        for market in ("BTC/USD", "XAU/USD"):
            record = make_record()
            record["market"] = market
            record["position_size"] = {
                "underlying_quantity": 3.0,
                "estimated_stop_loss": 15.0,
            }
            record["cost_model"] = {
                "fee_rate": 0.001,
                "slippage_bps": 10,
                "source": "TEST_EXPLICIT_CONFIG",
            }
            self.assertIsNone(PaperMetrics.trade_net_metrics(record))

    def test_btc_futures_net_metrics_require_contract_consistent_sizing(self):
        record = make_record()
        record["market"] = "BTC/USD"
        record["position_size"] = {
            "quantity": 3000.0,
            "quantity_unit": "CONTRACTS",
            "underlying_quantity": 3.0,
            "contract_multiplier": 0.001,
            "contract_quantity_step": 0.1,
            "underlying_step_size": 0.0001,
            "min_underlying_quantity": 0.0001,
            "symbol": "BTC-SWAP-USDT",
            "estimated_stop_loss": 15.0,
            "instrument_type": "USDT_PERPETUAL",
        }
        record["cost_model"] = {
            "fee_rate": 0.001,
            "slippage_bps": 10,
            "source": "TEST_EXPLICIT_CONFIG",
        }
        record["funding_included"] = True
        record["funding_pnl"] = 0.0
        self.assertIsNotNone(PaperMetrics.trade_net_metrics(record))

        for changes in (
            {"quantity_unit": "BASE_ASSET"},
            {"symbol": "BTCUSDT"},
            {"contract_multiplier": 0.01},
            {"quantity": 2999.0},
        ):
            invalid = dict(record)
            invalid["position_size"] = dict(record["position_size"], **changes)
            self.assertIsNone(PaperMetrics.trade_net_metrics(invalid))

    def test_perpetual_net_metrics_are_withheld_until_funding_is_measured(self):
        record = make_record()
        record["position_size"] = {
            "quantity": 3000.0,
            "quantity_unit": "CONTRACTS",
            "underlying_quantity": 3.0,
            "contract_multiplier": 0.001,
            "contract_quantity_step": 0.1,
            "underlying_step_size": 0.0001,
            "min_underlying_quantity": 0.0001,
            "symbol": "BTC-SWAP-USDT",
            "estimated_stop_loss": 15.0,
            "instrument_type": "USDT_PERPETUAL",
        }
        record["cost_model"] = {
            "fee_rate": 0.001,
            "slippage_bps": 10,
            "source": "TEST_EXPLICIT_CONFIG",
        }
        self.assertIsNone(PaperMetrics.trade_net_metrics(record))

        base = PaperMetrics.trade_net_metrics(record, require_funding=False)
        self.assertIsNotNone(base)
        self.assertFalse(base["funding_included"])

        record["funding_included"] = True
        record["funding_pnl"] = -2.5
        net = PaperMetrics.trade_net_metrics(record)
        self.assertIsNotNone(net)
        self.assertAlmostEqual(
            net["net_pnl"],
            net["net_pnl_before_funding"] - 2.5,
        )
        self.assertAlmostEqual(net["funding_pnl"], -2.5)

    def test_perpetual_summary_reports_funding_separately(self):
        record = make_record()
        record["position_size"] = {
            "quantity": 3000.0,
            "quantity_unit": "CONTRACTS",
            "underlying_quantity": 3.0,
            "contract_multiplier": 0.001,
            "contract_quantity_step": 0.1,
            "underlying_step_size": 0.0001,
            "min_underlying_quantity": 0.0001,
            "symbol": "BTC-SWAP-USDT",
            "estimated_stop_loss": 15.0,
            "instrument_type": "USDT_PERPETUAL",
        }
        record["cost_model"] = {
            "fee_rate": 0.001,
            "slippage_bps": 10,
            "source": "TEST_EXPLICIT_CONFIG",
        }
        record["funding_included"] = True
        record["funding_pnl"] = -1.25
        summary = PaperMetrics.summarize([record])
        self.assertEqual(summary["funding_measured_signals"], 1)
        self.assertAlmostEqual(summary["total_funding_pnl"], -1.25)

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

    def test_drawdown_sorts_mixed_iso_seconds_and_milliseconds_chronologically(self):
        from datetime import datetime, timezone

        earliest_win = make_record()
        earliest_win["closed_at"] = datetime(
            2026, 12, 27, 10, 0, tzinfo=timezone.utc
        ).isoformat()

        middle_loss = make_record(
            result="LOSS",
            evaluation="STOP_LOSS_TOUCHED",
            highest=0,
        )
        middle_loss["closed_at"] = datetime(
            2026, 12, 27, 11, 0, tzinfo=timezone.utc
        ).timestamp()

        latest_loss = make_record(
            result="LOSS",
            evaluation="STOP_LOSS_TOUCHED",
            highest=0,
        )
        latest_loss["closed_at"] = int(
            datetime(
                2026, 12, 27, 12, 0, tzinfo=timezone.utc
            ).timestamp() * 1000
        )

        # Deliberately scramble insertion order and mix timestamp formats.
        summary = PaperMetrics.summarize([
            latest_loss,
            earliest_win,
            middle_loss,
        ])

        self.assertEqual(summary["total_gross_r"], 0.0)
        self.assertEqual(summary["max_drawdown_r"], 2.0)

    def test_invalid_timestamps_remain_stable_after_valid_timestamps(self):
        valid_win = make_record()
        valid_win["closed_at"] = "2026-12-27T10:00:00Z"

        invalid_loss = make_record(
            result="LOSS",
            evaluation="STOP_LOSS_TOUCHED",
            highest=0,
        )
        invalid_loss["closed_at"] = "not-a-timestamp"

        summary = PaperMetrics.summarize([invalid_loss, valid_win])

        # Invalid legacy timestamps are retained and placed after known chronology.
        self.assertEqual(summary["max_drawdown_r"], 1.0)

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


if __name__ == "__main__":
    unittest.main(verbosity=2)
