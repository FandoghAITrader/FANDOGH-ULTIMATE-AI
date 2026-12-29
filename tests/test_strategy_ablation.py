import unittest

from strategy_ablation import evaluate_strategy_ablation
from strategy_regime_engine import StrategyRegimeAdapter


class StrategyAblationTests(unittest.TestCase):
    def test_leave_one_out_identifies_strategy_that_changes_direction(self):
        rows = [
            {"name": "TREND_FOLLOWING", "long_score": 2, "short_score": 0},
            {"name": "MOMENTUM", "long_score": 3, "short_score": 0},
            {"name": "MEAN_REVERSION", "long_score": 0, "short_score": 3},
        ]
        result = evaluate_strategy_ablation(rows)
        self.assertEqual(result["status"], "OK")
        self.assertEqual(result["baseline"]["direction"], "LONG")
        momentum = next(x for x in result["effects"] if x["strategy"] == "MOMENTUM")
        self.assertEqual(momentum["direction_without_strategy"], "SHORT")
        self.assertTrue(momentum["direction_changed"])
        self.assertEqual(momentum["marginal_effect"], "SUPPORTIVE")

    def test_opposing_strategy_is_reported_without_mutating_input(self):
        rows = [
            {"name": "TREND_FOLLOWING", "long_score": 4, "short_score": 0},
            {"name": "MEAN_REVERSION", "long_score": 0, "short_score": 2},
        ]
        original = [dict(row) for row in rows]
        result = evaluate_strategy_ablation(rows)
        opposing = next(x for x in result["effects"] if x["strategy"] == "MEAN_REVERSION")
        self.assertEqual(opposing["marginal_effect"], "OPPOSING")
        self.assertEqual(rows, original)

    def test_wait_baseline_does_not_claim_a_decisive_strategy(self):
        result = evaluate_strategy_ablation([
            {"name": "A", "long_score": 2, "short_score": 0},
            {"name": "B", "long_score": 0, "short_score": 2},
        ])
        self.assertEqual(result["baseline"]["direction"], "WAIT")
        self.assertTrue(all(
            item["marginal_effect"] == "UNRESOLVED_BASELINE"
            for item in result["effects"]
        ))
        self.assertFalse(any(item["direction_changed"] for item in result["effects"]))

    def test_invalid_or_duplicate_strategy_rows_fail_closed(self):
        for rows in (
            [{"name": "A", "long_score": True, "short_score": 0}],
            [{"name": "A", "long_score": float("nan"), "short_score": 0}],
            [{"name": "A", "long_score": 1, "short_score": 0}] * 2,
        ):
            with self.subTest(rows=rows):
                result = evaluate_strategy_ablation(rows)
                self.assertEqual(result["status"], "INVALID_STRATEGY_EVIDENCE")
                self.assertEqual(result["effects"], [])

    def test_regime_reweighting_recomputes_ablation_on_weighted_scores(self):
        strategy = {
            "signal": "LONG",
            "long_score": 4,
            "short_score": 3,
            "strategies": [
                {"name": "TREND_FOLLOWING", "long_score": 4, "short_score": 0},
                {"name": "MEAN_REVERSION", "long_score": 0, "short_score": 3},
            ],
        }
        updated = StrategyRegimeAdapter().apply(
            strategy, {"status": "OK", "regime": "RANGING"}
        )
        self.assertEqual(updated["strategy_ablation"]["status"], "OK")
        self.assertEqual(
            updated["strategy_ablation"]["baseline"]["long_score"],
            sum(row["long_score"] for row in updated["strategies"]),
        )
        self.assertEqual(
            updated["strategy_ablation"]["baseline"]["short_score"],
            sum(row["short_score"] for row in updated["strategies"]),
        )
        self.assertEqual(strategy["strategies"][0]["long_score"], 4)

    def test_missing_strategies_are_not_interpreted_as_zero_edge(self):
        result = evaluate_strategy_ablation([])
        self.assertEqual(result["status"], "INSUFFICIENT_STRATEGIES")
        self.assertIsNone(result["baseline"])


if __name__ == "__main__":
    unittest.main()
