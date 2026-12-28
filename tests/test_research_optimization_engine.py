import unittest
from research_optimization_engine import (
    classify_market_regime, compare_strategies, evaluate_opportunity_outcomes,
    execution_diagnostics, promotion_gate,
)


def candle(t, o, h, low, c):
    return {"time": t, "open": o, "high": h, "low": low, "close": c, "volume": 1}


class ResearchOptimizationEngineTests(unittest.TestCase):
    def test_outcome_uses_only_post_signal_candles_for_long_and_short(self):
        rows = [candle(1000, 100, 101, 99, 100),
                candle(2000, 100, 104, 98, 102),
                candle(3000, 102, 103, 99, 101)]
        items = [
            {"market": "BTC/USD", "timeframe": "1h", "signal_candle_time": 1000,
             "direction": "LONG", "reference_price": 100, "risk_distance": 2, "status": "REJECTED"},
            {"market": "BTC/USD", "timeframe": "1h", "signal_candle_time": 1000,
             "direction": "SHORT", "reference_price": 100, "risk_distance": 2, "status": "ACCEPTED"},
        ]
        result = evaluate_opportunity_outcomes(items, {("BTC/USD", "1h"): rows}, (1,))
        self.assertEqual(result[0]["mfe_r"], 2.0)
        self.assertEqual(result[0]["mae_r"], 1.0)
        self.assertEqual(result[1]["mfe_r"], 1.0)
        self.assertEqual(result[1]["mae_r"], 2.0)

    def test_rejects_non_contiguous_post_signal_archive(self):
        rows = [candle(2000, 100, 101, 99, 100), candle(3000, 100, 101, 99, 100)]
        opportunity = {
            "market": "BTC/USD", "timeframe": "1h", "direction": "LONG",
            "signal_candle_time": 1000, "expected_first_candle_time": 1500,
            "reference_price": 100, "risk_distance": 1,
        }
        result = evaluate_opportunity_outcomes(
            [opportunity], {("BTC/USD", "1h"): rows}, (1,)
        )
        self.assertEqual(result[0]["evaluation_status"], "NOT_EVALUABLE")
        self.assertEqual(result[0]["reason"], "POST_SIGNAL_ARCHIVE_COVERAGE_GAP")

    def test_missing_archived_signal_candle_is_not_evaluated(self):
        result = evaluate_opportunity_outcomes(
            [{"market": "BTC/USD", "timeframe": "1h", "direction": "LONG",
              "signal_candle_time": 1000, "reference_price": 100,
              "risk_distance": 2, "signal_candle_available": False}],
            {("BTC/USD", "1h"): [candle(2000, 100, 101, 99, 100)]}, (1,))
        self.assertEqual(result[0]["evaluation_status"], "NOT_EVALUABLE")
        self.assertEqual(result[0]["reason"], "POST_SIGNAL_ARCHIVE_COVERAGE_GAP")

    def test_missing_risk_is_not_evaluated(self):
        result = evaluate_opportunity_outcomes(
            [{"market": "BTC/USD", "timeframe": "1h", "direction": "LONG",
              "signal_candle_time": 1, "reference_price": 100}], {}, (1,))
        self.assertEqual(result[0]["evaluation_status"], "NOT_EVALUABLE")

    def test_regime_classifier_requires_sufficient_data_and_finds_trend(self):
        self.assertFalse(classify_market_regime(
            [candle(i, 100, 101, 99, 100) for i in range(10)], 20)["valid"])
        trend = [candle(i, 100+i, 101+i, 99+i, 100+i) for i in range(30)]
        self.assertEqual(classify_market_regime(trend, 20)["regime"], "TRENDING")

    def test_execution_diagnostics_withholds_net_claim_without_costs(self):
        result = execution_diagnostics([
            {"expected_entry": 100, "actual_entry": 100.1, "fees": None,
             "slippage_cost": 0.2, "net_r": None}])
        self.assertAlmostEqual(result["mean_entry_slippage_bps"], 10.0)
        self.assertFalse(result["net_performance_eligible"])

    def test_strategy_comparison_reports_gross_but_withholds_incomplete_net(self):
        result = compare_strategies([
            {"status": "CLOSED", "market": "BTC/USD", "timeframe": "1h",
             "strategy": "BREAKOUT", "regime": "TRENDING", "gross_r": 1.0, "net_r": 0.7},
            {"status": "CLOSED", "market": "BTC/USD", "timeframe": "1h",
             "strategy": "BREAKOUT", "regime": "TRENDING", "gross_r": -0.5, "net_r": None},
            {"status": "CLOSED", "market": "XAU/USD", "timeframe": "4h",
             "strategy": "BREAKOUT", "regime": "TRENDING", "gross_r": 0.4, "net_r": None},
        ], minimum_sample=2)
        btc = next(group for group in result["groups"] if group["market"] == "BTC/USD")
        xau = next(group for group in result["groups"] if group["market"] == "XAU/USD")
        self.assertEqual(btc["evidence_status"], "INCOMPLETE_NET_COST_DATA")
        self.assertEqual(btc["gross_r_samples"], 2)
        self.assertAlmostEqual(btc["expectancy_gross_r"], 0.25)
        self.assertIsNone(btc["expectancy_net_r"])
        self.assertEqual(xau["timeframe"], "4h")
        self.assertEqual(len(result["groups"]), 2)

    def test_strategy_comparison_flags_small_samples(self):
        result = compare_strategies([
            {"status": "CLOSED", "strategy": "BREAKOUT", "regime": "TRENDING", "net_r": 1.0},
            {"status": "CLOSED", "strategy": "BREAKOUT", "regime": "TRENDING", "net_r": None},
        ], minimum_sample=30)
        self.assertEqual(result["groups"][0]["evidence_status"], "SAMPLE_TOO_SMALL")
        self.assertIsNone(result["groups"][0]["expectancy_net_r"])

    def test_promotion_gate_requires_oos_evidence_and_never_auto_promotes(self):
        result = promotion_gate([
            {"closed_trades": 40, "net_r": 2.0, "costs_complete": True},
            {"closed_trades": 40, "net_r": 1.0, "costs_complete": True},
            {"closed_trades": 40, "net_r": -0.2, "costs_complete": True},
        ])
        self.assertTrue(result["eligible_for_human_review"])
        self.assertFalse(result["automatic_promotion"])
        self.assertFalse(result["production_policy_changed"])
        blocked = promotion_gate([
            {"closed_trades": 100, "net_r": 2.0, "costs_complete": False}])
        self.assertFalse(blocked["eligible_for_human_review"])



    def test_paper_trade_path_marks_same_candle_stop_target_ambiguous(self):
        from research_optimization_engine import evaluate_paper_trade_paths
        signal = 1_000_000_000_000
        exit_time = signal + 3_600_000
        trade = {
            "id": 7, "status": "REVIEW_REQUIRED", "evaluation_status": "AMBIGUOUS_SAME_CANDLE",
            "market": "BTC/USD", "timeframe": "1h", "direction": "LONG",
            "signal_candle_time": signal, "last_evaluated_candle_time": exit_time,
            "entry": 100, "stop_loss": 98, "take_profits": [102, 104, 106],
            "highest_target_hit": 0,
            "exit_price": 98,
            "market_context": {
                "data_source": "TOOBIT_PERPETUAL",
                "contract_symbol": "BTC-SWAP-USDT",
            },
            "position_size": {
                "instrument_type": "PERPETUAL",
                "symbol": "BTC-SWAP-USDT",
                "contract_multiplier": 1,
            },
        }
        rows = [candle(signal, 100, 101, 99, 100),
                candle(exit_time, 100, 103, 97, 101)]
        result = evaluate_paper_trade_paths([trade], {("BTC/USD", "1h"): rows})
        self.assertEqual(result[0]["evaluation_status"], "AMBIGUOUS_SAME_CANDLE")
        self.assertFalse(result[0]["pnl_simulated"])

    def test_paper_trade_path_replays_tp_then_stop_without_claiming_pnl(self):
        from research_optimization_engine import evaluate_paper_trade_paths
        signal = 1_000_000_000_000
        first = signal + 3_600_000
        second = signal + 7_200_000
        trade = {
            "id": 8, "status": "CLOSED", "evaluation_status": "STOP_LOSS_TOUCHED",
            "market": "BTC/USD", "timeframe": "1h", "direction": "LONG",
            "signal_candle_time": signal, "last_evaluated_candle_time": second,
            "entry": 100, "stop_loss": 98, "take_profits": [102, 104, 106],
            "highest_target_hit": 1,
        }
        rows = [candle(signal, 100, 101, 99, 100),
                candle(first, 100, 103, 99, 102),
                candle(second, 100, 101, 97, 99)]
        result = evaluate_paper_trade_paths([trade], {("BTC/USD", "1h"): rows})
        self.assertEqual(result[0]["evaluation_status"], "STOP_LOSS_AFTER_TARGET")
        self.assertEqual(result[0]["highest_target_hit_replayed"], 1)
        self.assertFalse(result[0]["pnl_simulated"])

    def test_paper_trade_path_requires_exit_candle_boundary_for_closed_trade(self):
        from research_optimization_engine import evaluate_paper_trade_paths
        signal = 1_000_000_000_000
        trade = {
            "status": "CLOSED", "market": "BTC/USD", "timeframe": "1h",
            "direction": "LONG", "signal_candle_time": signal,
            "entry": 100, "stop_loss": 98, "take_profits": [102, 104, 106],
        }
        rows = [candle(signal, 100, 101, 99, 100),
                candle(signal + 3_600_000, 100, 101, 99, 100)]
        result = evaluate_paper_trade_paths([trade], {("BTC/USD", "1h"): rows})
        self.assertEqual(result[0]["evaluation_status"], "NOT_EVALUABLE")
        self.assertEqual(result[0]["reason"], "MISSING_RECORDED_EXIT_CANDLE_BOUNDARY")




    def test_instrument_quarantine_is_not_classified_as_an_exit_path_mismatch(self):
        from research_optimization_engine import evaluate_paper_trade_paths
        signal = 1_000_000_000_000
        cutoff = signal + 3_600_000
        trade = {
            "id": 10, "status": "REVIEW_REQUIRED",
            "evaluation_status": "INSTRUMENT_SOURCE_MISMATCH",
            "market": "BTC/USD", "timeframe": "1h", "direction": "LONG",
            "signal_candle_time": signal,
            "last_evaluated_candle_time": cutoff,
            "entry": 100, "stop_loss": 98,
            "take_profits": [102, 104, 106],
            "highest_target_hit": 0,
        }
        rows = [
            candle(signal, 100, 101, 99, 100),
            candle(cutoff, 100, 101, 99, 100),
        ]
        result = evaluate_paper_trade_paths(
            [trade], {("BTC/USD", "1h"): rows}
        )
        self.assertEqual(
            result[0]["evaluation_status"], "REVIEW_REQUIRED_NOT_EXITED"
        )
        self.assertEqual(
            result[0]["reason"],
            "QUARANTINED_POSITION_HAS_NO_RECORDED_MARKET_EXIT",
        )
        self.assertEqual(result[0]["recorded_evaluation_status"], "INSTRUMENT_SOURCE_MISMATCH")

    def test_paper_trade_path_flags_recorded_stop_not_reproduced_by_archive(self):
        from research_optimization_engine import evaluate_paper_trade_paths
        signal = 1_000_000_000_000
        exit_time = signal + 3_600_000
        trade = {
            "id": 9, "status": "CLOSED", "evaluation_status": "STOP_LOSS_TOUCHED",
            "market": "BTC/USD", "timeframe": "1h", "direction": "LONG",
            "signal_candle_time": signal, "last_evaluated_candle_time": exit_time,
            "entry": 100, "stop_loss": 98, "take_profits": [102, 104, 106],
            "highest_target_hit": 0,
            "exit_price": 98,
            "market_context": {
                "data_source": "TOOBIT_PERPETUAL",
                "contract_symbol": "BTC-SWAP-USDT",
            },
            "position_size": {
                "instrument_type": "PERPETUAL",
                "symbol": "BTC-SWAP-USDT",
                "contract_multiplier": 1,
            },
        }
        rows = [candle(signal, 100, 101, 99, 100),
                candle(exit_time, 100, 101, 99, 100)]
        result = evaluate_paper_trade_paths([trade], {("BTC/USD", "1h"): rows})
        self.assertEqual(result[0]["evaluation_status"], "RECORDED_EXIT_PATH_MISMATCH")
        self.assertEqual(result[0]["recorded_exit_status"], "STOP_LOSS_TOUCHED")
        self.assertEqual(result[0]["replayed_path_status"], "NO_LEVEL_TOUCHED")
        self.assertEqual(
            result[0]["recorded_levels"],
            {"entry": 100.0, "stop_loss": 98.0, "take_profits": [102.0, 104.0, 106.0]},
        )
        self.assertEqual(result[0]["recorded_exit_candle_time"], exit_time)
        self.assertEqual(
            result[0]["recorded_execution"]["exit_price"], 98.0
        )
        self.assertEqual(
            result[0]["instrument_provenance"]["data_source"], "TOOBIT_PERPETUAL"
        )
        self.assertEqual(
            result[0]["instrument_provenance"]["contract_symbol"], "BTC-SWAP-USDT"
        )
        self.assertIsNone(result[0]["final_exit_quote_observation"])

if __name__ == "__main__":
    unittest.main()
