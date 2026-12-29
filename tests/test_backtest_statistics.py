import unittest

from backtest_statistics import evaluate_trade_sample, evaluate_execution_cost_stress


class BacktestStatisticsTests(unittest.TestCase):
    def test_empty_sample_is_withheld(self):
        result = evaluate_trade_sample([])
        self.assertEqual(result["sample_adequacy"], "INSUFFICIENT_SAMPLE")
        self.assertIsNone(result["win_rate_95_ci_percent"])
        self.assertIsNone(result["expectancy_95_ci_r"])
        self.assertEqual(result["bootstrap_replicates"], 0)

    def test_small_sample_is_explicitly_insufficient(self):
        result = evaluate_trade_sample([1.0, -1.0, 0.0])
        self.assertEqual(result["sample_size"], 3)
        self.assertEqual(result["sample_adequacy"], "INSUFFICIENT_SAMPLE")
        self.assertIsNotNone(result["win_rate_95_ci_percent"])
        self.assertIsNotNone(result["expectancy_95_ci_r"])
        self.assertEqual(result["bootstrap_replicates"], 2000)

    def test_threshold_is_not_misrepresented_as_profitability(self):
        result = evaluate_trade_sample([1.0] * 30)
        self.assertEqual(result["sample_adequacy"], "SAMPLE_SIZE_THRESHOLD_MET")
        self.assertEqual(result["win_rate_95_ci_percent"][0] < 100.0, True)
        self.assertIn("not a probability", result["interpretation"])

    def test_bootstrap_is_deterministic(self):
        values = [1.0, -0.5, 0.25, -0.25, 0.0] * 8
        self.assertEqual(
            evaluate_trade_sample(values),
            evaluate_trade_sample(values),
        )

    def test_timestamped_samples_use_dependence_aware_daily_blocks(self):
        day_ms = 86_400_000
        values = [1.0, -0.5] * 20
        timestamps = [1_800_000_000_000 + (index // 2) * day_ms for index in range(len(values))]
        result = evaluate_trade_sample(values, timestamps)
        self.assertEqual(result["method"], "MOVING_BLOCK_BOOTSTRAP_BY_UTC_ENTRY_DAY")
        self.assertEqual(result["bootstrap_day_count"], 20)
        self.assertEqual(result["statistical_status"], "DEPENDENCE_AWARE_INTERVALS_AVAILABLE")
        self.assertEqual(result["bootstrap_replicates"], 2000)
        self.assertIsNotNone(result["expectancy_95_ci_r"])

    def test_too_few_independent_days_withhold_intervals(self):
        day_ms = 86_400_000
        values = [1.0, -0.5] * 4
        timestamps = [1_800_000_000_000 + (index // 2) * day_ms for index in range(len(values))]
        result = evaluate_trade_sample(values, timestamps)
        self.assertEqual(result["statistical_status"], "INSUFFICIENT_INDEPENDENT_TIME_CLUSTERS")
        self.assertIsNone(result["expectancy_95_ci_r"])
        self.assertIsNone(result["win_rate_95_ci_percent"])

    def test_missing_timestamp_withholds_dependence_aware_intervals(self):
        values = [1.0, -0.5] * 12
        timestamps = [None] * len(values)
        result = evaluate_trade_sample(values, timestamps)
        self.assertEqual(result["statistical_status"], "INVALID_TIMESTAMP_COVERAGE")
        self.assertIsNone(result["expectancy_95_ci_r"])
        self.assertIsNone(result["win_rate_95_ci_percent"])
    def test_invalid_samples_fail_closed(self):
        for values in ([float("nan")], [float("inf")], [True], ["bad"]):
            with self.subTest(values=values):
                with self.assertRaises(ValueError):
                    evaluate_trade_sample(values)



    def test_execution_cost_stress_scales_only_slippage_and_keeps_funding_separate(self):
        trades = [{
            "status": "CLOSED",
            "costs": {
                "net_pnl_before_funding": 100.0,
                "fees": 10.0,
                "slippage_cost": 20.0,
                "funding_included": True,
                "funding_pnl": -5.0,
                "net_pnl": 95.0,
            },
        }]
        result = evaluate_execution_cost_stress(trades)
        self.assertEqual(result["status"], "COMPLETE_WITH_FUNDING")
        self.assertTrue(result["diagnostic_only"])
        self.assertEqual(len(result["scenarios"]), 9)
        base_fee_scenarios = [
            item for item in result["scenarios"]
            if item["fee_multiplier"] == 1.0
        ]
        self.assertEqual(
            [item["net_pnl_before_funding"] for item in base_fee_scenarios],
            [100.0, 90.0, 80.0],
        )
        self.assertEqual(
            [item["net_pnl"] for item in base_fee_scenarios],
            [95.0, 85.0, 75.0],
        )
        higher_fee = next(
            item for item in result["scenarios"]
            if item["slippage_multiplier"] == 1.0
            and item["fee_multiplier"] == 1.5
        )
        self.assertEqual(higher_fee["net_pnl_before_funding"], 95.0)
        self.assertEqual(higher_fee["net_pnl"], 90.0)

    def test_execution_cost_stress_withholds_net_pnl_when_funding_is_missing(self):
        trades = [{
            "status": "CLOSED",
            "costs": {
                "net_pnl_before_funding": 12.0,
                "fees": 2.0,
                "slippage_cost": 1.0,
                "funding_included": False,
                "funding_pnl": None,
                "net_pnl": None,
            },
        }]
        result = evaluate_execution_cost_stress(trades)
        self.assertEqual(result["status"], "COMPLETE_BEFORE_FUNDING_ONLY")
        self.assertEqual(result["scenarios"][0]["net_pnl_before_funding"], 12.0)
        self.assertIsNone(result["scenarios"][0]["net_pnl"])

    def test_execution_cost_stress_fails_closed_on_incomplete_cost_coverage(self):
        result = evaluate_execution_cost_stress([
            {"status": "CLOSED", "costs": {"net_pnl_before_funding": 10.0}}
        ])
        self.assertEqual(result["status"], "INCOMPLETE_COST_COVERAGE")
        self.assertEqual(result["scenarios"], [])

    def test_execution_cost_stress_rejects_invalid_multipliers(self):
        for multipliers in ((0.5,), (float("nan"),), (True,), (1.0, 1.0)):
            with self.subTest(multipliers=multipliers):
                with self.assertRaises(ValueError):
                    evaluate_execution_cost_stress([], multipliers)
        for multipliers in ((0.5,), (float("inf"),), (True,), (1.0, 1.0)):
            with self.subTest(fee_multipliers=multipliers):
                with self.assertRaises(ValueError):
                    evaluate_execution_cost_stress([], (1.0,), multipliers)

if __name__ == "__main__":
    unittest.main()
