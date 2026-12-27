import unittest

from paper_metrics import PaperMetrics


class ObservedExecutionCostTests(unittest.TestCase):
    def make_record(self, evaluation="TP3_TOUCHED", highest=3):
        levels = ["TP1", "TP2", "TP3"] if evaluation == "TP3_TOUCHED" else ["TP1", "STOP_LOSS"]
        quantities = [0.01, 0.01, 0.01] if evaluation == "TP3_TOUCHED" else [0.01, 0.02]
        observations = []
        for index, (level, quantity) in enumerate(zip(levels, quantities)):
            observations.append({
                "status": "QUOTE_OBSERVED",
                "observation_type": "POST_CANDLE_TOP_OF_BOOK_OBSERVATION_NOT_EXECUTION",
                "level": level,
                "quantity_underlying": quantity,
                "spread_cost_usdt_estimate": 0.10 + index * 0.01,
                "fee_estimate_usdt": 0.10 + index * 0.01,
                "fee_rate": 0.0008,
                "fee_status": "ESTIMATED_FROM_SNAPSHOTTED_RATE",
                "adverse_vs_theoretical_exit_usdt_estimate": 0.02,
            })
        return {
            "status": "CLOSED",
            "evaluation_status": evaluation,
            "highest_target_hit": highest,
            "position_size": {"underlying_quantity": 0.03},
            "cost_model": {"fee_rate": 0.0008},
            "market_context": {
                "entry_quote_status": "OK",
                "entry_spread_cost_usdt": 0.30,
                "entry_fee_rate": 0.0008,
                "entry_fee_estimate_usdt": 0.10,
                "entry_fee_status": "ESTIMATED_FROM_EXPLICIT_RATE",
            },
            "exit_quote_observations": observations,
        }

    def test_tp3_trade_aggregates_complete_entry_and_exit_quotes(self):
        result = PaperMetrics.observed_execution_costs(self.make_record())
        self.assertEqual(result["status"], "COMPLETE_ENTRY_AND_EXIT_QUOTES_WITH_FEES")
        self.assertTrue(result["quote_observations_complete"])
        self.assertTrue(result["fee_estimates_complete"])
        self.assertAlmostEqual(result["exit_spread_cost_usdt"], 0.33)
        self.assertAlmostEqual(result["round_trip_spread_cost_estimate_usdt"], 0.63)
        self.assertAlmostEqual(result["exit_fee_estimate_usdt"], 0.33)
        self.assertAlmostEqual(result["round_trip_fee_estimate_usdt"], 0.43)
        self.assertAlmostEqual(result["round_trip_cost_estimate_usdt"], 1.06)
        self.assertAlmostEqual(result["exit_adverse_vs_theoretical_levels_usdt"], 0.06)

    def test_stop_after_partial_tp_requires_remaining_exit_quantity(self):
        record = self.make_record("STOP_LOSS_TOUCHED", 1)
        result = PaperMetrics.observed_execution_costs(record)
        self.assertEqual(result["status"], "COMPLETE_ENTRY_AND_EXIT_QUOTES_WITH_FEES")
        self.assertEqual(result["expected_exit_legs"], 2)
        self.assertAlmostEqual(result["exit_quantity_underlying"], 0.03)

    def test_missing_exit_quote_is_not_reported_as_complete(self):
        record = self.make_record()
        record["exit_quote_observations"][1]["status"] = "STALE_OR_FUTURE_BOOK"
        result = PaperMetrics.observed_execution_costs(record)
        self.assertEqual(result["status"], "EXIT_QUOTE_UNAVAILABLE_OR_NOT_CONTEMPORANEOUS")
        self.assertFalse(result["quote_observations_complete"])
        self.assertIsNone(result["round_trip_cost_estimate_usdt"])

    def test_exit_quantity_mismatch_is_rejected(self):
        record = self.make_record()
        record["exit_quote_observations"][2]["quantity_underlying"] = 0.005
        result = PaperMetrics.observed_execution_costs(record)
        self.assertEqual(result["status"], "EXIT_QUANTITY_DOES_NOT_MATCH_POSITION")
        self.assertFalse(result["quote_observations_complete"])

    def test_missing_fee_configuration_keeps_spread_only_audit(self):
        record = self.make_record()
        record["cost_model"] = None
        record["market_context"]["entry_fee_rate"] = None
        record["market_context"]["entry_fee_estimate_usdt"] = None
        record["market_context"]["entry_fee_status"] = "NOT_CONFIGURED"
        for item in record["exit_quote_observations"]:
            item["fee_rate"] = None
            item["fee_estimate_usdt"] = None
            item["fee_status"] = "NOT_CONFIGURED"
        result = PaperMetrics.observed_execution_costs(record)
        self.assertEqual(result["status"], "COMPLETE_QUOTES_FEES_NOT_FULLY_CONFIGURED")
        self.assertTrue(result["quote_observations_complete"])
        self.assertFalse(result["fee_estimates_complete"])
        self.assertAlmostEqual(result["round_trip_spread_cost_estimate_usdt"], 0.63)
        self.assertIsNone(result["round_trip_cost_estimate_usdt"])

    def test_summary_exposes_quote_cost_coverage_separately_from_net_pnl(self):
        record = self.make_record()
        summary = PaperMetrics.summarize([record])
        self.assertEqual(summary["exit_quote_complete_signals"], 1)
        self.assertEqual(summary["round_trip_quote_fee_measured_signals"], 1)
        self.assertAlmostEqual(
            summary["total_round_trip_quote_spread_cost_estimate_usdt"], 0.63
        )
        self.assertAlmostEqual(
            summary["total_round_trip_quote_cost_estimate_usdt"], 1.06
        )
        # Quote observations never masquerade as confirmed fills or net PnL.
        self.assertEqual(summary["net_measured_signals"], 0)
        self.assertIsNone(summary["total_net_pnl"])

    def test_manual_close_without_timestamped_exit_quote_is_excluded(self):
        record = self.make_record("MANUALLY_CLOSED", 0)
        record["evaluation_status"] = "MANUALLY_CLOSED"
        result = PaperMetrics.observed_execution_costs(record)
        self.assertEqual(result["status"], "EXIT_PATTERN_NOT_SUPPORTED")


if __name__ == "__main__":
    unittest.main(verbosity=2)
