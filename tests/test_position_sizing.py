import unittest

from position_sizing import (
    calculate_position_size, parse_market_rules, split_position_into_thirds,
)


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

    def test_parse_perpetual_contract_rules(self):
        rules = parse_market_rules(self.info, "XAU/USD", self.xau_config)
        self.assertEqual(rules["contract_multiplier"], "0.01")
        self.assertEqual(rules["min_trade_precision"], "0.1")
        self.assertEqual(rules["quantity_unit"], "CONTRACTS")
        self.assertEqual(rules["instrument_type"], "USDT_PERPETUAL")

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
            {"entry": 2000, "stop_loss": 1990, "risk_amount": 10}, rules,
        )
        self.assertEqual(result["quantity"], 100.0)
        self.assertEqual(result["underlying_quantity"], 1.0)
        self.assertLessEqual(result["estimated_stop_loss"], 10)
        self.assertEqual(result["quantity_unit"], "CONTRACTS")
        self.assertEqual(result["contract_quantity_step"], 1.0)
        self.assertEqual(result["underlying_step_size"], 0.01)
        self.assertEqual(
            split_position_into_thirds(result),
            [0.33, 0.33, 0.34],
        )

    def test_three_leg_split_withholds_when_each_exit_cannot_meet_minimum(self):
        rules = parse_market_rules(self.info, "XAU/USD", self.xau_config)
        result = calculate_position_size(
            {"entry": 2000, "stop_loss": 1990, "risk_amount": 0.2}, rules,
        )
        self.assertEqual(result["quantity"], 2.0)
        self.assertIsNone(split_position_into_thirds(result))

    def test_perpetual_minimum_quantity_is_checked_in_underlying_units(self):
        rules = parse_market_rules(self.info, "XAU/USD", self.xau_config)
        rules["min_qty"] = "0.001"
        rules["step_size"] = "0.001"
        rules["underlying_step_size"] = "0.001"
        result = calculate_position_size(
            {"entry": 2000, "stop_loss": 1990, "risk_amount": 0.05}, rules,
        )
        self.assertEqual(result["quantity"], 0.5)
        self.assertEqual(result["underlying_quantity"], 0.005)

    def test_perpetual_max_quantity_is_capped_in_underlying_units(self):
        rules = parse_market_rules(self.info, "XAU/USD", self.xau_config)
        result = calculate_position_size(
            {"entry": 2000, "stop_loss": 1990, "risk_amount": 20000}, rules,
        )
        self.assertEqual(result["quantity"], 100000.0)
        self.assertEqual(result["underlying_quantity"], 1000.0)
        self.assertLessEqual(result["underlying_quantity"], float(rules["max_qty"]))
        self.assertLessEqual(result["estimated_stop_loss"], result["risk_budget"])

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
                {"entry": 50000, "stop_loss": 49000, "risk_amount": 10},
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

    def test_rejects_invalid_risk_budget(self):
        rules = parse_market_rules(self.info, "XAU/USD", self.xau_config)
        with self.assertRaises(ValueError):
            calculate_position_size(
                {"entry": 50000, "stop_loss": 50000, "risk_amount": 10},
                rules,
            )


if __name__ == "__main__":
    unittest.main(verbosity=2)
