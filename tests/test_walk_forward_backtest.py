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
        self.assertIsInstance(trade["exit_candle_time"], int)
        self.assertEqual(len(trade["target_hit_candle_times"]), 3)
        self.assertTrue(all(
            isinstance(value, int) for value in trade["target_hit_candle_times"]
        ))
        self.assertAlmostEqual(trade["gross_r"], 2.0)
        self.assertEqual(result["summary"]["closed_trades"], 1)
        self.assertEqual(
            result["summary_by_strategy"]["TREND_FOLLOWING"]["closed_trades"], 1
        )
        self.assertFalse(result["costs_included"])
        self.assertIn("1M_MARK_OPEN_PROXY", result["funding_policy"])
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

    def test_explicit_fee_and_slippage_costs_are_applied_for_spot(self):
        costs = self.engine._trade_costs(
            "LONG", 100.0, [105.0, 110.0, 115.0],
            {"underlying_quantity": 3.0},
            {"fee_rate": 0.001, "slippage_bps": 10, "source": "TEST"},
            "SPOT",
        )
        self.assertIsNotNone(costs)
        self.assertEqual(costs["net_pnl_status"], "SPOT_COSTS_APPLIED")
        self.assertIsNotNone(costs["net_pnl"])
        self.assertLess(costs["net_pnl"], costs["gross_pnl"])
        self.assertGreater(costs["fees"], 0)
        self.assertGreater(costs["slippage_cost"], 0)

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
            {"underlying_quantity": 3.0},
            {"fee_rate": 0.001, "slippage_bps": 10, "source": "TEST"},
            "USDT_PERPETUAL",
        )
        self.assertIsNotNone(costs)
        self.assertIsNone(costs["net_pnl"])
        self.assertIsNotNone(costs["net_pnl_before_funding"])
        self.assertFalse(costs["funding_included"])
        self.assertEqual(costs["net_pnl_status"], "FUNDING_NOT_INCLUDED")

    def test_exchange_rules_attach_realistic_position_size(self):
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
            "market": "BTC/USD",
            "symbol": "BTCUSDT",
            "instrument_type": "SPOT",
            "quantity_unit": "BASE_ASSET",
            "contract_multiplier": "1",
            "min_qty": "0.1",
            "max_qty": "100",
            "underlying_step_size": "0.1",
            "min_notional": "1",
            "min_trade_amount": "0",
            "max_trade_amount": "0",
        }

        def provider(history):
            return {"signal": "LONG", "atr": 1.0} if len(history) == 3 else {"signal": "WAIT"}

        result = self.engine.run(
            frame, provider, "BTC/USD", "1m",
            warmup=3, test_window=5, trading_rules=rules,
        )
        trade = result["trades"][0]
        self.assertEqual(trade["status"], "CLOSED")
        self.assertEqual(trade["position_size"]["quantity"], 10.0)
        self.assertEqual(trade["position_size"]["underlying_quantity"], 10.0)
        self.assertEqual(trade["position_size"]["sizing_mode"], "PAPER_ONLY_EXCHANGE_RULES")
        self.assertEqual(result["position_sizing"], "TOOBIT_CURRENT_EXCHANGE_RULES")

    def test_spot_short_is_evaluated_as_synthetic_paper_only(self):
        frame = candles([
            (100, 100.5, 99.5, 100),
            (100, 100.5, 98.8, 99),
            (99, 99.5, 97.8, 98),
            (98, 98.5, 96.8, 97),
            (97, 97.5, 96.5, 97),
        ])
        result = self.engine._simulate_trade(
            frame, 0, "SHORT", 1.0, 1000.0, 1.0, None,
            trading_rules={"instrument_type": "SPOT", "symbol": "BTCUSDT"},
            cost_model={"fee_rate": 0.001, "slippage_bps": 2.0},
        )
        self.assertEqual(result["status"], "CLOSED")
        self.assertEqual(result["reason"], "TP3")
        self.assertEqual(result["position_size"]["instrument_type"], "PAPER_SYNTHETIC_SHORT")
        self.assertEqual(result["position_size"]["sizing_mode"], "PAPER_ONLY_SYNTHETIC_SHORT")
        self.assertIsNone(result["costs"]["net_pnl"])
        self.assertEqual(
            result["costs"]["net_pnl_status"],
            "SYNTHETIC_SHORT_BORROW_COST_EXCLUDED",
        )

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
        )
        size = result["trades"][0]["position_size"]
        self.assertEqual(size["quantity_unit"], "CONTRACTS")
        self.assertEqual(size["quantity"], 1000.0)
        self.assertEqual(size["underlying_quantity"], 10.0)
        self.assertEqual(size["contract_multiplier"], 0.01)

    def test_exchange_minimum_rejects_unfillable_paper_position(self):
        frame = candles([
            (100, 101, 99, 100),
            (100, 101, 99, 100),
            (100, 101, 99, 100),
            (100, 101.2, 99.5, 101),
            (101, 102.2, 100.5, 102),
            (102, 103.2, 101.5, 103),
        ])
        rules = {
            "market": "BTC/USD",
            "symbol": "BTCUSDT",
            "instrument_type": "SPOT",
            "quantity_unit": "BASE_ASSET",
            "contract_multiplier": "1",
            "min_qty": "20",
            "max_qty": "100",
            "underlying_step_size": "0.1",
            "min_notional": "1",
            "min_trade_amount": "0",
            "max_trade_amount": "0",
        }

        def provider(history):
            return {"signal": "LONG", "atr": 1.0} if len(history) == 3 else {"signal": "WAIT"}

        result = self.engine.run(
            frame, provider, "BTC/USD", "1m",
            warmup=3, test_window=3, trading_rules=rules,
        )
        trade = result["trades"][0]
        self.assertEqual(trade["status"], "REJECTED")
        self.assertEqual(trade["reason"], "EXCHANGE_POSITION_SIZE_REJECTED")
        self.assertIsNone(trade["position_size"])
        self.assertEqual(result["summary"]["rejected_entries"], 1)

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


    def test_execution_class_summary_separates_spot_from_synthetic_and_perpetual(self):
        trades = [
            {
                "status": "CLOSED", "gross_r": 1.0,
                "execution_class": "SPOT_EXECUTABLE",
                "costs": {
                    "net_pnl": 4.0, "net_pnl_before_funding": 4.0,
                    "funding_included": False,
                    "net_pnl_status": "SPOT_COSTS_APPLIED",
                },
            },
            {
                "status": "CLOSED", "gross_r": -1.0,
                "execution_class": "SYNTHETIC_RESEARCH",
                "costs": {
                    "net_pnl": None, "net_pnl_before_funding": -5.0,
                    "funding_included": False,
                    "net_pnl_status": "SYNTHETIC_SHORT_BORROW_COST_EXCLUDED",
                },
            },
            {
                "status": "CLOSED", "gross_r": 0.5,
                "execution_class": "PERPETUAL_PAPER",
                "costs": {
                    "net_pnl": None, "net_pnl_before_funding": 2.0,
                    "funding_included": False,
                    "net_pnl_status": "FUNDING_NOT_INCLUDED",
                },
            },
        ]

        summary = self.engine._summarize_by_execution_class(trades)

        self.assertEqual(set(summary), {
            "SPOT_EXECUTABLE", "SYNTHETIC_RESEARCH", "PERPETUAL_PAPER"
        })
        self.assertEqual(summary["SPOT_EXECUTABLE"]["net_pnl"], 4.0)
        self.assertEqual(
            summary["SYNTHETIC_RESEARCH"]["net_pnl_status"],
            "SYNTHETIC_SHORT_BORROW_COST_EXCLUDED",
        )
        self.assertIsNone(summary["SYNTHETIC_RESEARCH"]["net_pnl"])
        self.assertEqual(
            summary["PERPETUAL_PAPER"]["net_pnl_status"],
            "FUNDING_NOT_INCLUDED",
        )
        self.assertIsNone(summary["PERPETUAL_PAPER"]["net_pnl"])


if __name__ == "__main__":
    unittest.main()
