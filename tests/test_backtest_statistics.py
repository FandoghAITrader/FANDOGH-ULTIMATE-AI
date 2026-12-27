import unittest

from backtest_statistics import evaluate_trade_sample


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


if __name__ == "__main__":
    unittest.main()
