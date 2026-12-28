import copy
import unittest

from instrument_review_diagnostics import audit_instrument_consistency


class InstrumentReviewDiagnosticsTests(unittest.TestCase):
    def setUp(self):
        self.current = {
            "BTC/USD": {
                "data_source": "TOOBIT_PERPETUAL",
                "contract_symbol": "BTC-SWAP-USDT",
                "instrument_type": "USDT_PERPETUAL",
                "contract_multiplier": 0.001,
            },
            "XAU/USD": {
                "data_source": "TOOBIT_PERPETUAL",
                "contract_symbol": "XAU-SWAP-USDT",
                "instrument_type": "USDT_PERPETUAL",
                "contract_multiplier": 0.001,
            },
        }

    @staticmethod
    def record(
        status="OPEN",
        evaluation_status="PENDING",
        source="TOOBIT_PERPETUAL",
        symbol="BTC-SWAP-USDT",
        instrument_type="USDT_PERPETUAL",
        multiplier=0.001,
        **overrides,
    ):
        context = {
            "data_source": source,
            "contract_symbol": symbol,
            "instrument_type": instrument_type,
            "contract_multiplier": multiplier,
        }
        position = {
            "symbol": symbol,
            "instrument_type": instrument_type,
            "quantity_unit": "CONTRACTS",
            "sizing_mode": "PAPER_ONLY_EXCHANGE_RULES",
            "contract_multiplier": multiplier,
            "risk_budget": 10.0,
        }
        context.update(overrides.pop("context_overrides", {}))
        position.update(overrides.pop("position_overrides", {}))
        return {
            "id": 17,
            "market": "BTC/USD",
            "status": status,
            "evaluation_status": evaluation_status,
            "market_context": context,
            "position_size": position,
        }

    def test_matching_open_perpetual_is_not_flagged(self):
        result = audit_instrument_consistency([self.record()], self.current)
        self.assertEqual(result["finding_count"], 0)
        self.assertTrue(result["read_only"])
        self.assertFalse(result["risk_reservations_released"])
        self.assertFalse(result["quarantined_positions_reopened"])

    def test_legacy_spot_record_reports_field_level_reasons(self):
        record = self.record(
            status="REVIEW_REQUIRED",
            evaluation_status="INSTRUMENT_SOURCE_MISMATCH",
            source="TOOBIT_SPOT",
            symbol="BTCUSDT",
            instrument_type="SPOT",
            multiplier=1.0,
            position_overrides={
                "quantity_unit": "BASE_ASSET",
                "sizing_mode": "LEGACY",
            },
        )
        before = copy.deepcopy(record)
        result = audit_instrument_consistency([record], self.current)
        self.assertEqual(record, before)
        finding = result["findings"][0]
        self.assertEqual(finding["risk_reserved"], 10.0)
        self.assertEqual(
            finding["historical_entry_metadata"],
            "INCOMPLETE_OR_MISMATCHED",
        )
        self.assertEqual(
            finding["historical_entry_metadata_details"]["data_source"],
            "TOOBIT_SPOT",
        )
        self.assertEqual(
            finding["historical_entry_metadata_details"]["contract_symbol"],
            "BTCUSDT",
        )
        self.assertEqual(
            finding["historical_entry_metadata_details"]["position_symbol"],
            "BTCUSDT",
        )
        self.assertEqual(
            finding["current_contract_details"]["contract_symbol"],
            "BTC-SWAP-USDT",
        )
        for reason in (
            "ENTRY_SOURCE_MISMATCH",
            "ENTRY_SYMBOL_MISMATCH",
            "ENTRY_POSITION_SYMBOL_MISMATCH",
            "ENTRY_CONTEXT_INSTRUMENT_TYPE_MISMATCH",
            "ENTRY_INSTRUMENT_TYPE_MISMATCH",
            "ENTRY_QUANTITY_UNIT_MISMATCH",
            "ENTRY_SIZING_MODE_MISMATCH",
        ):
            self.assertIn(reason, finding["reasons"])
        self.assertFalse(result["risk_reservations_released"])

    def test_missing_entry_metadata_is_reported_without_releasing_risk(self):
        record = self.record(
            status="REVIEW_REQUIRED",
            evaluation_status="INSTRUMENT_SOURCE_MISMATCH",
            source=None,
            symbol=None,
            instrument_type=None,
            multiplier=None,
            context_overrides={"contract_multiplier": None},
            position_overrides={
                "symbol": None,
                "quantity_unit": None,
                "sizing_mode": None,
            },
        )
        result = audit_instrument_consistency([record], self.current)
        reasons = result["findings"][0]["reasons"]
        for reason in (
            "ENTRY_SOURCE_MISSING",
            "ENTRY_SYMBOL_UNVERIFIABLE",
            "ENTRY_POSITION_SYMBOL_MISMATCH",
            "ENTRY_CONTEXT_INSTRUMENT_TYPE_MISMATCH",
            "ENTRY_INSTRUMENT_TYPE_MISMATCH",
            "ENTRY_QUANTITY_UNIT_MISMATCH",
            "ENTRY_SIZING_MODE_MISMATCH",
            "ENTRY_CONTEXT_CONTRACT_MULTIPLIER_INVALID",
            "ENTRY_CONTRACT_MULTIPLIER_INVALID",
        ):
            self.assertIn(reason, reasons)
        self.assertEqual(record["status"], "REVIEW_REQUIRED")
        self.assertEqual(record["position_size"]["risk_budget"], 10.0)

    def test_entry_context_and_position_multipliers_must_match(self):
        record = self.record(
            status="REVIEW_REQUIRED",
            evaluation_status="INSTRUMENT_SOURCE_MISMATCH",
            context_overrides={"contract_multiplier": 0.01},
        )
        result = audit_instrument_consistency([record], self.current)
        self.assertIn(
            "ENTRY_CONTEXT_POSITION_MULTIPLIER_MISMATCH",
            result["findings"][0]["reasons"],
        )

    def test_position_contract_symbol_must_match_exact_market(self):
        record = self.record(
            status="REVIEW_REQUIRED",
            evaluation_status="INSTRUMENT_SOURCE_MISMATCH",
            position_overrides={"symbol": "BTCUSDT"},
        )
        result = audit_instrument_consistency([record], self.current)
        self.assertIn(
            "ENTRY_POSITION_SYMBOL_MISMATCH",
            result["findings"][0]["reasons"],
        )

    def test_invalid_current_contract_context_is_distinguished(self):
        bad_context = {
            "BTC/USD": {
                "data_source": "TOOBIT_SPOT",
                "contract_symbol": "BTCUSDT",
                "instrument_type": "SPOT",
                "contract_multiplier": None,
            }
        }
        result = audit_instrument_consistency([self.record()], bad_context)
        reasons = result["findings"][0]["reasons"]
        self.assertIn("CURRENT_SOURCE_MISMATCH", reasons)
        self.assertIn("CURRENT_SYMBOL_MISMATCH", reasons)
        self.assertIn("CURRENT_INSTRUMENT_TYPE_MISMATCH", reasons)
        self.assertIn("CURRENT_CONTRACT_MULTIPLIER_INVALID", reasons)

    def test_changed_current_multiplier_is_comparison_not_historical_proof(self):
        changed = copy.deepcopy(self.current)
        changed["BTC/USD"]["contract_multiplier"] = 0.01
        record = self.record()
        result = audit_instrument_consistency([record], changed)
        finding = result["findings"][0]
        self.assertEqual(
            finding["historical_entry_metadata"],
            "INTERNALLY_CONSISTENT",
        )
        self.assertIn("CONTRACT_MULTIPLIER_CHANGED", finding["reasons"])
        self.assertEqual(
            finding["current_contract_comparison"],
            "MISMATCH_OR_UNAVAILABLE",
        )

    def test_quarantined_record_stays_manual_even_if_metadata_now_matches(self):
        record = self.record(
            status="REVIEW_REQUIRED",
            evaluation_status="INSTRUMENT_SOURCE_MISMATCH",
        )
        result = audit_instrument_consistency([record], self.current)
        finding = result["findings"][0]
        self.assertEqual(
            finding["historical_entry_metadata"],
            "INTERNALLY_CONSISTENT",
        )
        self.assertIn(
            "QUARANTINED_RECORD_REQUIRES_MANUAL_REVIEW",
            finding["reasons"],
        )
        self.assertEqual(record["status"], "REVIEW_REQUIRED")

    def test_unrelated_markets_and_non_instrument_reviews_are_ignored(self):
        unrelated = self.record()
        unrelated["market"] = "ETH/USD"
        ambiguous = self.record(
            status="REVIEW_REQUIRED",
            evaluation_status="AMBIGUOUS_SAME_CANDLE",
        )
        result = audit_instrument_consistency(
            [unrelated, ambiguous], self.current
        )
        self.assertEqual(result["finding_count"], 0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
