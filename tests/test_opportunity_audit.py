import json
import tempfile
import unittest
from pathlib import Path

from opportunity_audit import OpportunityAudit


class OpportunityAuditTests(unittest.TestCase):
    def test_records_lifecycle_updates_for_same_market_candle(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "opportunities.json"
            audit = OpportunityAudit(str(path))
            audit.record(
                "BTC/USD", "LONG", 1700000000000, "ANALYTICAL_SETUP",
                "Strategy direction detected",
                {"adx": 19.2, "long_votes": 2},
            )
            audit.record(
                "BTC/USD", "LONG", 1700000000000,
                "REJECTED_ENTRY_CONFIRMATION", "5m trigger not confirmed",
                {"adx": 19.2},
            )

            records = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(len(records), 1)
            self.assertEqual(records[0]["latest_status"], "REJECTED_ENTRY_CONFIRMATION")
            self.assertEqual(len(records[0]["events"]), 2)
            self.assertEqual(records[0]["events"][0]["status"], "ANALYTICAL_SETUP")

    def test_rejects_invalid_direction_and_market(self):
        with tempfile.TemporaryDirectory() as directory:
            audit = OpportunityAudit(str(Path(directory) / "opportunities.json"))
            with self.assertRaises(ValueError):
                audit.record("BTC/USD", "WAIT", 1, "ANALYTICAL_SETUP", "x")
            with self.assertRaises(ValueError):
                audit.record("UNKNOWN", "LONG", 1, "ANALYTICAL_SETUP", "x")

    def test_non_finite_context_values_are_safely_serialized(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "opportunities.json"
            audit = OpportunityAudit(str(path))
            audit.record(
                "XAU/USD", "SHORT", 123, "ANALYTICAL_SETUP",
                "setup", {"adx": float("nan")},
            )
            records = json.loads(path.read_text(encoding="utf-8"))
            self.assertIsNone(records[0]["latest_context"]["adx"])


if __name__ == "__main__":
    unittest.main()
