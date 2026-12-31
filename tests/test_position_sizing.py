import unittest

from position_sizing import calculate_position_size, parse_market_rules, split_position_into_thirds


class PositionSizingTests(unittest.TestCase):
    def setUp(self):
        self.info = {
            "symbols": [{
                "symbol": "BTCUSDT", "status": "TRADING",
                "filters": [
                    {"filterType": "PRICE_FILTER", "tickSize": "0.01"},
                    {"filterType": "LOT_SIZE", "minQty": "0.0001", "maxQty": "10", "stepSize": "0.0001"},
                ],
            }],
            "contracts": [{
                "symbol": "XAU-SWAP-USDT", "status": "TRADING",
                "contractMultiplier": "0.01", "minTradePrecision": "0.1",
                "filters": [
                    {"filterType": "PRICE_FILTER", "tickSize": "0.01"},
                    {"filterType": "LOT_SIZE", "minQty": "0.01", "maxQty": "1000", "stepSize": "0.01"},
                ],
            }],
        }
        self.xau_config = {"symbol": "XAU-SWAP-USDT", "source": "TOOBIT_PERPETUAL"}
        self.cost_model = {"fee_rate": 0.001, "slippage_bps": 2.0, "source": "TEST_EXPLICIT"}

    def test_parse_perpetual_contract_rules(self):
        rules = parse_market_rules(self.info, "XAU/USD", self.xau_config)
        self.assertEqual(rules["contract_multiplier"], "0.01")
        self.assertEqual(rules["min_trade_precision"], "0.1")
        self.assertEqual(rules["quantity_unit"], "CONTRACTS")
        self.assertEqual(rules["instrument_type"], "USDT_PERPETUAL")

    def test_precision_digit_count_is_normalized_to_a_decimal_quantum(self):
        info = {
            "contracts": [dict(self.info["contracts"][0], minTradePrecision="8")]
        }
        rules = parse_market_rules(info, "XAU/USD", self.xau_config)
        self.assertEqual(rules["min_trade_precision"], "1E-8")
        self.assertEqual(rules["quantity_precision"], 8)

    def test_invalid_non_power_of_ten_precision_is_rejected(self):
        for precision in ("0", "-1", "1.5", "2.5", "19", True):
            with self.subTest(precision=precision):
                info = {
                    "contracts": [dict(self.info["contracts"][0], minTradePrecision=precision)]
                }
                with self.assertRaisesRegex(ValueError, "baseAssetPrecision"):
                    parse_market_rules(info, "XAU/USD", self.xau_config)

    def test_position_sizing_requires_direction_and_directional_stop_side(self):
        rules = parse_market_rules(self.info, "XAU/USD", self.xau_config)
        with self.assertRaisesRegex(ValueError, "position direction"):
            calculate_position_size(
                {"entry": 2000, "stop_loss": 1990, "risk_amount": 10},
                rules, self.cost_model,
            )
        with self.assertRaisesRegex(ValueError, "LONG stop loss"):
            calculate_position_size(
                {"direction": "LONG", "entry": 2000, "stop_loss": 2010, "risk_amount": 10},
                rules, self.cost_model,
            )
        with self.assertRaisesRegex(ValueError, "SHORT stop loss"):
            calculate_position_size(
                {"direction": "SHORT", "entry": 2000, "stop_loss": 1990, "risk_amount": 10},
                rules, self.cost_model,
            )

    def test_short_position_sizing_respects_all_in_risk_budget(self):
        rules = parse_market_rules(self.info, "XAU/USD", self.xau_config)
        result = calculate_position_size(
            {"direction": "SHORT", "entry": 2000, "stop_loss": 2010, "risk_amount": 10},
            rules, self.cost_model,
        )
        self.assertLessEqual(result["estimated_total_stop_risk_usdt"], 10)
        self.assertLessEqual(result["risk_utilization_percent"], 100)
        self.assertEqual(result["symbol"], "XAU-SWAP-USDT")

    def test_spot_source_is_rejected_before_metadata_lookup(self):
        with self.assertRaisesRegex(ValueError, "only the exact Toobit USDT perpetual"):
            parse_market_rules(self.info, "BTC/USD", {
                "symbol": "BTCUSDT", "source": "TOOBIT_SPOT",
            })

    def test_wrong_perpetual_symbol_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "only the exact Toobit USDT perpetual"):
            parse_market_rules(self.info, "BTC/USD", {
                "symbol": "BTCUSDT", "source": "TOOBIT_PERPETUAL",
            })

    def test_perpetual_size_converts_contract_multiplier(self):
        rules = parse_market_rules(self.info, "XAU/USD", self.xau_config)
        result = calculate_position_size(
            {"direction": "LONG", "entry": 2000, "stop_loss": 1990, "risk_amount": 10}, rules, self.cost_model,
        )
        self.assertEqual(result["quantity"], 67.0)
        self.assertEqual(result["underlying_quantity"], 0.67)
        self.assertLessEqual(result["estimated_total_stop_risk_usdt"], 10)
        self.assertGreater(result["estimated_round_trip_cost_usdt"], 0)
        self.assertEqual(result["quantity_unit"], "CONTRACTS")

    def test_position_size_exposes_lot_valid_partial_exit_metadata(self):
        rules = parse_market_rules(self.info, "XAU/USD", self.xau_config)
        result = calculate_position_size(
            {"direction": "LONG", "entry": 2000, "stop_loss": 1990, "risk_amount": 10},
            rules, self.cost_model,
        )
        legs = split_position_into_thirds(result)
        self.assertEqual(result["contract_quantity_step"], 1.0)
        self.assertEqual(result["underlying_step_size"], 0.01)
        self.assertEqual(result["min_underlying_quantity"], 0.01)
        self.assertEqual(legs, [0.22, 0.22, 0.23])
        self.assertAlmostEqual(sum(legs), result["underlying_quantity"])

    def test_partial_exit_split_rejects_missing_or_inconsistent_metadata(self):
        self.assertIsNone(split_position_into_thirds({"underlying_quantity": 1.0}))
        invalid = {
            "quantity": 3.0, "contract_multiplier": 0.01,
            "contract_quantity_step": 1.0, "underlying_step_size": 0.01,
            "min_underlying_quantity": 0.01, "underlying_quantity": 0.04,
        }
        self.assertIsNone(split_position_into_thirds(invalid))

    def test_partial_exit_split_rejects_each_missing_lot_rule(self):
        valid = {
            "quantity": 10.0, "contract_multiplier": 0.01,
            "contract_quantity_step": 1.0, "underlying_step_size": 0.01,
            "min_underlying_quantity": 0.01, "underlying_quantity": 0.1,
        }
        for key in ("contract_quantity_step", "underlying_step_size", "min_underlying_quantity"):
            with self.subTest(missing=key):
                incomplete = dict(valid)
                del incomplete[key]
                self.assertIsNone(split_position_into_thirds(incomplete))

    def test_partial_exit_split_rejects_off_step_and_below_minimum_legs(self):
        valid = {
            "quantity": 10.0, "contract_multiplier": 0.01,
            "contract_quantity_step": 1.0, "underlying_step_size": 0.01,
            "min_underlying_quantity": 0.01, "underlying_quantity": 0.1,
        }
        off_step = dict(valid, underlying_step_size=0.03)
        self.assertIsNone(split_position_into_thirds(off_step))

        below_minimum = dict(valid, min_underlying_quantity=0.04)
        self.assertIsNone(split_position_into_thirds(below_minimum))

    def test_partial_exit_split_rejects_non_integral_contract_steps(self):
        invalid = {
            "quantity": 10.5, "contract_multiplier": 0.01,
            "contract_quantity_step": 1.0, "underlying_step_size": 0.01,
            "min_underlying_quantity": 0.01, "underlying_quantity": 0.105,
        }
        self.assertIsNone(split_position_into_thirds(invalid))

    def test_position_sizing_rejects_when_three_exit_legs_cannot_meet_minimum(self):
        rules = parse_market_rules(self.info, "XAU/USD", self.xau_config)
        with self.assertRaisesRegex(
            ValueError, "three individually lot-valid PAPER exits"
        ):
            calculate_position_size(
                {"direction": "LONG", "entry": 2000, "stop_loss": 1990, "risk_amount": 0.2},
                rules, self.cost_model,
            )

    def test_perpetual_minimum_quantity_is_checked_in_underlying_units(self):
        rules = parse_market_rules(self.info, "XAU/USD", self.xau_config)
        rules["min_qty"] = "0.001"
        rules["step_size"] = "0.001"
        rules["underlying_step_size"] = "0.001"
        result = calculate_position_size(
            {"direction": "LONG", "entry": 2000, "stop_loss": 1990, "risk_amount": 0.05}, rules, self.cost_model,
        )
        self.assertEqual(result["quantity"], 0.3)
        self.assertEqual(result["underlying_quantity"], 0.003)

    def test_perpetual_max_quantity_is_capped_in_underlying_units(self):
        rules = parse_market_rules(self.info, "XAU/USD", self.xau_config)
        result = calculate_position_size(
            {"direction": "LONG", "entry": 2000, "stop_loss": 1990, "risk_amount": 20000}, rules, self.cost_model,
        )
        self.assertEqual(result["quantity"], 100000.0)
        self.assertEqual(result["underlying_quantity"], 1000.0)
        self.assertLessEqual(result["underlying_quantity"], float(rules["max_qty"]))
        self.assertLessEqual(result["estimated_total_stop_risk_usdt"], result["risk_budget"])

    def test_rejects_spot_rules_even_if_they_look_well_formed(self):
        spot_rules = {
            "market": "BTC/USD", "symbol": "BTCUSDT",
            "instrument_type": "SPOT", "quantity_unit": "BASE_ASSET",
            "lot_size_unit": "BASE_ASSET", "contract_multiplier": "1",
            "min_qty": "0.0001", "max_qty": "10",
            "underlying_step_size": "0.0001",
        }
        with self.assertRaisesRegex(ValueError, "Only exact Toobit USDT_PERPETUAL"):
            calculate_position_size(
                {"direction": "LONG", "entry": 50000, "stop_loss": 49000, "risk_amount": 10},
                spot_rules,
            )

    def test_rejects_missing_or_ambiguous_perpetual_symbol(self):
        info = {**self.info, "contracts": []}
        with self.assertRaisesRegex(ValueError, "missing or ambiguous"):
            parse_market_rules(info, "XAU/USD", self.xau_config)

    def test_rejects_inactive_perpetual_symbol(self):
        info = dict(self.info)
        info["contracts"] = [dict(self.info["contracts"][0], status="OFFLINE")]
        with self.assertRaisesRegex(ValueError, "not trading"):
            parse_market_rules(info, "XAU/USD", self.xau_config)

    def test_cost_model_is_required_and_invalid_costs_are_rejected(self):
        rules = parse_market_rules(self.info, "XAU/USD", self.xau_config)
        risk = {"direction": "LONG", "entry": 2000, "stop_loss": 1990, "risk_amount": 10}
        with self.assertRaisesRegex(ValueError, "cost model is required"):
            calculate_position_size(risk, rules)
        with self.assertRaisesRegex(ValueError, "slippage_bps"):
            calculate_position_size(risk, rules, {"fee_rate": 0.001, "slippage_bps": "bad"})

    def test_rejects_invalid_risk_budget(self):
        rules = parse_market_rules(self.info, "XAU/USD", self.xau_config)
        with self.assertRaises(ValueError):
            calculate_position_size(
                {"direction": "LONG", "entry": 50000, "stop_loss": 50000, "risk_amount": 10},
                rules,
            )


if __name__ == "__main__":
    unittest.main(verbosity=2)
