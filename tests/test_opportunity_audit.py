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

    def test_collapses_identical_observations_across_audit_instances(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "opportunities.json"
            first = OpportunityAudit(str(path))
            first.record(
                "BTC/USD", "LONG", 1700000000000, "ANALYTICAL_SETUP",
                "Directional setup", {"adx": 21.0},
            )

            # A fresh instance simulates the next scheduled workflow execution.
            second = OpportunityAudit(str(path))
            second.record(
                "BTC/USD", "LONG", 1700000000000, "ANALYTICAL_SETUP",
                "Directional setup", {"adx": 21.0},
            )

            records = json.loads(path.read_text(encoding="utf-8"))
            events = records[0]["events"]
            self.assertEqual(len(events), 1)
            self.assertEqual(events[0]["occurrences"], 2)
            self.assertGreaterEqual(events[0]["last_seen"], events[0]["time"])

    def test_changed_reason_or_context_creates_new_event(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "opportunities.json"
            audit = OpportunityAudit(str(path))
            audit.record(
                "XAU/USD", "SHORT", 123, "ANALYTICAL_SETUP",
                "Initial setup", {"adx": 18.0},
            )
            audit.record(
                "XAU/USD", "SHORT", 123, "ANALYTICAL_SETUP",
                "Initial setup", {"adx": 19.0},
            )
            records = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(len(records[0]["events"]), 2)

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

    def test_rejects_non_positive_record_limit(self):
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaises(ValueError):
                OpportunityAudit(str(Path(directory) / "opportunities.json"), max_records=0)

    def test_same_candle_time_is_separate_between_timeframes(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "opportunities.json"
            audit = OpportunityAudit(str(path))
            audit.record(
                "BTC/USD", "LONG", 1700000000000, "ANALYTICAL_SETUP",
                "4h setup", {"adx": 24.0}, timeframe="4h",
            )
            audit.record(
                "BTC/USD", "LONG", 1700000000000, "ANALYTICAL_SETUP",
                "1h setup", {"adx": 20.0}, timeframe="1h",
            )

            records = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(len(records), 2)
            self.assertEqual(
                {record["timeframe"] for record in records},
                {"1h", "4h"},
            )


if __name__ == "__main__":
    unittest.main()
