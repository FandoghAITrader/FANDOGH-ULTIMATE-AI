import unittest

from ultimate_ai import UltimateAI


class TestUltimateAIRiskOutputValidation(unittest.TestCase):

    def make_valid_risk(self, direction="LONG"):
        common = {
            "mode": "PAPER_ONLY",
            "risk_distance": 2.0,
            "risk_reward_ratios": [1.5, 2.0, 3.0],
            "account_balance": 1000.0,
            "risk_amount": 10.0,
            "risk_percent": 1.0,
            "price_precision": 4,
            "tick_size": 0.1,
            "educational_only": True,
        }

        if direction == "LONG":
            return {
                **common,
                "direction": "LONG",
                "entry": 100.0,
                "stop_loss": 98.0,
                "take_profits": [102.0, 104.0, 106.0],
            }

        return {
            **common,
            "direction": "SHORT",
            "entry": 100.0,
            "stop_loss": 102.0,
            "take_profits": [98.0, 96.0, 94.0],
        }

    def validate(self, risk, direction="LONG", tick_size=0.1):
        return UltimateAI.validate_risk_output(
            risk,
            direction,
            tick_size,
        )

    def test_valid_long_output_is_accepted(self):
        self.assertTrue(
            self.validate(self.make_valid_risk("LONG"))
        )

    def test_valid_short_output_is_accepted(self):
        self.assertTrue(
            self.validate(
                self.make_valid_risk("SHORT"),
                "SHORT",
            )
        )

    def test_non_dictionary_output_is_rejected(self):
        for risk in (None, [], "invalid", 123):
            with self.subTest(risk=risk):
                self.assertFalse(self.validate(risk))

    def test_wrong_or_missing_mode_is_rejected(self):
        for mode in ("LIVE", None):
            risk = self.make_valid_risk()
            risk["mode"] = mode
            with self.subTest(mode=mode):
                self.assertFalse(self.validate(risk))

    def test_direction_mismatch_is_rejected(self):
        self.assertFalse(
            self.validate(self.make_valid_risk("LONG"), "SHORT")
        )

    def test_invalid_direction_is_rejected(self):
        risk = self.make_valid_risk()
        for direction in ("BUY", "SELL", None, ""):
            with self.subTest(direction=direction):
                self.assertFalse(self.validate(risk, direction))

    def test_invalid_tick_sizes_are_rejected(self):
        risk = self.make_valid_risk()
        for tick in (None, 0, -0.1, float("inf"),
                     float("-inf"), float("nan"), True, "invalid"):
            with self.subTest(tick=tick):
                self.assertFalse(self.validate(risk, tick_size=tick))

    def test_risk_tick_must_match_market_tick(self):
        risk = self.make_valid_risk()
        risk["tick_size"] = 0.01
        self.assertFalse(self.validate(risk, tick_size=0.1))

    def test_missing_or_invalid_tick_metadata_is_rejected(self):
        for value in (None, 0, -0.1, True, "invalid"):
            risk = self.make_valid_risk()
            risk["tick_size"] = value
            with self.subTest(value=value):
                self.assertFalse(self.validate(risk))

    def test_missing_price_fields_are_rejected(self):
        for field in ("entry", "stop_loss", "take_profits"):
            risk = self.make_valid_risk()
            risk.pop(field)
            with self.subTest(field=field):
                self.assertFalse(self.validate(risk))

    def test_invalid_entry_and_stop_are_rejected(self):
        for field in ("entry", "stop_loss"):
            for value in (None, 0, -1, True, float("nan"),
                          float("inf"), float("-inf"), "invalid"):
                risk = self.make_valid_risk()
                risk[field] = value
                with self.subTest(field=field, value=value):
                    self.assertFalse(self.validate(risk))

    def test_take_profits_must_contain_exactly_three_values(self):
        for targets in (None, [], [102.0], [102.0, 104.0],
                        [102.0, 104.0, 106.0, 108.0], "102,104,106"):
            risk = self.make_valid_risk()
            risk["take_profits"] = targets
            with self.subTest(targets=targets):
                self.assertFalse(self.validate(risk))

    def test_invalid_take_profit_values_are_rejected(self):
        for value in (None, 0, -1, True, float("nan"),
                      float("inf"), float("-inf"), "invalid"):
            risk = self.make_valid_risk()
            risk["take_profits"][1] = value
            with self.subTest(value=value):
                self.assertFalse(self.validate(risk))

    def test_prices_must_align_with_tick_size(self):
        cases = (
            ("entry", 100.05),
            ("stop_loss", 98.05),
            ("target", 102.05),
        )

        for field, value in cases:
            risk = self.make_valid_risk()
            if field == "target":
                risk["take_profits"][0] = value
            else:
                risk[field] = value

            with self.subTest(field=field):
                self.assertFalse(self.validate(risk))

    def test_long_stop_must_be_below_entry(self):
        for stop in (100.0, 101.0, 0, -1):
            risk = self.make_valid_risk("LONG")
            risk["stop_loss"] = stop
            with self.subTest(stop=stop):
                self.assertFalse(self.validate(risk, "LONG"))

    def test_short_stop_must_be_above_entry(self):
        for stop in (100.0, 99.0, 0, -1):
            risk = self.make_valid_risk("SHORT")
            risk["stop_loss"] = stop
            with self.subTest(stop=stop):
                self.assertFalse(self.validate(risk, "SHORT"))

    def test_long_targets_must_be_strictly_ascending(self):
        for targets in (
            [102.0, 102.0, 106.0],
            [104.0, 102.0, 106.0],
            [102.0, 106.0, 104.0],
            [99.0, 104.0, 106.0],
        ):
            risk = self.make_valid_risk("LONG")
            risk["take_profits"] = targets
            with self.subTest(targets=targets):
                self.assertFalse(self.validate(risk, "LONG"))

    def test_short_targets_must_be_strictly_descending(self):
        for targets in (
            [98.0, 98.0, 94.0],
            [96.0, 98.0, 94.0],
            [98.0, 94.0, 96.0],
            [101.0, 96.0, 94.0],
        ):
            risk = self.make_valid_risk("SHORT")
            risk["take_profits"] = targets
            with self.subTest(targets=targets):
                self.assertFalse(self.validate(risk, "SHORT"))

    def test_missing_risk_distance_is_rejected(self):
        risk = self.make_valid_risk()
        risk.pop("risk_distance")
        self.assertFalse(self.validate(risk))

    def test_invalid_risk_distance_is_rejected(self):
        for value in (None, 0, -1, True, float("nan"),
                      float("inf"), float("-inf"), "invalid"):
            risk = self.make_valid_risk()
            risk["risk_distance"] = value
            with self.subTest(value=value):
                self.assertFalse(self.validate(risk))

    def test_risk_distance_must_match_actual_stop_distance(self):
        risk = self.make_valid_risk()
        risk["risk_distance"] = 3.0
        self.assertFalse(self.validate(risk))

    def test_small_rounding_difference_is_accepted(self):
        risk = self.make_valid_risk()
        risk["stop_loss"] = 98.1
        risk["risk_distance"] = 2.05
        self.assertTrue(self.validate(risk))

    def test_invalid_price_precision_is_rejected(self):
        for precision in (None, -1, 11, True, 4.0, "4"):
            risk = self.make_valid_risk()
            risk["price_precision"] = precision
            with self.subTest(precision=precision):
                self.assertFalse(self.validate(risk))


if __name__ == "__main__":
    unittest.main()
