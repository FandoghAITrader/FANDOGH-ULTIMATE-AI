import os
import tempfile
import unittest

from performance_engine import PerformanceEngine


class ProductionInstrumentRegistrationGateTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.engine = PerformanceEngine(
            filename=os.path.join(self.temp_dir.name, "performance.json")
        )

    def tearDown(self):
        self.temp_dir.cleanup()

    @staticmethod
    def position(**overrides):
        value = {
            "quantity": 10.0,
            "quantity_unit": "CONTRACTS",
            "underlying_quantity": 0.01,
            "contract_multiplier": 0.001,
            "estimated_stop_loss": 10.0,
            "risk_budget": 10.0,
            "symbol": "BTC-SWAP-USDT",
            "instrument_type": "USDT_PERPETUAL",
            "sizing_mode": "PAPER_ONLY_EXCHANGE_RULES",
        }
        value.update(overrides)
        return value

    @staticmethod
    def context(**overrides):
        value = {
            "data_source": "TOOBIT_PERPETUAL",
            "contract_symbol": "BTC-SWAP-USDT",
            "instrument_type": "USDT_PERPETUAL",
            "contract_multiplier": 0.001,
        }
        value.update(overrides)
        return value

    def report(self, position=None, context=None, market="BTC/USD"):
        return {
            "market": market,
            "signal": "LONG",
            "strategy": "TEST",
            "risk": {
                "entry": 50000.0,
                "stop_loss": 49000.0,
                "take_profits": [51000.0, 52000.0, 53000.0],
                "position_size": position or self.position(),
            },
            "market_context": context or self.context(),
            "enforce_market_uniqueness": True,
        }

    def test_valid_verified_perpetual_metadata_is_accepted(self):
        signal_id = self.engine.register_signal(self.report())
        self.assertEqual(signal_id, 1)
        self.assertEqual(self.engine.records[0]["status"], "OPEN")
        self.assertEqual(
            self.engine.records[0]["position_size"]["symbol"],
            "BTC-SWAP-USDT",
        )

    def test_missing_market_context_is_rejected(self):
        self.assertIsNone(
            self.engine.register_signal(self.report(context=None) | {"market_context": None})
        )
        self.assertEqual(self.engine.records, [])

    def test_spot_source_or_contract_is_rejected(self):
        bad_context = self.context(
            data_source="TOOBIT_SPOT",
            contract_symbol="BTCUSDT",
            instrument_type="SPOT",
        )
        bad_position = self.position(
            symbol="BTCUSDT",
            instrument_type="SPOT",
            quantity_unit="BASE_ASSET",
            sizing_mode="LEGACY",
            contract_multiplier=1.0,
        )
        self.assertIsNone(
            self.engine.register_signal(
                self.report(position=bad_position, context=bad_context)
            )
        )
        self.assertEqual(self.engine.records, [])

    def test_context_and_position_multiplier_must_match(self):
        self.assertIsNone(
            self.engine.register_signal(
                self.report(context=self.context(contract_multiplier=0.01))
            )
        )
        self.assertEqual(self.engine.records, [])

    def test_position_symbol_must_match_exact_market_contract(self):
        self.assertIsNone(
            self.engine.register_signal(
                self.report(position=self.position(symbol="BTCUSDT"))
            )
        )
        self.assertEqual(self.engine.records, [])

    def test_market_and_contract_mapping_must_match(self):
        xau_context = self.context(
            contract_symbol="XAU-SWAP-USDT"
        )
        xau_position = self.position(symbol="XAU-SWAP-USDT")
        self.assertIsNone(
            self.engine.register_signal(
                self.report(
                    position=xau_position,
                    context=xau_context,
                    market="XAU/USD",
                )
            )
        )
        self.assertEqual(self.engine.records, [])

    def test_generic_legacy_registration_remains_compatible(self):
        legacy = {
            "market": "BTC/USD",
            "signal": "LONG",
            "risk": {
                "entry": 100.0,
                "stop_loss": 95.0,
                "take_profits": [105.0, 110.0, 115.0],
            },
        }
        self.assertEqual(self.engine.register_signal(legacy), 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
