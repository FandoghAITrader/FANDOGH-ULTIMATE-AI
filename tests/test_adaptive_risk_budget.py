import unittest

from adaptive_risk_budget import AdaptiveRiskBudget


class AdaptiveRiskBudgetTests(unittest.TestCase):
    def setUp(self):
        self.engine = AdaptiveRiskBudget()
        self.daily = {"blocked": False, "daily_pnl": 0.0, "limit_amount": 20.0}

    def test_trending_market_preserves_base_budget_without_daily_loss(self):
        result = self.engine.calculate(10, {"regime": "TRENDING"}, self.daily)
        self.assertFalse(result["blocked"])
        self.assertEqual(result["risk_amount"], 10)
        self.assertEqual(result["risk_multiplier"], 1.0)

    def test_high_volatility_reduces_risk(self):
        result = self.engine.calculate(10, {"regime": "HIGH_VOLATILITY"}, self.daily)
        self.assertEqual(result["risk_amount"], 5)
        self.assertEqual(result["risk_multiplier"], 0.5)

    def test_unknown_regime_uses_conservative_fallback(self):
        result = self.engine.calculate(10, {"regime": "UNRECOGNIZED"}, self.daily)
        self.assertEqual(result["regime"], "UNKNOWN")
        self.assertEqual(result["risk_amount"], 5)

    def test_daily_loss_scales_budget_down_continuously(self):
        daily = {"blocked": False, "daily_pnl": -10, "limit_amount": 20}
        result = self.engine.calculate(10, {"regime": "TRENDING"}, daily)
        self.assertEqual(result["daily_loss_utilization"], 0.5)
        self.assertEqual(result["risk_amount"], 6.25)

    def test_regime_and_daily_factors_use_the_more_conservative_factor(self):
        daily = {"blocked": False, "daily_pnl": -10, "limit_amount": 20}
        result = self.engine.calculate(10, {"regime": "RANGING"}, daily)
        self.assertEqual(result["risk_multiplier"], 0.625)
        self.assertEqual(result["risk_amount"], 6.25)

    def test_risk_is_never_increased_above_portfolio_allowance(self):
        for regime in ("TRENDING", "RANGING", "HIGH_VOLATILITY", "TRANSITIONAL", "UNKNOWN"):
            result = self.engine.calculate(3.75, {"regime": regime}, self.daily)
            self.assertLessEqual(result["risk_amount"], 3.75)

    def test_daily_guard_block_is_propagated(self):
        daily = {"blocked": True, "daily_pnl": -20, "limit_amount": 20, "reason": "LOSS_LIMIT"}
        result = self.engine.calculate(10, {"regime": "TRENDING"}, daily)
        self.assertTrue(result["blocked"])
        self.assertEqual(result["reason"], "LOSS_LIMIT")

    def test_missing_daily_telemetry_fails_closed(self):
        result = self.engine.calculate(10, {"regime": "TRENDING"}, {"blocked": False})
        self.assertTrue(result["blocked"])
        self.assertEqual(result["reason"], "DAILY_LOSS_TELEMETRY_UNAVAILABLE")

    def test_invalid_budget_fails_closed(self):
        for value in (0, -1, None, float("nan"), float("inf"), True):
            with self.subTest(value=value):
                self.assertTrue(
                    self.engine.calculate(value, {"regime": "TRENDING"}, self.daily)["blocked"]
                )

    def test_invalid_configuration_is_rejected(self):
        with self.assertRaises(ValueError):
            AdaptiveRiskBudget(minimum_daily_multiplier=0)
        with self.assertRaises(ValueError):
            AdaptiveRiskBudget(regime_multipliers={"TRENDING": 1})


if __name__ == "__main__":
    unittest.main(verbosity=2)
