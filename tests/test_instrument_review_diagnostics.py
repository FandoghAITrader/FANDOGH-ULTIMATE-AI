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
    ):
        return {
            "id": 17,
            "market": "BTC/USD",
            "status": status,
            "evaluation_status": evaluation_status,
            "market_context": {
                "data_source": source,
                "contract_symbol": symbol,
            },
            "position_size": {
                "instrument_type": instrument_type,
                "contract_multiplier": multiplier,
                "risk_budget": 10.0,
            },
        }

    def test_matching_open_perpetual_is_not_flagged(self):
        result = audit_instrument_consistency(
            [self.record()], self.current
        )
        self.assertEqual(result["finding_count"], 0)
        self.assertTrue(result["read_only"])
        self.assertFalse(result["risk_reservations_released"])

    def test_legacy_spot_record_reports_field_level_reasons(self):
        record = self.record(
            status="REVIEW_REQUIRED",
            evaluation_status="INSTRUMENT_SOURCE_MISMATCH",
            source="TOOBIT_SPOT",
            symbol="BTCUSDT",
            instrument_type="SPOT",
            multiplier=1.0,
        )
        before = copy.deepcopy(record)

        result = audit_instrument_consistency([record], self.current)

        self.assertEqual(record, before)
        self.assertEqual(result["finding_count"], 1)
        finding = result["findings"][0]
        self.assertEqual(finding["risk_reserved"], 10.0)
        self.assertIn("ENTRY_SOURCE_MISMATCH", finding["reasons"])
        self.assertIn("ENTRY_SYMBOL_MISMATCH", finding["reasons"])
        self.assertIn("ENTRY_INSTRUMENT_TYPE_MISMATCH", finding["reasons"])
        self.assertIn("CONTRACT_MULTIPLIER_CHANGED", finding["reasons"])
        self.assertFalse(result["risk_reservations_released"])

    def test_missing_entry_metadata_is_reported_without_releasing_risk(self):
        record = self.record(
            status="REVIEW_REQUIRED",
            evaluation_status="INSTRUMENT_SOURCE_MISMATCH",
            source=None,
            symbol=None,
            instrument_type=None,
            multiplier=None,
        )
        result = audit_instrument_consistency([record], self.current)
        reasons = result["findings"][0]["reasons"]
        self.assertIn("ENTRY_SOURCE_MISSING", reasons)
        self.assertIn("ENTRY_SYMBOL_UNVERIFIABLE", reasons)
        self.assertIn("ENTRY_INSTRUMENT_TYPE_MISMATCH", reasons)
        self.assertIn("ENTRY_CONTRACT_MULTIPLIER_INVALID", reasons)
        self.assertEqual(record["status"], "REVIEW_REQUIRED")
        self.assertEqual(record["position_size"]["risk_budget"], 10.0)

    def test_invalid_current_contract_context_is_distinguished(self):
        record = self.record()
        bad_context = {
            "BTC/USD": {
                "data_source": "TOOBIT_SPOT",
                "contract_symbol": "BTCUSDT",
                "instrument_type": "SPOT",
                "contract_multiplier": None,
            }
        }
        result = audit_instrument_consistency([record], bad_context)
        reasons = result["findings"][0]["reasons"]
        self.assertIn("CURRENT_SOURCE_MISMATCH", reasons)
        self.assertIn("CURRENT_SYMBOL_MISMATCH", reasons)
        self.assertIn("CURRENT_INSTRUMENT_TYPE_MISMATCH", reasons)
        self.assertIn("CURRENT_CONTRACT_MULTIPLIER_INVALID", reasons)

    def test_quarantined_record_stays_manual_even_if_metadata_now_matches(self):
        record = self.record(
            status="REVIEW_REQUIRED",
            evaluation_status="INSTRUMENT_SOURCE_MISMATCH",
        )
        result = audit_instrument_consistency([record], self.current)
        self.assertEqual(
            result["findings"][0]["reasons"],
            ["QUARANTINED_RECORD_REQUIRES_MANUAL_REVIEW"],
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
