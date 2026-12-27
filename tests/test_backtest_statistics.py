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

    def test_invalid_samples_fail_closed(self):
        for values in ([float("nan")], [float("inf")], [True], ["bad"]):
            with self.subTest(values=values):
                with self.assertRaises(ValueError):
                    evaluate_trade_sample(values)


if __name__ == "__main__":
    unittest.main()
