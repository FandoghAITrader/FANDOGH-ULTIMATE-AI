import unittest
from decimal import Decimal

from risk_engine import RiskEngine


class RiskEngineTests(unittest.TestCase):

    def setUp(self):
        self.engine = RiskEngine()

    def test_long_levels_are_correct(self):
        result = self.engine.calculate(
            direction="LONG",
            entry=100,
            atr=2,
            account_balance=1000,
        )

        self.assertEqual(result["entry"], 100)
        self.assertEqual(result["stop_loss"], 97)
        self.assertEqual(result["take_profits"], [104.5, 106, 109])
        self.assertEqual(result["mode"], "PAPER_ONLY")

    def test_short_levels_are_correct(self):
        result = self.engine.calculate(
            direction="SHORT",
            entry=100,
            atr=2,
            account_balance=1000,
        )

        self.assertEqual(result["entry"], 100)
        self.assertEqual(result["stop_loss"], 103)
        self.assertEqual(result["take_profits"], [95.5, 94, 91])

    def test_long_targets_are_strictly_ascending(self):
        result = self.engine.calculate("LONG", 100, 2)
        targets = result["take_profits"]

        self.assertEqual(len(targets), 3)
        self.assertLess(targets[0], targets[1])
        self.assertLess(targets[1], targets[2])

    def test_short_targets_are_strictly_descending(self):
        result = self.engine.calculate("SHORT", 100, 2)
        targets = result["take_profits"]

        self.assertEqual(len(targets), 3)
        self.assertGreater(targets[0], targets[1])
        self.assertGreater(targets[1], targets[2])

    def test_duplicate_ratios_are_rejected(self):
        with self.assertRaises(ValueError):
            RiskEngine(risk_reward_ratios=(1.5, 1.5, 3.0))

    def test_unsorted_ratios_are_rejected(self):
        with self.assertRaises(ValueError):
            RiskEngine(risk_reward_ratios=(2.0, 1.5, 3.0))

    def test_invalid_direction_is_rejected(self):
        with self.assertRaises(ValueError):
            self.engine.calculate("BUY", 100, 2)

    def test_zero_entry_is_rejected(self):
        with self.assertRaises(ValueError):
            self.engine.calculate("LONG", 0, 2)

    def test_zero_atr_is_rejected(self):
        with self.assertRaises(ValueError):
            self.engine.calculate("LONG", 100, 0)

    def test_negative_atr_is_rejected(self):
        with self.assertRaises(ValueError):
            self.engine.calculate("LONG", 100, -2)

    def test_nan_entry_is_rejected(self):
        with self.assertRaises(ValueError):
            self.engine.calculate("LONG", float("nan"), 2)

    def test_infinite_atr_is_rejected(self):
        with self.assertRaises(ValueError):
            self.engine.calculate("LONG", 100, float("inf"))

    def test_boolean_entry_is_rejected(self):
        with self.assertRaises(ValueError):
            self.engine.calculate("LONG", True, 2)

    def test_invalid_balance_is_rejected(self):
        with self.assertRaises(ValueError):
            self.engine.calculate("LONG", 100, 2, account_balance=-100)

    def test_risk_amount_is_one_percent(self):
        result = self.engine.calculate("LONG", 100, 2, account_balance=1000)

        self.assertEqual(result["risk_amount"], 10)
        self.assertEqual(result["risk_percent"], 1.0)

    def test_smaller_portfolio_risk_budget_is_supported(self):
        result = self.engine.calculate(
            "LONG", 100, 2, account_balance=1000, risk_amount=4.5
        )
        self.assertEqual(result["risk_amount"], 4.5)
        self.assertEqual(result["risk_percent"], 0.45)

    def test_portfolio_risk_override_cannot_exceed_per_trade_limit(self):
        with self.assertRaisesRegex(ValueError, "exceeds per-trade limit"):
            self.engine.calculate(
                "LONG", 100, 2, account_balance=1000, risk_amount=10.01
            )

    def test_invalid_portfolio_risk_override_is_rejected(self):
        for value in (0, -1, float("nan"), float("inf"), True):
            with self.subTest(value=value):
                with self.assertRaises(ValueError):
                    self.engine.calculate(
                        "LONG", 100, 2, account_balance=1000, risk_amount=value
                    )

    def test_result_is_paper_only(self):
        result = self.engine.calculate("LONG", 100, 2)

        self.assertEqual(result["mode"], "PAPER_ONLY")
        self.assertTrue(result["educational_only"])

    def test_rounding_cannot_collapse_price_levels(self):
        engine = RiskEngine(price_precision=4)

        with self.assertRaises(ValueError):
            engine.calculate("LONG", entry=100, atr=0.00001)

    def test_custom_tick_size_is_used(self):
        result = self.engine.calculate(
            "LONG",
            entry=100,
            atr=2,
            tick_size=0.25,
        )

        for price in [
            result["entry"],
            result["stop_loss"],
            *result["take_profits"],
        ]:
            units = price / 0.25
            self.assertAlmostEqual(units, round(units), places=8)

        self.assertEqual(result["tick_size"], 0.25)

    def test_custom_tick_size_rounding_keeps_risk_distance_consistent(self):
        engine = RiskEngine(price_precision=4)

        result = engine.calculate(
            direction="LONG",
            entry=100,
            atr=0.13,
            tick_size=0.1,
        )

        self.assertEqual(result["entry"], 100)
        self.assertEqual(result["stop_loss"], 99.8)
        self.assertAlmostEqual(result["risk_distance"], 0.195, places=4)
        self.assertEqual(result["tick_size"], 0.1)
        self.assertEqual(result["mode"], "PAPER_ONLY")
        self.assertTrue(result["educational_only"])

    def test_invalid_tick_size_is_rejected(self):
        for tick_size in (0, -0.01, float("nan"), float("inf")):
            with self.subTest(tick_size=tick_size):
                with self.assertRaises(ValueError):
                    self.engine.calculate(
                        "LONG",
                        100,
                        2,
                        tick_size=tick_size,
                    )

    def test_custom_tick_size_preserves_long_order(self):
        result = self.engine.calculate(
            "LONG",
            entry=100,
            atr=2,
            tick_size=0.25,
        )

        self.assertLess(result["stop_loss"], result["entry"])
        self.assertLess(result["entry"], result["take_profits"][0])
        self.assertLess(result["take_profits"][0], result["take_profits"][1])
        self.assertLess(result["take_profits"][1], result["take_profits"][2])

    def test_custom_tick_size_preserves_short_order(self):
        result = self.engine.calculate(
            "SHORT",
            entry=100,
            atr=2,
            tick_size=0.25,
        )

        self.assertGreater(result["stop_loss"], result["entry"])
        self.assertGreater(result["entry"], result["take_profits"][0])
        self.assertGreater(result["take_profits"][0], result["take_profits"][1])
        self.assertGreater(result["take_profits"][1], result["take_profits"][2])


    def test_fractional_cent_balance_never_rounds_risk_budget_above_cap(self):
        balance = 999.99
        result = self.engine.calculate(
            "LONG", 100, 2, account_balance=balance
        )
        exact_cap = balance * 1.0 / 100
        self.assertEqual(result["account_balance"], balance)
        self.assertLessEqual(result["risk_amount"], exact_cap)
        self.assertAlmostEqual(result["risk_amount"], 9.9999)
        self.assertLessEqual(
            result["risk_amount"] / result["account_balance"] * 100,
            1.0,
        )

    def test_risk_override_cannot_exceed_cap_within_float_epsilon(self):
        balance = 999.99
        exact_cap = Decimal(str(balance)) * Decimal("1.0") / Decimal("100")
        slightly_over = float(exact_cap + Decimal("0.0000000005"))
        with self.assertRaisesRegex(ValueError, "exceeds per-trade limit"):
            self.engine.calculate(
                "LONG", 100, 2,
                account_balance=balance,
                risk_amount=slightly_over,
            )

    def test_fractional_cent_risk_override_is_not_rounded_up(self):
        balance = 999.99
        requested = 9.9998
        result = self.engine.calculate(
            "LONG", 100, 2,
            account_balance=balance,
            risk_amount=requested,
        )
        self.assertEqual(result["risk_amount"], requested)
        self.assertLessEqual(result["risk_amount"], balance * 1.0 / 100)



if __name__ == "__main__":
    unittest.main(verbosity=2)
