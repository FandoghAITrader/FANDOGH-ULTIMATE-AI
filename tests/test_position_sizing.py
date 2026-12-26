import unittest

from position_sizing import calculate_position_size, parse_market_rules


class PositionSizingTests(unittest.TestCase):
    def setUp(self):
        self.info = {
            "symbols": [{
                "symbol": "BTCUSDT",
                "status": "TRADING",
                "baseAssetPrecision": "8",
                "filters": [
                    {"filterType": "PRICE_FILTER", "tickSize": "0.01"},
                    {"filterType": "LOT_SIZE", "minQty": "0.0001", "maxQty": "10", "stepSize": "0.0001"},
                    {"filterType": "MIN_NOTIONAL", "minNotional": "5"},
                    {"filterType": "TRADE_AMOUNT", "minAmount": "10", "maxAmount": "1000000"},
                ],
            }],
            "contracts": [{
                "symbol": "XAU-SWAP-USDT",
                "status": "TRADING",
                "contractMultiplier": "0.01",
                "minTradePrecision": "0.1",
                "filters": [
                    {"filterType": "PRICE_FILTER", "tickSize": "0.01"},
                    {"filterType": "LOT_SIZE", "minQty": "0.01", "maxQty": "1000", "stepSize": "0.01"},
                    {"filterType": "MIN_NOTIONAL", "minNotional": "0"},
                ],
            }],
        }

    def test_parse_spot_rules(self):
        rules = parse_market_rules(
            self.info, "BTC/USD",
            {"symbol": "BTCUSDT", "source": "TOOBIT_SPOT"},
        )
        self.assertEqual(rules["instrument_type"], "SPOT")
        self.assertEqual(rules["quantity_unit"], "BASE_ASSET")
        self.assertEqual(rules["step_size"], "0.0001")
        self.assertEqual(rules["quantity_precision"], 8)

    def test_parse_spot_rules_accepts_documented_decimal_precision_quantum(self):
        info = {
            **self.info,
            "symbols": [
                dict(self.info["symbols"][0], baseAssetPrecision="0.0001")
            ],
        }
        rules = parse_market_rules(
            info, "BTC/USD",
            {"symbol": "BTCUSDT", "source": "TOOBIT_SPOT"},
        )
        self.assertEqual(rules["quantity_precision"], 4)

    def test_parse_spot_rules_accepts_decimal_precision_with_trailing_zeroes(self):
        info = {
            **self.info,
            "symbols": [
                dict(self.info["symbols"][0], baseAssetPrecision="0.00100")
            ],
        }
        rules = parse_market_rules(
            info, "BTC/USD",
            {"symbol": "BTCUSDT", "source": "TOOBIT_SPOT"},
        )
        self.assertEqual(rules["quantity_precision"], 3)

    def test_parse_perpetual_contract_rules(self):
        rules = parse_market_rules(
            self.info, "XAU/USD",
            {"symbol": "XAU-SWAP-USDT", "source": "TOOBIT_PERPETUAL"},
        )
        self.assertEqual(rules["contract_multiplier"], "0.01")
        self.assertEqual(rules["min_trade_precision"], "0.1")
        self.assertEqual(rules["quantity_unit"], "CONTRACTS")
        self.assertEqual(rules["lot_size_unit"], "BASE_ASSET")

    def test_spot_size_respects_risk_and_step(self):
        rules = parse_market_rules(
            self.info, "BTC/USD",
            {"symbol": "BTCUSDT", "source": "TOOBIT_SPOT"},
        )
        result = calculate_position_size(
            {"entry": 50000, "stop_loss": 49000, "risk_amount": 10},
            rules,
        )
        self.assertEqual(result["quantity"], 0.01)
        self.assertLessEqual(result["estimated_stop_loss"], 10)
        self.assertEqual(result["quantity_unit"], "BASE_ASSET")

    def test_perpetual_size_converts_contract_multiplier(self):
        rules = parse_market_rules(
            self.info, "XAU/USD",
            {"symbol": "XAU-SWAP-USDT", "source": "TOOBIT_PERPETUAL"},
        )
        result = calculate_position_size(
            {"entry": 2000, "stop_loss": 1990, "risk_amount": 10},
            rules,
        )
        self.assertEqual(result["quantity"], 100.0)
        self.assertEqual(result["underlying_quantity"], 1.0)
        self.assertLessEqual(result["estimated_stop_loss"], 10)
        self.assertEqual(result["quantity_unit"], "CONTRACTS")

    def test_perpetual_minimum_quantity_is_checked_in_underlying_units(self):
        rules = parse_market_rules(
            self.info, "XAU/USD",
            {"symbol": "XAU-SWAP-USDT", "source": "TOOBIT_PERPETUAL"},
        )
        rules["min_qty"] = "0.001"
        rules["step_size"] = "0.001"
        rules["underlying_step_size"] = "0.001"
        result = calculate_position_size(
            {"entry": 2000, "stop_loss": 1990, "risk_amount": 0.05},
            rules,
        )
        self.assertEqual(result["quantity"], 0.5)
        self.assertEqual(result["underlying_quantity"], 0.005)

    def test_perpetual_max_quantity_is_capped_in_underlying_units(self):
        rules = parse_market_rules(
            self.info, "XAU/USD",
            {"symbol": "XAU-SWAP-USDT", "source": "TOOBIT_PERPETUAL"},
        )
        result = calculate_position_size(
            {"entry": 2000, "stop_loss": 1990, "risk_amount": 20000},
            rules,
        )
        self.assertEqual(result["quantity"], 100000.0)
        self.assertEqual(result["underlying_quantity"], 1000.0)
        self.assertLessEqual(result["underlying_quantity"], float(rules["max_qty"]))
        self.assertLessEqual(result["estimated_stop_loss"], result["risk_budget"])

    def test_rejects_missing_or_ambiguous_symbol(self):
        with self.assertRaisesRegex(ValueError, "missing or ambiguous"):
            parse_market_rules(
                self.info, "BTC/USD",
                {"symbol": "NOTBTC", "source": "TOOBIT_SPOT"},
            )

    def test_rejects_inactive_symbol(self):
        info = dict(self.info)
        info["symbols"] = [dict(self.info["symbols"][0], status="OFFLINE")]
        with self.assertRaisesRegex(ValueError, "not trading"):
            parse_market_rules(
                info, "BTC/USD",
                {"symbol": "BTCUSDT", "source": "TOOBIT_SPOT"},
            )

    def test_rejects_position_below_exchange_minimum(self):
        rules = parse_market_rules(
            self.info, "BTC/USD",
            {"symbol": "BTCUSDT", "source": "TOOBIT_SPOT"},
        )
        with self.assertRaisesRegex(ValueError, "below the exchange minimum"):
            calculate_position_size(
                {"entry": 50000, "stop_loss": 49000, "risk_amount": 0.01},
                rules,
            )

    def test_spot_min_trade_amount_is_enforced(self):
        rules = parse_market_rules(
            self.info, "BTC/USD",
            {"symbol": "BTCUSDT", "source": "TOOBIT_SPOT"},
        )
        with self.assertRaisesRegex(ValueError, "below exchange minimum notional"):
            calculate_position_size(
                {"entry": 50000, "stop_loss": 49000, "risk_amount": 0.1},
                rules,
            )

    def test_spot_max_trade_amount_is_enforced(self):
        rules = parse_market_rules(
            self.info, "BTC/USD",
            {"symbol": "BTCUSDT", "source": "TOOBIT_SPOT"},
        )
        rules["max_trade_amount"] = "100"
        with self.assertRaisesRegex(ValueError, "exceeds exchange maximum"):
            calculate_position_size(
                {"entry": 50000, "stop_loss": 49000, "risk_amount": 10},
                rules,
            )

    def test_rejects_invalid_risk_budget(self):
        rules = parse_market_rules(
            self.info, "BTC/USD",
            {"symbol": "BTCUSDT", "source": "TOOBIT_SPOT"},
        )
        with self.assertRaises(ValueError):
            calculate_position_size(
                {"entry": 50000, "stop_loss": 50000, "risk_amount": 10},
                rules,
            )


if __name__ == "__main__":
    unittest.main(verbosity=2)
