import unittest

from edge_evaluator import evaluate_edge, _confidence_band


def closed_trade(
    signal_id,
    market="BTC/USD",
    timeframe="1h",
    strategy="TREND_FOLLOWING",
    regime="BULLISH",
    confidence=75,
    won=True,
):
    record = {
        "id": signal_id,
        "mode": "PAPER_ONLY",
        "status": "CLOSED",
        "market": market,
        "timeframe": timeframe,
        "strategy": strategy,
        "direction": "LONG",
        "entry": 100.0,
        "stop_loss": 90.0,
        "take_profits": [110.0, 120.0, 130.0],
        "highest_target_hit": 3 if won else 0,
        "result": "WIN" if won else "LOSS",
        "evaluation_status": "TP3_TOUCHED" if won else "STOP_LOSS_TOUCHED",
        "confidence": confidence,
        "created_at": f"2026-12-{(signal_id % 27) + 1:02d}T10:00:00+00:00",
        "closed_at": f"2026-12-{(signal_id % 27) + 1:02d}T11:00:00+00:00",
        "market_context": {"market_trend": regime},
    }
    return record


class EdgeEvaluatorTests(unittest.TestCase):
    def test_splits_per_market_timeframe_strategy_regime_and_confidence(self):
        records = [
            closed_trade(1, market="BTC/USD", timeframe="1h", strategy="TREND_FOLLOWING"),
            closed_trade(2, market="XAU/USD", timeframe="4h", strategy="BREAKOUT", regime="BEARISH", won=False),
            {
                "id": 3, "mode": "PAPER_ONLY", "status": "OPEN",
                "market": "BTC/USD", "timeframe": "1h",
            },
            {
                "id": 4, "mode": "LIVE", "status": "CLOSED",
                "market": "BTC/USD", "timeframe": "1h",
            },
        ]
        report = evaluate_edge(records)
        self.assertEqual(report["paper_records"], 3)
        self.assertEqual(report["closed_signals"], 2)
        self.assertEqual(report["measured_signals"], 2)
        self.assertEqual(report["open_records"], 1)
        self.assertIn("BTC/USD", report["dimensions"]["market"])
        self.assertIn("XAU/USD", report["dimensions"]["market"])
        self.assertIn("1H", report["dimensions"]["timeframe"])
        self.assertIn("BREAKOUT", report["dimensions"]["strategy"])
        self.assertIn("BEARISH", report["dimensions"]["regime"])
        self.assertIn("70_79", report["dimensions"]["confidence_band"])


    def test_splits_long_and_short_performance_independently(self):
        records = [
            closed_trade(1, won=True),
            closed_trade(2, won=True),
            closed_trade(3, won=False),
            closed_trade(4, won=False),
        ]
        records[0]["direction"] = "LONG"
        records[1]["direction"] = "LONG"
        for record in records[2:]:
            record["direction"] = "SHORT"
            record["stop_loss"] = 110.0
            record["take_profits"] = [90.0, 80.0, 70.0]
        report = evaluate_edge(records)
        directions = report["dimensions"]["direction"]
        self.assertEqual(set(directions), {"LONG", "SHORT"})
        self.assertEqual(directions["LONG"]["positive_r"], 2)
        self.assertEqual(directions["SHORT"]["negative_r"], 2)
        self.assertEqual(directions["LONG"]["measured_signals"], 2)
        self.assertEqual(directions["SHORT"]["measured_signals"], 2)


    def test_joint_dimensions_split_market_timeframe_strategy_and_direction(self):
        records = [
            closed_trade(1, market="BTC/USD", timeframe="15m", strategy="TREND_FOLLOWING", won=True),
            closed_trade(2, market="BTC/USD", timeframe="15m", strategy="TREND_FOLLOWING", won=False),
            closed_trade(3, market="XAU/USD", timeframe="1h", strategy="BREAKOUT", won=True),
        ]
        records[1]["direction"] = "SHORT"
        records[1]["stop_loss"] = 110.0
        records[1]["take_profits"] = [90.0, 80.0, 70.0]
        report = evaluate_edge(records)
        cohorts = report["joint_dimensions"]
        self.assertEqual(len(cohorts), 3)
        keys = {
            (row["market"], row["timeframe"], row["strategy"], row["direction"])
            for row in cohorts
        }
        self.assertIn(("BTC/USD", "15M", "TREND_FOLLOWING", "LONG"), keys)
        self.assertIn(("BTC/USD", "15M", "TREND_FOLLOWING", "SHORT"), keys)
        self.assertIn(("XAU/USD", "1H", "BREAKOUT", "LONG"), keys)
        self.assertTrue(all(row["metrics"]["evidence_level"] == "INSUFFICIENT_SAMPLE" for row in cohorts))

    def test_joint_dimensions_keep_unknown_direction_separate(self):
        record = closed_trade(1)
        record["direction"] = "BUY"
        report = evaluate_edge([record])
        row = report["joint_dimensions"][0]
        self.assertEqual(row["direction"], "UNKNOWN")
        # Unknown directions remain visible but are excluded from directional R metrics.
        self.assertEqual(row["metrics"]["closed_signals"], 1)
        self.assertEqual(row["metrics"]["measured_signals"], 0)
        self.assertEqual(row["metrics"]["excluded_signals"], 1)


    def test_unknown_direction_is_not_merged_into_long_or_short(self):
        record = closed_trade(1)
        record["direction"] = "BUY"
        report = evaluate_edge([record])
        self.assertIn("UNKNOWN", report["dimensions"]["direction"])
        self.assertNotIn("BUY", report["dimensions"]["direction"])

    def test_small_samples_are_never_labelled_actionable(self):
        report = evaluate_edge([closed_trade(1)])
        self.assertEqual(report["evidence_level"], "INSUFFICIENT_SAMPLE")
        self.assertEqual(
            report["dimensions"]["market"]["BTC/USD"]["evidence_level"],
            "INSUFFICIENT_SAMPLE",
        )
        self.assertIsNotNone(report["sample_warning"])

    def test_thirty_measured_trades_reach_actionable_sample(self):
        report = evaluate_edge([closed_trade(i) for i in range(1, 31)])
        self.assertEqual(report["measured_signals"], 30)
        self.assertEqual(report["evidence_level"], "ACTIONABLE_SAMPLE")

    def test_unmeasurable_closed_records_are_counted_as_excluded(self):
        invalid = closed_trade(1)
        invalid["take_profits"] = [101.0]
        report = evaluate_edge([invalid])
        self.assertEqual(report["closed_signals"], 1)
        self.assertEqual(report["measured_signals"], 0)
        self.assertEqual(report["excluded_signals"], 1)


    def test_cost_coverage_explains_missing_net_inputs(self):
        complete = closed_trade(1)
        complete["position_size"] = {
            "quantity": 3000.0,
            "quantity_unit": "CONTRACTS",
            "underlying_quantity": 3.0,
            "contract_multiplier": 0.001,
            "symbol": "BTC-SWAP-USDT",
            "estimated_stop_loss": 15.0,
            "instrument_type": "USDT_PERPETUAL",
        }
        complete["funding_included"] = True
        complete["funding_pnl"] = 0.0
        complete["cost_model"] = {
            "fee_rate": 0.001,
            "slippage_bps": 10,
            "source": "TEST_EXPLICIT_CONFIG",
        }

        missing_both = closed_trade(2)
        missing_size = closed_trade(3)
        missing_size["cost_model"] = {
            "fee_rate": 0.001,
            "slippage_bps": 10,
            "source": "TEST_EXPLICIT_CONFIG",
        }

        report = evaluate_edge([complete, missing_both, missing_size])
        coverage = report["cost_coverage"]
        self.assertEqual(coverage["measured_closed_signals"], 3)
        self.assertEqual(coverage["complete_net_cost_signals"], 1)
        self.assertEqual(coverage["missing_cost_model"], 1)
        self.assertEqual(coverage["missing_position_size"], 2)
        self.assertEqual(coverage["invalid_cost_or_quantity_inputs"], 0)
        self.assertAlmostEqual(coverage["coverage_percent"], 33.33)

    def test_cost_coverage_excludes_unmeasurable_and_live_records(self):
        invalid = closed_trade(1)
        invalid["take_profits"] = [101.0]
        live = closed_trade(2)
        live["mode"] = "LIVE"

        report = evaluate_edge([invalid, live])
        self.assertEqual(report["cost_coverage"]["measured_closed_signals"], 0)
        self.assertIsNone(report["cost_coverage"]["coverage_percent"])

    def test_exit_quote_coverage_is_diagnostic_not_realized_cost(self):
        measured = closed_trade(1)
        measured["final_exit_quote_observation"] = {
            "status": "QUOTE_OBSERVED",
            "quote_delay_after_candle_close_seconds": 2.0,
            "spread_bps": 1.5,
            "fee_estimate_usdt": 0.12,
            "observation_type": "POST_CANDLE_TOP_OF_BOOK_OBSERVATION_NOT_EXECUTION",
        }
        unavailable = closed_trade(2, won=False)
        unavailable["final_exit_quote_observation"] = {
            "status": "STALE_OR_FUTURE_BOOK",
            "quote_delay_after_candle_close_seconds": None,
        }
        without_observation = closed_trade(3)
        report = evaluate_edge([measured, unavailable, without_observation])
        coverage = report["exit_quote_coverage"]
        self.assertEqual(coverage["closed_paper_signals"], 3)
        self.assertEqual(coverage["signals_with_final_exit_quote_observation"], 2)
        self.assertEqual(coverage["final_quote_available_signals"], 1)
        self.assertAlmostEqual(coverage["coverage_percent"], 33.33)
        self.assertEqual(coverage["status_counts"]["QUOTE_OBSERVED"], 1)
        self.assertEqual(coverage["status_counts"]["STALE_OR_FUTURE_BOOK"], 1)
        self.assertAlmostEqual(coverage["sum_of_configured_exit_fee_estimates_usdt"], 0.12)
        self.assertIn("not executed fills", coverage["interpretation"])
        self.assertIsNone(report.get("total_net_pnl"))

    def test_invalid_input_is_rejected(self):
        with self.assertRaises(ValueError):
            evaluate_edge({"not": "a list"})
        with self.assertRaises(ValueError):
            evaluate_edge([closed_trade(1), None])

    def test_confidence_band_boundaries(self):
        self.assertEqual(_confidence_band({"confidence": 60}), "60_69")
        self.assertEqual(_confidence_band({"confidence": 70}), "70_79")
        self.assertEqual(_confidence_band({"confidence": 90}), "90_100")
        self.assertEqual(_confidence_band({"confidence": 101}), "UNKNOWN")
        self.assertEqual(_confidence_band({"confidence": True}), "UNKNOWN")


    def test_exit_quote_coverage_aggregates_all_partial_exit_legs(self):
        trade = closed_trade(10)
        trade["exit_quote_observations"] = [
            {
                "level": "TP1", "status": "QUOTE_OBSERVED",
                "spread_bps": 2.0, "spread_cost_usdt_estimate": 0.10,
                "fee_estimate_usdt": 0.03,
                "quote_delay_after_candle_close_seconds": 1.0,
            },
            {
                "level": "TP2", "status": "QUOTE_OBSERVED",
                "spread_bps": 3.0, "spread_cost_usdt_estimate": 0.20,
                "fee_estimate_usdt": 0.04,
                "quote_delay_after_candle_close_seconds": 2.0,
            },
            {
                "level": "TP3", "status": "QUOTE_OBSERVED",
                "spread_bps": 4.0, "spread_cost_usdt_estimate": 0.30,
                "fee_estimate_usdt": 0.05,
                "quote_delay_after_candle_close_seconds": 3.0,
            },
        ]
        trade["final_exit_quote_observation"] = dict(
            trade["exit_quote_observations"][-1]
        )
        report = evaluate_edge([trade])
        coverage = report["exit_quote_coverage"]
        self.assertEqual(coverage["observed_exit_legs"], 3)
        self.assertEqual(coverage["valid_observed_exit_legs"], 3)
        self.assertEqual(coverage["signals_with_any_exit_quote_observation"], 1)
        self.assertAlmostEqual(
            coverage["sum_of_observed_exit_spread_cost_estimates_usdt"], 0.60
        )
        self.assertAlmostEqual(
            coverage["sum_of_configured_exit_fee_estimates_usdt"], 0.12
        )
        self.assertEqual(report.get("total_net_pnl"), None)
        self.assertIn("not executed fills", coverage["interpretation"])

    def test_exit_quote_coverage_keeps_partial_missing_legs_visible(self):
        trade = closed_trade(11, won=False)
        trade["exit_quote_observations"] = [
            {
                "level": "TP1", "status": "QUOTE_OBSERVED",
                "spread_cost_usdt_estimate": 0.10,
                "fee_estimate_usdt": 0.02,
            },
            {"level": "STOP_LOSS", "status": "STALE_OR_FUTURE_BOOK"},
        ]
        report = evaluate_edge([trade])
        coverage = report["exit_quote_coverage"]
        self.assertEqual(coverage["observed_exit_legs"], 2)
        self.assertEqual(coverage["valid_observed_exit_legs"], 1)
        self.assertAlmostEqual(coverage["exit_leg_quote_availability_percent"], 50.0)
        self.assertEqual(coverage["status_counts"]["STALE_OR_FUTURE_BOOK"], 1)
        self.assertAlmostEqual(
            coverage["sum_of_observed_exit_spread_cost_estimates_usdt"], 0.10
        )
        self.assertIn("partial diagnostic estimates", coverage["interpretation"])


    def test_exit_quote_coverage_isolated_by_market_and_timeframe(self):
        btc = closed_trade(21, market="BTC/USD", timeframe="15m")
        btc["exit_quote_observations"] = [{
            "level": "TP1", "status": "QUOTE_OBSERVED",
            "spread_bps": 2.0, "spread_cost_usdt_estimate": 0.1,
            "fee_estimate_usdt": 0.02,
        }]
        btc["final_exit_quote_observation"] = dict(btc["exit_quote_observations"][0])
        xau = closed_trade(22, market="XAU/USD", timeframe="1h", won=False)
        xau["exit_quote_observations"] = [{
            "level": "STOP_LOSS", "status": "STALE_OR_FUTURE_BOOK",
        }]

        report = evaluate_edge([btc, xau])
        by_market = report["exit_quote_dimensions"]["market"]
        by_timeframe = report["exit_quote_dimensions"]["timeframe"]

        self.assertEqual(by_market["BTC/USD"]["closed_paper_signals"], 1)
        self.assertEqual(by_market["BTC/USD"]["valid_observed_exit_legs"], 1)
        self.assertEqual(by_market["XAU/USD"]["closed_paper_signals"], 1)
        self.assertEqual(by_market["XAU/USD"]["valid_observed_exit_legs"], 0)
        self.assertEqual(by_timeframe["15M"]["valid_observed_exit_legs"], 1)
        self.assertEqual(by_timeframe["1H"]["valid_observed_exit_legs"], 0)
        self.assertEqual(report["exit_quote_coverage"]["observed_exit_legs"], 2)


    def test_round_trip_spread_coverage_requires_entry_and_every_exit_leg(self):
        trade = closed_trade(20)
        trade["market_context"] = {
            "entry_quote_status": "QUOTE_OBSERVED",
            "entry_spread_cost_usdt": 0.25,
            "entry_fee_estimate_usdt": 0.05,
        }
        trade["exit_quote_observations"] = [
            {"level": "TP1", "status": "QUOTE_OBSERVED",
             "spread_cost_usdt_estimate": 0.10, "fee_estimate_usdt": 0.02},
            {"level": "TP2", "status": "QUOTE_OBSERVED",
             "spread_cost_usdt_estimate": 0.15, "fee_estimate_usdt": 0.03},
            {"level": "TP3", "status": "QUOTE_OBSERVED",
             "spread_cost_usdt_estimate": 0.20, "fee_estimate_usdt": 0.04},
        ]
        report = evaluate_edge([trade])
        coverage = report["round_trip_spread_coverage"]
        self.assertEqual(coverage["complete_round_trip_spread_signals"], 1)
        self.assertAlmostEqual(
            coverage["complete_entry_spread_cost_estimate_usdt"], 0.25
        )
        self.assertAlmostEqual(
            coverage["complete_exit_spread_cost_estimate_usdt"], 0.45
        )
        self.assertAlmostEqual(
            coverage["complete_round_trip_spread_cost_estimate_usdt"], 0.70
        )
        self.assertEqual(coverage["complete_round_trip_fee_estimate_signals"], 1)
        self.assertAlmostEqual(
            coverage["complete_round_trip_configured_fee_estimate_usdt"], 0.14
        )
        self.assertIsNone(report.get("total_net_pnl"))
        self.assertIn("not actual fills", coverage["interpretation"])

    def test_round_trip_spread_coverage_excludes_partial_or_missing_legs(self):
        trade = closed_trade(21)
        trade["market_context"] = {
            "entry_quote_status": "QUOTE_OBSERVED",
            "entry_spread_cost_usdt": 0.25,
            "entry_fee_estimate_usdt": 0.05,
        }
        trade["exit_quote_observations"] = [
            {"level": "TP1", "status": "QUOTE_OBSERVED",
             "spread_cost_usdt_estimate": 0.10, "fee_estimate_usdt": 0.02},
            {"level": "STOP_LOSS", "status": "STALE_OR_FUTURE_BOOK"},
        ]
        report = evaluate_edge([trade])
        coverage = report["round_trip_spread_coverage"]
        self.assertEqual(coverage["complete_round_trip_spread_signals"], 0)
        self.assertEqual(coverage["missing_or_unavailable_exit_legs"], 1)
        self.assertEqual(coverage["signals_with_partial_or_unavailable_exit_legs"], 1)
        self.assertIsNone(
            coverage["complete_round_trip_spread_cost_estimate_usdt"]
        )
        self.assertEqual(coverage["complete_round_trip_fee_estimate_signals"], 0)


    def test_pullback_and_higher_timeframe_cohorts_are_reported_without_inference(self):
        pullback_win = closed_trade(31, won=True)
        pullback_win["market_context"].update({
            "is_pullback": True,
            "four_hour_trend": "BULLISH",
            "one_hour_trend": "BULLISH",
        })

        no_pullback_conflict = closed_trade(32, won=False)
        no_pullback_conflict["market_context"].update({
            "is_pullback": False,
            "four_hour_trend": "BULLISH",
            "one_hour_trend": "BEARISH",
        })

        no_pullback_against = closed_trade(33, won=False)
        no_pullback_against["market_context"].update({
            "is_pullback": False,
            "four_hour_trend": "BEARISH",
            "one_hour_trend": "BEARISH",
        })

        missing = closed_trade(34, won=False)
        report = evaluate_edge([
            pullback_win, no_pullback_conflict, no_pullback_against, missing
        ])

        pullback = report["dimensions"]["pullback_status"]
        alignment = report["dimensions"]["higher_timeframe_alignment"]
        self.assertEqual(pullback["PULLBACK"]["closed_signals"], 1)
        self.assertEqual(pullback["NO_PULLBACK"]["closed_signals"], 2)
        self.assertEqual(pullback["UNKNOWN"]["closed_signals"], 1)
        self.assertEqual(alignment["BOTH_ALIGNED"]["closed_signals"], 1)
        self.assertEqual(
            alignment["ONE_ALIGNED_ONE_CONFLICT"]["closed_signals"], 1
        )
        self.assertEqual(alignment["BOTH_CONFLICT"]["closed_signals"], 1)
        self.assertEqual(alignment["INCOMPLETE"]["closed_signals"], 1)
        self.assertTrue(all(
            row["evidence_level"] == "INSUFFICIENT_SAMPLE"
            for row in pullback.values()
        ))
        self.assertTrue(all(
            row["evidence_level"] == "INSUFFICIENT_SAMPLE"
            for row in alignment.values()
        ))

if __name__ == "__main__":
    unittest.main(verbosity=2)
