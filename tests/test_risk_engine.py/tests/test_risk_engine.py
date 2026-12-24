
import unittest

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
        self.assertEqual(
            result["take_profits"],
            [104.5, 106, 109],
        )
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
        self.assertEqual(
            result["take_profits"],
            [95.5, 94, 91],
        )

    def test_long_targets_are_strictly_ascending(self):
        result = self.engine.calculate(
            "LONG", 100, 2
        )

        targets = result["take_profits"]

        self.assertEqual(len(targets), 3)
        self.assertLess(targets[0], targets[1])
        self.assertLess(targets[1], targets[2])

    def test_short_targets_are_strictly_descending(self):
        result = self.engine.calculate(
            "SHORT", 100, 2
        )

        targets = result["take_profits"]

        self.assertEqual(len(targets), 3)
        self.assertGreater(targets[0], targets[1])
        self.assertGreater(targets[1], targets[2])

    def test_duplicate_ratios_are_rejected(self):
        with self.assertRaises(ValueError):
            RiskEngine(
                risk_reward_ratios=(1.5, 1.5, 3.0)
            )

    def test_unsorted_ratios_are_rejected(self):
        with self.assertRaises(ValueError):
            RiskEngine(
                risk_reward_ratios=(2.0, 1.5, 3.0)
            )

    def test_invalid_direction_is_rejected(self):
        with self.assertRaises(ValueError):
            self.engine.calculate(
                "BUY", 100, 2
            )

    def test_zero_entry_is_rejected(self):
        with self.assertRaises(ValueError):
            self.engine.calculate(
                "LONG", 0, 2
            )

    def test_zero_atr_is_rejected(self):
        with self.assertRaises(ValueError):
            self.engine.calculate(
                "LONG", 100, 0
            )

    def test_negative_atr_is_rejected(self):
        with self.assertRaises(ValueError):
            self.engine.calculate(
                "LONG", 100, -2
            )

    def test_nan_entry_is_rejected(self):
        with self.assertRaises(ValueError):
            self.engine.calculate(
                "LONG", float("nan"), 2
            )

    def test_infinite_atr_is_rejected(self):
        with self.assertRaises(ValueError):
            self.engine.calculate(
                "LONG", 100, float("inf")
            )

    def test_boolean_entry_is_rejected(self):
        with self.assertRaises(ValueError):
            self.engine.calculate(
                "LONG", True, 2
            )

    def test_invalid_balance_is_rejected(self):
        with self.assertRaises(ValueError):
            self.engine.calculate(
                "LONG", 100, 2,
                account_balance=-100,
            )

    def test_risk_amount_is_one_percent(self):
        result = self.engine.calculate(
            "LONG", 100, 2,
            account_balance=1000,
        )

        self.assertEqual(result["risk_amount"], 10)
        self.assertEqual(result["risk_percent"], 1.0)

    def test_result_is_paper_only(self):
        result = self.engine.calculate(
            "LONG", 100, 2
        )

        self.assertEqual(result["mode"], "PAPER_ONLY")
        self.assertTrue(result["educational_only"])

    def test_rounding_cannot_collapse_price_levels(self):
        engine = RiskEngine(price_precision=4)

        with self.assertRaises(ValueError):
            engine.calculate(
                "LONG",
                entry=100,
                atr=0.00001,
            )


if __name__ == "__main__":
    unittest.main(verbosity=2)
