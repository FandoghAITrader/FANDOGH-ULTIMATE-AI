import json
import os
import tempfile
import unittest

from performance_engine import PerformanceEngine


class PerformanceEventStorageValidationTests(unittest.TestCase):

    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.filename = os.path.join(
            self.temp_dir.name,
            "performance.json",
        )

    def tearDown(self):
        self.temp_dir.cleanup()

    def record(self, record_id, notification_ids):
        return {
            "id": record_id,
            "market": "BTC/USD",
            "direction": "LONG",
            "status": "OPEN",
            "pending_events": [
                {
                    "notification_id": notification_id,
                    "notification_status": "PENDING",
                }
                for notification_id in notification_ids
            ],
            "market_context": {},
        }

    def write_records(self, records):
        with open(self.filename, "w", encoding="utf-8") as file:
            json.dump(records, file)

    def test_duplicate_notification_id_in_same_record_is_rejected(self):
        self.write_records([
            self.record(1, ["event-1", "event-1"])
        ])

        engine = PerformanceEngine(self.filename)

        self.assertIsNotNone(engine.load_error)
        self.assertEqual(engine.records, [])

    def test_duplicate_notification_id_across_records_is_rejected(self):
        self.write_records([
            self.record(1, ["event-1"]),
            self.record(2, ["event-1"]),
        ])

        engine = PerformanceEngine(self.filename)

        self.assertIsNotNone(engine.load_error)
        self.assertEqual(engine.records, [])

    def test_unique_notification_ids_are_accepted(self):
        self.write_records([
            self.record(1, ["event-1"]),
            self.record(2, ["event-2"]),
        ])

        engine = PerformanceEngine(self.filename)

        self.assertIsNone(engine.load_error)
        self.assertEqual(len(engine.records), 2)

    def test_duplicate_event_storage_is_not_overwritten(self):
        self.write_records([
            self.record(1, ["event-1", "event-1"])
        ])

        with open(self.filename, "rb") as file:
            original = file.read()

        engine = PerformanceEngine(self.filename)

        with self.assertRaises(RuntimeError):
            engine.save()

        with open(self.filename, "rb") as file:
            self.assertEqual(file.read(), original)


if __name__ == "__main__":
    unittest.main(verbosity=2)
