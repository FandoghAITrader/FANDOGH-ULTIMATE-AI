import unittest

from feature_dependence_audit import evaluate_feature_dependence


class FeatureDependenceAuditTests(unittest.TestCase):
    def test_detects_perfect_linear_and_rank_dependence(self):
        report = evaluate_feature_dependence({
            "ema_trend": list(range(40)),
            "momentum": [value * 3 + 2 for value in range(40)],
            "reversal": list(reversed(range(40))),
        })
        self.assertEqual(report["status"], "OK")
        self.assertEqual(report["pair_count"], 3)
        pair = next(
            item for item in report["pairs"]
            if {item["left"], item["right"]} == {"ema_trend", "momentum"}
        )
        self.assertAlmostEqual(pair["pearson"], 1.0)
        self.assertAlmostEqual(pair["spearman"], 1.0)
        self.assertEqual(len(report["high_correlation_pairs"]), 3)

    def test_pairwise_missing_values_do_not_become_zeroes(self):
        left = [float(index) for index in range(40)]
        right = [float(index * 2) for index in range(40)]
        left[0] = float("nan")
        right[1] = float("inf")
        report = evaluate_feature_dependence({"a": left, "b": right})
        self.assertEqual(report["pairs"][0]["sample_count"], 38)
        self.assertAlmostEqual(report["pairs"][0]["pearson"], 1.0)

    def test_insufficient_samples_and_constant_series_are_withheld(self):
        report = evaluate_feature_dependence({
            "a": [1.0] * 30,
            "b": [float(index) for index in range(30)],
        })
        self.assertEqual(report["pairs"][0]["status"], "CONSTANT_FEATURE")
        small = evaluate_feature_dependence(
            {"a": [1, 2, 3], "b": [2, 4, 6]}, min_samples=10
        )
        self.assertEqual(
            small["pairs"][0]["status"], "INSUFFICIENT_PAIRWISE_SAMPLES"
        )
        self.assertIsNone(small["pairs"][0]["pearson"])

    def test_rejects_misaligned_or_boolean_inputs(self):
        with self.assertRaises(ValueError):
            evaluate_feature_dependence({"a": [1, 2, 3], "b": [1, 2]})
        with self.assertRaises(ValueError):
            evaluate_feature_dependence({"a": [1, True, 3], "b": [1, 2, 3]})

    def test_empty_or_single_feature_does_not_claim_independence(self):
        report = evaluate_feature_dependence({"only_one": [1, 2, 3]})
        self.assertEqual(report["status"], "INSUFFICIENT_FEATURES")
        self.assertEqual(report["high_correlation_pairs"], [])


if __name__ == "__main__":
    unittest.main()
