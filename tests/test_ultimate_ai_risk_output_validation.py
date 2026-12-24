import unittest

from ultimate_ai import UltimateAI


class TestUltimateAIRiskOutputValidation(unittest.TestCase):

    def make_valid_risk(self, direction="LONG"):
        if direction == "LONG":
            return {
                "mode": "PAPER_ONLY",
                "direction": "LONG",
                "entry": 100.0,
                "stop_loss": 98.0,
                "take_profits": [
                    102.0,
                    104.0,
                    106.0,
                ],
                "risk_distance": 2.0,
            }

        return {
            "mode": "PAPER_ONLY",
            "direction": "SHORT",
            "entry": 100.0,
            "stop_loss": 102.0,
            "take_profits": [
                98.0,
                96.0,
                94.0,
            ],
            "risk_distance": 2.0,
        }

    def validate(self, risk, direction="LONG", tick_size=0.1):
        return UltimateAI.validate_risk_output(
            risk,
            direction,
            tick_size,
        )

    def test_valid_long_output_is_accepted(self):
        risk = self.make_valid_risk("LONG")

        self.assertTrue(
            self.validate(risk, "LONG")
        )

    def test_valid_short_output_is_accepted(self):
        risk = self.make_valid_risk("SHORT")

        self.assertTrue(
            self.validate(risk, "SHORT")
        )

    def test_non_dictionary_output_is_rejected(self):
        for risk in (None, [], "invalid", 123):
            with self.subTest(risk=risk):
                self.assertFalse(
                    self.validate(risk)
                )

    def test_wrong_mode_is_rejected(self):
        risk = self.make_valid_risk()
        risk["mode"] = "LIVE"

        self.assertFalse(self.validate(risk))

    def test_missing_mode_is_rejected(self):
        risk = self.make_valid_risk()
        risk.pop("mode")

        self.assertFalse(self.validate(risk))

    def test_direction_mismatch_is_rejected(self):
        risk = self.make_valid_risk("LONG")

        self.assertFalse(
            self.validate(risk, "SHORT")
        )

    def test_invalid_direction_is_rejected(self):
        risk = self.make_valid_risk()

        for direction in ("BUY", "SELL", None, ""):
            with self.subTest(direction=direction):
                self.assertFalse(
                    self.validate(risk, direction)
                )

    def test_invalid_tick_sizes_are_rejected(self):
        risk = self.make_valid_risk()

        invalid_values = (
            None,
            0,
            -0.1,
            float("inf"),
            float("-inf"),
            float("nan"),
            True,
            "invalid",
        )

        for tick_size in invalid_values:
            with self.subTest(tick_size=tick_size):
                self.assertFalse(
                    self.validate(
                        risk,
                        "LONG",
                        tick_size,
                    )
                )

    def test_missing_price_fields_are_rejected(self):
        fields = (
            "entry",
            "stop_loss",
            "take_profits",
        )

        for field in fields:
            risk = self.make_valid_risk()
            risk.pop(field)

            with self.subTest(field=field):
                self.assertFalse(self.validate(risk))

    def test_invalid_entry_and_stop_are_rejected(self):
        invalid_values = (
            None,
            0,
            -1,
            True,
            float("nan"),
            float("inf"),
            float("-inf"),
            "invalid",
        )

        for field in ("entry", "stop_loss"):
            for value in invalid_values:
                risk = self.make_valid_risk()
                risk[field] = value

                with self.subTest(field=field, value=value):
                    self.assertFalse(self.validate(risk))

    def test_take_profits_must_contain_exactly_three_values(self):
        invalid_targets = (
            None,
            [],
            [102.0],
            [102.0, 104.0],
            [102.0, 104.0, 106.0, 108.0],
            "102,104,106",
        )

        for targets in invalid_targets:
            risk = self.make_valid_risk()
            risk["take_profits"] = targets

            with self.subTest(targets=targets):
                self.assertFalse(self.validate(risk))

    def test_invalid_take_profit_values_are_rejected(self):
        invalid_values = (
            None,
            0,
            -1,
            True,
            float("nan"),
            float("inf"),
            float("-inf"),
            "invalid",
        )

        for value in invalid_values:
            risk = self.make_valid_risk()
            risk["take_profits"][1] = value

            with self.subTest(value=value):
                self.assertFalse(self.validate(risk))

    def test_long_stop_must_be_below_entry(self):
        invalid_stops = (
            100.0,
            101.0,
            0,
            -1,
        )

        for stop in invalid_stops:
            risk = self.make_valid_risk("LONG")
            risk["stop_loss"] = stop

            with self.subTest(stop=stop):
                self.assertFalse(
                    self.validate(risk, "LONG")
                )

    def test_short_stop_must_be_above_entry(self):
        invalid_stops = (
            100.0,
            99.0,
            0,
            -1,
        )

        for stop in invalid_stops:
            risk = self.make_valid_risk("SHORT")
            risk["stop_loss"] = stop

            with self.subTest(stop=stop):
                self.assertFalse(
                    self.validate(risk, "SHORT")
                )

    def test_long_targets_must_be_strictly_ascending(self):
        invalid_targets = (
            [102.0, 102.0, 106.0],
            [104.0, 102.0, 106.0],
            [102.0, 106.0, 104.0],
            [99.0, 104.0, 106.0],
        )

        for targets in invalid_targets:
            risk = self.make_valid_risk("LONG")
            risk["take_profits"] = targets

            with self.subTest(targets=targets):
                self.assertFalse(
                    self.validate(risk, "LONG")
                )

    def test_short_targets_must_be_strictly_descending(self):
        invalid_targets = (
            [98.0, 98.0, 94.0],
            [96.0, 98.0, 94.0],
            [98.0, 94.0, 96.0],
            [101.0, 96.0, 94.0],
        )

        for targets in invalid_targets:
            risk = self.make_valid_risk("SHORT")
            risk["take_profits"] = targets

            with self.subTest(targets=targets):
                self.assertFalse(
                    self.validate(risk, "SHORT")
                )

    def test_missing_risk_distance_is_rejected(self):
        risk = self.make_valid_risk()
        risk.pop("risk_distance")

        self.assertFalse(self.validate(risk))

    def test_invalid_risk_distance_is_rejected(self):
        invalid_values = (
            None,
            0,
            -1,
            True,
            float("nan"),
            float("inf"),
            float("-inf"),
            "invalid",
        )

        for value in invalid_values:
            risk = self.make_valid_risk()
            risk["risk_distance"] = value

            with self.subTest(value=value):
                self.assertFalse(self.validate(risk))


if __name__ == "__main__":
    unittest.main()
