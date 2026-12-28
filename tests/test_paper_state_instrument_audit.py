import copy
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".github", "scripts"))
from paper_state_instrument_audit import audit_records, build_current_contexts


class PaperStateInstrumentAuditTests(unittest.TestCase):
    def setUp(self):
        self.rules = {
            "BTC/USD": {"symbol": "BTC-SWAP-USDT", "instrument_type": "USDT_PERPETUAL", "contract_multiplier": "0.001"},
            "XAU/USD": {"symbol": "XAU-SWAP-USDT", "instrument_type": "USDT_PERPETUAL", "contract_multiplier": "0.001"},
        }

    def test_builds_current_context_from_exact_toobit_rules(self):
        calls = []
        def fetch(market, force_refresh=False):
            calls.append((market, force_refresh))
            return self.rules[market]
        contexts, errors = build_current_contexts(fetch)
        self.assertEqual(calls, [("BTC/USD", True), ("XAU/USD", True)])
        self.assertEqual(errors, {})
        self.assertEqual(contexts["BTC/USD"], {
            "data_source": "TOOBIT_PERPETUAL",
            "contract_symbol": "BTC-SWAP-USDT",
            "instrument_type": "USDT_PERPETUAL",
            "contract_multiplier": "0.001",
        })

    def test_failed_market_metadata_is_explicitly_unavailable(self):
        def fetch(market, force_refresh=False):
            if market == "BTC/USD":
                raise TimeoutError("public exchange metadata timed out")
            return self.rules[market]
        contexts, errors = build_current_contexts(fetch)
        self.assertIsNone(contexts["BTC/USD"])
        self.assertIn("TimeoutError", errors["BTC/USD"])
        self.assertEqual(contexts["XAU/USD"]["contract_symbol"], "XAU-SWAP-USDT")

    def test_audit_is_read_only_and_preserves_quarantined_reservation(self):
        record = {
            "id": 7, "market": "BTC/USD", "status": "REVIEW_REQUIRED",
            "evaluation_status": "INSTRUMENT_SOURCE_MISMATCH",
            "market_context": {}, "position_size": {"risk_budget": 10.0},
        }
        before = copy.deepcopy(record)
        def fetch(market, force_refresh=False):
            return self.rules[market]
        result, errors = audit_records([record], fetch)
        self.assertEqual(record, before)
        self.assertEqual(errors, {})
        self.assertEqual(result["finding_count"], 1)
        finding = result["findings"][0]
        self.assertEqual(finding["signal_id"], 7)
        self.assertEqual(finding["risk_reserved"], 10.0)
        self.assertIn("ENTRY_SOURCE_MISSING", finding["reasons"])
        self.assertTrue(result["read_only"])
        self.assertFalse(result["risk_reservations_released"])
        self.assertFalse(result["quarantined_positions_reopened"])


if __name__ == "__main__":
    unittest.main()
