import unittest

import pandas as pd

from walk_forward_backtest import WalkForwardBacktester


class FakeRiskEngine:
    max_risk_percent = 1.0

    def calculate(self, direction, entry, atr, account_balance, tick_size=None):
        distance = 1.0
        if direction == "LONG":
            stop = entry - distance
            targets = [entry + 1.0, entry + 2.0, entry + 3.0]
        else:
            stop = entry + distance
            targets = [entry - 1.0, entry - 2.0, entry - 3.0]
        return {
            "entry": entry,
            "stop_loss": stop,
            "take_profits": targets,
            "risk_amount": account_balance * 0.01,
        }


def candles(rows):
    return pd.DataFrame([
        {
            "time": 1_700_000_000_000 + index * 60_000,
            "open": row[0],
            "high": row[1],
            "low": row[2],
            "close": row[3],
            "volume": 10.0,
        }
        for index, row in enumerate(rows)
    ])


class WalkForwardBacktesterTests(unittest.TestCase):
    def setUp(self):
        self.engine = WalkForwardBacktester(risk_engine=FakeRiskEngine())

    def test_entry_is_next_candle_open_and_only_closed_history_is_passed(self):
        frame = candles([
            (100, 101, 99, 100),
            (100, 101, 99, 100),
            (100, 101, 99, 100),
            (100, 101.2, 99.5, 101),
            (101, 102.2, 100.5, 102),
            (102, 103.2, 101.5, 103),
            (103, 103.5, 102.5, 103),
            (103, 103.5, 102.5, 103),
        ])
        seen = []

        def provider(history):
            seen.append(history.copy())
            if len(history) == 3:
                return {
                    "signal": "LONG",
                    "atr": 1.0,
                    "strategy": "TREND_FOLLOWING",
                    "signal_context": {"market_regime": "TREND", "rsi": 58.0},
                    "signal_reasons": ["trend aligned"],
                }
            return {"signal": "WAIT"}

        result = self.engine.run(
            frame, provider, "BTC/USD", "1m",
            warmup=3, test_window=5, step=5,
        )

        trade = result["trades"][0]
        self.assertEqual(trade["entry_index"], 3)
        self.assertEqual(trade["entry"], 100.0)
        self.assertEqual(trade["entry_candle_time"], int(frame.iloc[3]["time"]))
        self.assertEqual(trade["status"], "CLOSED")
        self.assertEqual(trade["reason"], "TP3")
        self.assertEqual(trade["signal_context"]["market_regime"], "TREND")
        self.assertEqual(trade["signal_context"]["rsi"], 58.0)
        self.assertEqual(trade["signal_reasons"], ["trend aligned"])
        self.assertEqual(result["actual_test_candles"], 5)
        self.assertTrue(result["test_window_complete"])
        self.assertEqual(result["test_window_status"], "COMPLETE")
        self.assertEqual(result["test_window_coverage_percent"], 100.0)
        self.assertEqual(result["folds"][0]["test_candles"], 5)
        self.assertIsInstance(trade["exit_candle_time"], int)
        self.assertEqual(len(trade["target_hit_candle_times"]), 3)
        self.assertTrue(all(
            isinstance(value, int) for value in trade["target_hit_candle_times"]
        ))
        self.assertAlmostEqual(trade["gross_r"], 2.0)
        self.assertEqual(result["summary"]["closed_trades"], 1)
        self.assertEqual(
            result["signal_context_diagnostics"]["signals_with_context"], 1
        )
        self.assertEqual(
            result["signal_context_diagnostics"]["dimensions"]["market_regime"]["TREND"]["wins"],
            1,
        )
        self.assertEqual(
            result["summary_by_strategy"]["TREND_FOLLOWING"]["closed_trades"], 1
        )
        self.assertFalse(result["costs_included"])
        self.assertIn("1M_PREFERRED_15M_EXACT_BOUNDARY_MARK_OPEN_PROXY", result["funding_policy"])
        self.assertIsNone(result["net_pnl"])
        self.assertTrue(all(
            int(history.iloc[-1]["time"]) < int(frame.iloc[min(len(history), 7)]["time"])
            for history in seen if len(history) == 3
        ))

    def test_stop_and_target_in_same_candle_are_excluded_as_ambiguous(self):
        frame = candles([
            (100, 101, 99, 100),
            (100, 101, 99, 100),
            (100, 101, 99, 100),
            (100, 101.2, 98.5, 100),
            (100, 101, 99.5, 100),
        ])

        def provider(history):
            return {"signal": "LONG", "atr": 1.0} if len(history) == 3 else {"signal": "WAIT"}

        result = self.engine.run(
            frame, provider, "BTC/USD", "1m",
            warmup=3, test_window=2,
        )
        self.assertEqual(result["trades"][0]["status"], "AMBIGUOUS")
        self.assertEqual(result["summary"]["ambiguous_trades"], 1)
        self.assertEqual(result["summary"]["closed_trades"], 0)

    def test_open_trade_at_test_window_end_is_unresolved_not_a_win(self):
        frame = candles([
            (100, 101, 99, 100),
            (100, 101, 99, 100),
            (100, 101, 99, 100),
            (100, 100.5, 99.5, 100),
            (100, 100.5, 99.5, 100),
        ])

        def provider(history):
            return {"signal": "LONG", "atr": 1.0} if len(history) == 3 else {"signal": "WAIT"}

        result = self.engine.run(
            frame, provider, "BTC/USD", "1m",
            warmup=3, test_window=2,
        )
        self.assertEqual(result["trades"][0]["status"], "UNRESOLVED")
        self.assertEqual(result["summary"]["unresolved_trades"], 1)
        self.assertEqual(result["summary"]["closed_trades"], 0)

    def test_excessive_next_open_gap_rejects_candidate(self):
        frame = candles([
            (100, 101, 99, 100),
            (100, 101, 99, 100),
            (100, 101, 99, 100),
            (103, 104, 102, 103),
            (103, 104, 102, 103),
            (103, 104, 102, 103),
        ])

        def provider(history):
            if len(history) == 3:
                return {
                    "signal": "LONG",
                    "atr": 1.0,
                    "reference_entry": 100.0,
                    "quality_score": 80,
                }
            return {"signal": "WAIT"}

        result = self.engine.run(
            frame, provider, "BTC/USD", "1m",
            warmup=3, test_window=3,
        )
        self.assertEqual(result["trades"][0]["status"], "REJECTED")
        self.assertEqual(
            result["trades"][0]["reason"],
            "NEXT_OPEN_EXCEEDED_MAX_ATR_DEVIATION",
        )
        self.assertEqual(result["summary"]["rejected_entries"], 1)
        self.assertEqual(result["summary"]["closed_trades"], 0)

    def test_gap_through_stop_uses_worse_open_fill(self):
        frame = candles([
            (100, 101, 99, 100),
            (100, 101, 99, 100),
            (100, 101, 99, 100),
            (100, 100.5, 99.5, 100),
            (97, 98, 96, 97),
            (97, 98, 96, 97),
        ])

        def provider(history):
            return {"signal": "LONG", "atr": 1.0} if len(history) == 3 else {"signal": "WAIT"}

        result = self.engine.run(
            frame, provider, "BTC/USD", "1m",
            warmup=3, test_window=3,
        )
        trade = result["trades"][0]
        self.assertEqual(trade["reason"], "STOP_LOSS")
        self.assertEqual(trade["exit_price"], 97.0)
        self.assertEqual(trade["gross_r"], -3.0)

    def test_perpetual_fee_and_slippage_are_applied_but_net_is_withheld_for_funding(self):
        costs = self.engine._trade_costs(
            "LONG", 100.0, [105.0, 110.0, 115.0],
            {"quantity": 3.0, "contract_multiplier": 1.0,
             "contract_quantity_step": 1.0, "underlying_step_size": 1.0,
             "min_underlying_quantity": 1.0, "underlying_quantity": 3.0},
            {"fee_rate": 0.001, "slippage_bps": 10, "source": "TEST"},
            "USDT_PERPETUAL",
        )
        self.assertIsNotNone(costs)
        self.assertEqual(costs["net_pnl_status"], "FUNDING_NOT_INCLUDED")
        self.assertIsNone(costs["net_pnl"])
        self.assertLess(costs["net_pnl_before_funding"], costs["gross_pnl"])
        self.assertGreater(costs["fees"], 0)
        self.assertGreater(costs["slippage_cost"], 0)

    def test_lot_valid_partial_exit_weights_are_used_for_gross_r(self):
        value = self.engine._trade_result(
            "LONG", 100.0, 99.0, [105.0, 110.0, 115.0], 3,
            weights=[0.3, 0.3, 0.4],
        )
        self.assertAlmostEqual(value, 10.5)

    def test_perpetual_costs_use_lot_valid_exit_quantities(self):
        position = {
            "quantity": 10.0,
            "contract_multiplier": 0.01,
            "contract_quantity_step": 1.0,
            "underlying_step_size": 0.01,
            "min_underlying_quantity": 0.01,
            "underlying_quantity": 0.1,
        }
        costs = self.engine._trade_costs(
            "LONG", 100.0, [105.0, 110.0, 115.0],
            position,
            {"fee_rate": 0.001, "slippage_bps": 0, "source": "TEST"},
            "USDT_PERPETUAL",
        )
        self.assertIsNotNone(costs)
        self.assertAlmostEqual(costs["gross_pnl"], 1.05)

    def test_perpetual_costs_reject_position_without_lot_metadata(self):
        costs = self.engine._trade_costs(
            "LONG", 100.0, [105.0, 110.0, 115.0],
            {"underlying_quantity": 3.0},
            {"fee_rate": 0.001, "slippage_bps": 10, "source": "TEST"},
            "USDT_PERPETUAL",
        )
        self.assertIsNone(costs)

    def test_unknown_instrument_type_does_not_assume_spot_costs(self):
        costs = self.engine._trade_costs(
            "LONG", 100.0, [105.0, 110.0, 115.0],
            {"underlying_quantity": 3.0},
            {"fee_rate": 0.001, "slippage_bps": 10, "source": "TEST"},
            None,
        )
        self.assertIsNone(costs)

    def test_perpetual_net_pnl_is_withheld_without_funding_data(self):
        costs = self.engine._trade_costs(
            "LONG", 100.0, [105.0, 110.0, 115.0],
            {"quantity": 3.0, "contract_multiplier": 1.0,
             "contract_quantity_step": 1.0, "underlying_step_size": 1.0,
             "min_underlying_quantity": 1.0, "underlying_quantity": 3.0},
            {"fee_rate": 0.001, "slippage_bps": 10, "source": "TEST"},
            "USDT_PERPETUAL",
        )
        self.assertIsNotNone(costs)
        self.assertIsNone(costs["net_pnl"])
        self.assertIsNotNone(costs["net_pnl_before_funding"])
        self.assertFalse(costs["funding_included"])
        self.assertEqual(costs["net_pnl_status"], "FUNDING_NOT_INCLUDED")

    def test_spot_rules_are_rejected_by_backtest_simulator(self):
        frame = candles([
            (100, 101, 99, 100), (100, 101, 99, 100),
            (100, 101, 99, 100), (100, 101.2, 99.5, 101),
            (101, 102.2, 100.5, 102), (102, 103.2, 101.5, 103),
            (103, 103.5, 102.5, 103), (103, 103.5, 102.5, 103),
        ])
        spot_rules = {"market":"BTC/USD","symbol":"BTCUSDT","instrument_type":"SPOT","quantity_unit":"BASE_ASSET"}
        def provider(history):
            return {"signal":"LONG","atr":1.0} if len(history)==3 else {"signal":"WAIT"}
        result = self.engine.run(frame,provider,"BTC/USD","1m",warmup=3,test_window=5,trading_rules=spot_rules)
        self.assertEqual(result["trades"][0]["status"],"REJECTED")
        self.assertEqual(result["trades"][0]["reason"],"NON_PERPETUAL_INSTRUMENT_REJECTED")
        self.assertEqual(result["trades"][0]["execution_class"],"INVALID_INSTRUMENT_REJECTED")

    def test_spot_short_is_rejected_not_synthesized(self):
        frame = candles([(100,100.5,99.5,100),(100,100.5,98.8,99),(99,99.5,97.8,98),(98,98.5,96.8,97),(97,97.5,96.5,97)])
        result = self.engine._simulate_trade(frame,0,"SHORT",1.0,1000.0,1.0,None,
            trading_rules={"instrument_type":"SPOT","symbol":"BTCUSDT"},
            cost_model={"fee_rate":0.001,"slippage_bps":2.0})
        self.assertEqual(result["status"],"REJECTED")
        self.assertEqual(result["reason"],"NON_PERPETUAL_INSTRUMENT_REJECTED")
        self.assertIsNone(result["position_size"])

    def test_gold_contract_multiplier_is_applied_to_paper_size(self):
        frame = candles([
            (100, 101, 99, 100),
            (100, 101, 99, 100),
            (100, 101, 99, 100),
            (100, 101.2, 99.5, 101),
            (101, 102.2, 100.5, 102),
            (102, 103.2, 101.5, 103),
            (103, 103.5, 102.5, 103),
            (103, 103.5, 102.5, 103),
        ])
        rules = {
            "market": "XAU/USD",
            "symbol": "XAU-SWAP-USDT",
            "instrument_type": "USDT_PERPETUAL",
            "quantity_unit": "CONTRACTS",
            "lot_size_unit": "BASE_ASSET",
            "contract_multiplier": "0.01",
            "min_trade_precision": "0.1",
            "min_qty": "0.01",
            "max_qty": "2000",
            "underlying_step_size": "0.01",
            "min_notional": "0",
        }

        def provider(history):
            return {"signal": "LONG", "atr": 1.0} if len(history) == 3 else {"signal": "WAIT"}

        result = self.engine.run(
            frame, provider, "XAU/USD", "1m",
            warmup=3, test_window=5, trading_rules=rules,
            cost_model={"fee_rate": 0.001, "slippage_bps": 2.0, "source": "TEST_EXPLICIT"},
        )
        size = result["trades"][0]["position_size"]
        self.assertEqual(size["quantity_unit"], "CONTRACTS")
        self.assertEqual(size["quantity"], 807.0)
        self.assertEqual(size["underlying_quantity"], 8.07)
        self.assertLessEqual(size["estimated_total_stop_risk_usdt"], size["risk_budget"])
        self.assertEqual(size["contract_multiplier"], 0.01)
        self.assertEqual(result["exit_model"], "THREE_LOT_VALID_PARTIALS_STOP_OR_TP3")

    def test_perpetual_exchange_minimum_rejects_unfillable_paper_position(self):
        frame = candles([(100,101,99,100),(100,101,99,100),(100,101,99,100),(100,101.2,99.5,101),(101,102.2,100.5,102),(102,103.2,101.5,103)])
        rules = {"market":"BTC/USD","symbol":"BTC-SWAP-USDT","instrument_type":"USDT_PERPETUAL",
            "quantity_unit":"CONTRACTS","lot_size_unit":"BASE_ASSET","contract_multiplier":"0.001",
            "min_trade_precision":"0.1","min_qty":"20","max_qty":"100","underlying_step_size":"0.1","min_notional":"0"}
        def provider(history):
            return {"signal":"LONG","atr":1.0} if len(history)==3 else {"signal":"WAIT"}
        result=self.engine.run(frame,provider,"BTC/USD","1m",warmup=3,test_window=3,trading_rules=rules)
        trade=result["trades"][0]
        self.assertEqual(trade["status"],"REJECTED")
        self.assertEqual(trade["reason"],"EXCHANGE_POSITION_SIZE_REJECTED")
        self.assertIsNone(trade["position_size"])
        self.assertEqual(result["summary"]["rejected_entries"],1)

    def test_summary_withholds_net_pnl_when_any_closed_trade_has_no_costs(self):
        summary = self.engine._summarize([
            {"status": "CLOSED", "gross_r": 1.0, "costs": {
                "net_pnl": 5.0, "net_pnl_before_funding": 5.0,
                "funding_included": False,
            }},
            {"status": "CLOSED", "gross_r": -1.0, "costs": None},
        ])
        self.assertEqual(summary["cost_coverage_trades"], 1)
        self.assertEqual(summary["cost_missing_trades"], 1)
        self.assertEqual(summary["net_pnl_status"], "INCOMPLETE_COST_COVERAGE")
        self.assertIsNone(summary["net_pnl"])
        self.assertIsNone(summary["net_pnl_before_funding"])

    def test_summary_withholds_perpetual_net_pnl_without_funding(self):
        summary = self.engine._summarize([
            {"status": "CLOSED", "gross_r": 1.0, "costs": {
                "net_pnl": None, "net_pnl_before_funding": 4.0,
                "funding_included": False,
            }},
        ])
        self.assertEqual(summary["net_pnl_status"], "FUNDING_NOT_INCLUDED")
        self.assertIsNone(summary["net_pnl"])
        self.assertEqual(summary["net_pnl_before_funding"], 4.0)

    def test_summary_labels_fully_funded_perpetual_results_separately(self):
        summary = self.engine._summarize([
            {"status": "CLOSED", "gross_r": 1.0, "costs": {
                "net_pnl": 4.0, "net_pnl_before_funding": 5.0,
                "funding_included": True,
            }},
        ])
        self.assertEqual(
            summary["net_pnl_status"], "COMPLETE_WITH_HISTORICAL_FUNDING"
        )
        self.assertEqual(summary["net_pnl"], 4.0)
        self.assertEqual(summary["funding_excluded_trades"], 0)

    def test_insufficient_out_of_sample_data_is_rejected(self):
        frame = candles([(100, 101, 99, 100)] * 4)
        with self.assertRaises(ValueError):
            self.engine.run(
                frame, lambda history: {"signal": "WAIT"},
                "BTC/USD", "1m", warmup=3, test_window=2,
            )

    def test_partial_final_test_window_is_reported_explicitly(self):
        frame = candles([(100, 101, 99, 100)] * 7)
        result = self.engine.run(
            frame, lambda history: {"signal": "WAIT"},
            "BTC/USD", "1m", warmup=3, test_window=5,
        )
        self.assertEqual(result["test_window_candles"], 5)
        self.assertEqual(result["actual_test_candles"], 4)
        self.assertFalse(result["test_window_complete"])
        self.assertEqual(result["test_window_status"], "PARTIAL")
        self.assertEqual(result["test_window_coverage_percent"], 80.0)
        self.assertEqual(result["partial_test_fold_count"], 1)
        self.assertEqual(result["folds"][0]["test_candles"], 4)
        self.assertFalse(result["folds"][0]["test_window_complete"])

    def test_overlapping_test_folds_are_rejected(self):
        frame = candles([(100, 101, 99, 100)] * 10)
        with self.assertRaises(ValueError):
            self.engine.run(
                frame, lambda history: {"signal": "WAIT"},
                "BTC/USD", "1m", warmup=3,
                test_window=4, step=3,
            )

    def test_invalid_ohlc_is_rejected(self):
        frame = candles([(100, 99, 98, 100)] * 5)
        with self.assertRaises(ValueError):
            self.engine.run(
                frame, lambda history: {"signal": "WAIT"},
                "BTC/USD", "1m", warmup=3, test_window=2,
            )


    def test_execution_class_summary_never_creates_spot_or_synthetic_buckets(self):
        trades = [
            {"status":"CLOSED","gross_r":1.0,"execution_class":"PERPETUAL_PAPER"},
            {"status":"CLOSED","gross_r":-1.0,"execution_class":"SPOT_EXECUTABLE"},
            {"status":"CLOSED","gross_r":0.5,"execution_class":"SYNTHETIC_RESEARCH"},
        ]
        summary=self.engine._summarize_by_execution_class(trades)
        self.assertEqual(set(summary),{"PERPETUAL_PAPER","UNCLASSIFIED"})
        self.assertNotIn("SPOT_EXECUTABLE",summary)
        self.assertNotIn("SYNTHETIC_RESEARCH",summary)



    def test_summary_by_regime_keeps_regimes_separate(self):
        trades = [
            {"status": "CLOSED", "gross_r": 1.0, "signal_context": {"market_regime": "TREND"}},
            {"status": "CLOSED", "gross_r": -1.0, "signal_context": {"market_regime": "RANGE"}},
            {"status": "CLOSED", "gross_r": 0.5, "signal_context": {"market_regime": "TREND"}},
        ]
        result = self.engine._summarize_by_regime(trades)
        self.assertEqual(result["TREND"]["closed_trades"], 2)
        self.assertEqual(result["RANGE"]["closed_trades"], 1)
        self.assertAlmostEqual(result["TREND"]["expectancy_gross_r"], 0.75)
        self.assertEqual(result["RANGE"]["expectancy_gross_r"], -1.0)

    def test_fold_stability_reports_consistency_and_separates_funded_net(self):
        folds = [
            {"trades": {"closed_trades": 2, "expectancy_gross_r": 1.0,
                        "net_pnl_status": "COMPLETE_WITH_HISTORICAL_FUNDING", "net_pnl": 8.0}},
            {"trades": {"closed_trades": 1, "expectancy_gross_r": -0.5,
                        "net_pnl_status": "FUNDING_NOT_INCLUDED", "net_pnl": None}},
            {"trades": {"closed_trades": 3, "expectancy_gross_r": 0.5,
                        "net_pnl_status": "COMPLETE_WITH_HISTORICAL_FUNDING", "net_pnl": 2.0}},
        ]
        result = self.engine._summarize_fold_stability(folds)
        self.assertEqual(result["measured_folds"], 3)
        self.assertEqual(result["positive_expectancy_folds"], 2)
        self.assertEqual(result["positive_expectancy_fold_rate_percent"], 66.67)
        self.assertEqual(result["median_expectancy_gross_r"], 0.5)
        self.assertEqual(result["funding_complete_net_folds"], 2)
        self.assertEqual(result["median_net_pnl"], 5.0)

    def test_fold_stability_withholds_empty_fold_sample(self):
        result = self.engine._summarize_fold_stability([{"trades": {"closed_trades": 0}}])
        self.assertEqual(result["status"], "NO_MEASURED_FOLDS")
        self.assertIsNone(result["median_expectancy_gross_r"])


    def test_exit_orderbook_observations_are_captured_per_partial_leg(self):
        from unittest.mock import patch

        trade = {
            "status": "CLOSED",
            "reason": "STOP_LOSS",
            "direction": "LONG",
            "highest_target_hit": 1,
            "take_profits": [101.0, 102.0, 103.0],
            "target_hit_candle_times": [1_700_000_000_000, None, None],
            "exit_candle_time": 1_700_000_300_000,
            "exit_price": 99.0,
            "position_size": {
                "underlying_quantity": 0.1,
                "quantity_unit": "CONTRACTS",
                "instrument_type": "USDT_PERPETUAL",
                "symbol": "BTC-SWAP-USDT",
                "contract_multiplier": 0.01,
                "contract_quantity_step": 1.0,
                "underlying_step_size": 0.01,
                "min_underlying_quantity": 0.01,
                "quantity": 10.0,
            },
        }
        rules = {"instrument_type": "USDT_PERPETUAL", "contract_multiplier": 0.01}
        cost_model = {"fee_rate": 0.0008, "source": "TEST_EXPLICIT_RATE"}

        def fake_snapshot(root, market, decision_time_ms, max_age_seconds):
            close_ms = decision_time_ms - int(max_age_seconds * 1000)
            return {
                "status": "OK",
                "data_source": "TOOBIT_PERPETUAL",
                "instrument_type": "USDT_PERPETUAL",
                "contract_symbol": "BTC-SWAP-USDT",
                "best_bid": 100.0,
                "best_ask": 100.2,
                "book_mid_price": 100.1,
                "book_time": close_ms + 60_000,
                "book_source": "TEST_ARCHIVE",
                "book_age_seconds": 60.0,
            }

        with patch("walk_forward_backtest.load_orderbook_snapshot", side_effect=fake_snapshot) as loader:
            result = self.engine._capture_exit_execution_observations(
                trade, "/tmp/archive", "BTC/USD", "5m", rules, cost_model, 1.0
            )

        self.assertEqual(len(result), 2)
        self.assertEqual([item["level"] for item in result], ["TP1", "STOP_LOSS"])
        self.assertTrue(all(item["status"] == "QUOTE_OBSERVED" for item in result))
        # Current Toobit lot metadata splits 10 contracts into 3/3/4;
        # after TP1 the stop observation represents the remaining 7 contracts.
        self.assertAlmostEqual(result[0]["quantity_underlying"], 0.03)
        self.assertAlmostEqual(result[1]["quantity_underlying"], 0.07)
        self.assertTrue(all(
            item["observation_type"] == "POST_CANDLE_TOP_OF_BOOK_OBSERVATION_NOT_EXECUTION"
            for item in result
        ))
        self.assertEqual(loader.call_count, 2)

    def test_exit_orderbook_observation_fails_closed_for_unsupported_timeframe(self):
        trade = {
            "status": "CLOSED", "reason": "TP3", "highest_target_hit": 3,
            "take_profits": [101.0, 102.0, 103.0],
            "target_hit_candle_times": [1, 2, 3],
            "position_size": {
                "quantity": 300.0, "quantity_unit": "CONTRACTS",
                "underlying_quantity": 0.3, "contract_multiplier": 0.001,
                "contract_quantity_step": 0.1, "underlying_step_size": 0.0001,
                "min_underlying_quantity": 0.0001,
            },
        }
        result = self.engine._capture_exit_execution_observations(
            trade, "/tmp/archive", "BTC/USD", "1m",
            {"instrument_type": "USDT_PERPETUAL", "contract_multiplier": 0.001},
            None, 1.0,
        )
        self.assertEqual(len(result), 3)
        self.assertTrue(all(item["status"] == "UNAVAILABLE" for item in result))
        self.assertTrue(all(
            item["reason"] == "UNSUPPORTED_TIMEFRAME_FOR_EXIT_QUOTE"
            for item in result
        ))


    def test_quote_crossing_scenario_requires_complete_quotes_and_fee_provenance(self):
        trade = {
            "status": "CLOSED",
            "reason": "TP3",
            "highest_target_hit": 3,
            "position_size": {
                "quantity": 300.0, "quantity_unit": "CONTRACTS",
                "underlying_quantity": 0.3, "contract_multiplier": 0.001,
                "contract_quantity_step": 0.1, "underlying_step_size": 0.0001,
                "min_underlying_quantity": 0.0001,
            },
            "costs": {"gross_pnl": 30.0},
            "entry_execution_observation": {
                "entry_quote_status": "OK",
                "observation_type": "ENTRY_TOP_OF_BOOK_OBSERVATION_NOT_EXECUTION",
                "entry_quote_adverse_cost_usdt": 1.0,
                "entry_fee_status": "ESTIMATED_FROM_EXPLICIT_RATE",
                "entry_fee_rate": 0.0008,
                "entry_fee_estimate_usdt": 0.01,
            },
            "exit_execution_observations": [
                {
                    "level": f"TP{i}",
                    "status": "QUOTE_OBSERVED",
                    "observation_type": "POST_CANDLE_TOP_OF_BOOK_OBSERVATION_NOT_EXECUTION",
                    "adverse_vs_theoretical_exit_usdt_estimate": 0.5,
                    "quantity_underlying": 0.1,
                    "fee_status": "ESTIMATED_FROM_SNAPSHOTTED_RATE",
                    "fee_rate": 0.0008,
                    "fee_estimate_usdt": 0.02,
                }
                for i in range(1, 4)
            ],
        }
        result = self.engine._quote_crossing_cost_scenario(
            trade, {"fee_rate": 0.0008}
        )
        self.assertEqual(
            result["status"], "COMPLETE_QUOTE_CROSSING_ESTIMATE_BEFORE_FUNDING"
        )
        self.assertEqual(result["gross_pnl_theoretical_usdt"], 30.0)
        self.assertEqual(result["total_quote_adverse_cost_usdt"], 2.5)
        self.assertEqual(result["fees_estimate_usdt"], 0.07)
        self.assertEqual(result["pnl_before_funding_usdt"], 27.43)
        self.assertIsNone(result["net_pnl_usdt"])
        self.assertEqual(result["funding_status"], "NOT_INCLUDED")
        self.assertTrue(result["diagnostic_only"])

        legacy_trade = dict(trade)
        legacy_trade["position_size"] = {"underlying_quantity": 0.3}
        legacy_result = self.engine._quote_crossing_cost_scenario(
            legacy_trade, {"fee_rate": 0.0008}
        )
        self.assertEqual(
            legacy_result["status"], "MISSING_CURRENT_EXIT_LOT_METADATA"
        )
        self.assertIsNone(legacy_result["pnl_before_funding_usdt"])

    def test_quote_crossing_scenario_withholds_pnl_when_exit_quote_is_missing(self):
        trade = {
            "status": "CLOSED", "reason": "TP3", "highest_target_hit": 3,
            "position_size": {
                "quantity": 300.0, "quantity_unit": "CONTRACTS",
                "underlying_quantity": 0.3, "contract_multiplier": 0.001,
                "contract_quantity_step": 0.1, "underlying_step_size": 0.0001,
                "min_underlying_quantity": 0.0001,
            },
            "costs": {"gross_pnl": 30.0},
            "entry_execution_observation": {
                "entry_quote_status": "OK",
                "observation_type": "ENTRY_TOP_OF_BOOK_OBSERVATION_NOT_EXECUTION",
                "entry_quote_adverse_cost_usdt": 1.0,
            },
            "exit_execution_observations": [],
        }
        result = self.engine._quote_crossing_cost_scenario(trade, None)
        self.assertEqual(result["status"], "INCOMPLETE_EXIT_QUOTE_COVERAGE")
        self.assertIsNone(result["pnl_before_funding_usdt"])
        self.assertIsNone(result["net_pnl_usdt"])

    def test_quote_crossing_scenario_never_reports_net_without_funding(self):
        trade = {
            "status": "CLOSED", "reason": "STOP_LOSS", "highest_target_hit": 0,
            "position_size": {
                "quantity": 300.0, "quantity_unit": "CONTRACTS",
                "underlying_quantity": 0.3, "contract_multiplier": 0.001,
                "contract_quantity_step": 0.1, "underlying_step_size": 0.0001,
                "min_underlying_quantity": 0.0001,
            },
            "costs": {"gross_pnl": -15.0},
            "entry_execution_observation": {
                "entry_quote_status": "OK",
                "observation_type": "ENTRY_TOP_OF_BOOK_OBSERVATION_NOT_EXECUTION",
                "entry_quote_adverse_cost_usdt": 0.5,
                "entry_fee_status": "ESTIMATED_FROM_EXPLICIT_RATE",
                "entry_fee_rate": 0.001,
                "entry_fee_estimate_usdt": 0.03,
            },
            "exit_execution_observations": [{
                "level": "STOP_LOSS",
                "status": "QUOTE_OBSERVED",
                "observation_type": "POST_CANDLE_TOP_OF_BOOK_OBSERVATION_NOT_EXECUTION",
                "adverse_vs_theoretical_exit_usdt_estimate": 0.5,
                "quantity_underlying": 0.3,
                "fee_status": "ESTIMATED_FROM_SNAPSHOTTED_RATE",
                "fee_rate": 0.001,
                "fee_estimate_usdt": 0.03,
            }],
        }
        result = self.engine._quote_crossing_cost_scenario(
            trade, {"fee_rate": 0.001}
        )
        self.assertEqual(
            result["status"], "COMPLETE_QUOTE_CROSSING_ESTIMATE_BEFORE_FUNDING"
        )
        self.assertEqual(result["pnl_before_funding_usdt"], -16.06)
        self.assertIsNone(result["net_pnl_usdt"])

    def test_quote_crossing_scenario_validates_each_lot_sized_exit_leg(self):
        trade = {
            "status": "CLOSED", "reason": "TP3", "highest_target_hit": 3,
            "position_size": {
                "quantity": 300.0, "quantity_unit": "CONTRACTS",
                "underlying_quantity": 0.3, "contract_multiplier": 0.001,
                "contract_quantity_step": 0.1, "underlying_step_size": 0.0001,
                "min_underlying_quantity": 0.0001,
            },
            "costs": {"gross_pnl": 30.0},
            "entry_execution_observation": {
                "entry_quote_status": "OK",
                "observation_type": "ENTRY_TOP_OF_BOOK_OBSERVATION_NOT_EXECUTION",
                "entry_quote_adverse_cost_usdt": 1.0,
                "entry_fee_status": "ESTIMATED_FROM_EXPLICIT_RATE",
                "entry_fee_rate": 0.0008,
                "entry_fee_estimate_usdt": 0.01,
            },
            "exit_execution_observations": [
                {
                    "level": f"TP{i}", "status": "QUOTE_OBSERVED",
                    "observation_type": "POST_CANDLE_TOP_OF_BOOK_OBSERVATION_NOT_EXECUTION",
                    "adverse_vs_theoretical_exit_usdt_estimate": 0.5,
                    "quantity_underlying": quantity,
                    "fee_status": "ESTIMATED_FROM_SNAPSHOTTED_RATE",
                    "fee_rate": 0.0008, "fee_estimate_usdt": 0.02,
                }
                for i, quantity in enumerate((0.2, 0.05, 0.05), 1)
            ],
        }
        result = self.engine._quote_crossing_cost_scenario(
            trade, {"fee_rate": 0.0008}
        )
        self.assertEqual(
            result["status"], "EXIT_QUANTITY_DOES_NOT_MATCH_LOT_VALID_LEGS"
        )
        self.assertIsNone(result["pnl_before_funding_usdt"])

    def test_quote_crossing_summary_requires_complete_coverage_for_every_closed_trade(self):
        complete = {
            "status": "CLOSED", "gross_r": 1.0,
            "quote_crossing_cost_scenario": {
                "status": "COMPLETE_QUOTE_CROSSING_ESTIMATE_BEFORE_FUNDING",
                "pnl_before_funding_usdt": 12.5,
                "net_pnl_usdt": None,
            },
        }
        incomplete = {
            "status": "CLOSED", "gross_r": -1.0,
            "quote_crossing_cost_scenario": {
                "status": "INCOMPLETE_EXIT_QUOTE_COVERAGE",
                "pnl_before_funding_usdt": None,
                "net_pnl_usdt": None,
            },
        }
        result = self.engine._summarize([complete, incomplete])
        # A partial quote sample must never be presented as an aggregate PnL.
        self.assertEqual(result["quote_crossing_scenario_status"], "INCOMPLETE_COVERAGE")
        self.assertEqual(result["quote_crossing_scenario_trades"], 1)
        self.assertEqual(result["quote_crossing_scenario_missing_trades"], 1)
        self.assertIsNone(result["quote_crossing_pnl_before_funding_usdt"])
        self.assertIsNone(result["quote_crossing_net_pnl_usdt"])

if __name__ == "__main__":
    unittest.main()
