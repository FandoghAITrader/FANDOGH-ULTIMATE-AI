
import json
import os
import tempfile
import unittest

from performance_engine import PerformanceEngine


class PerformanceRecordValidationTests(unittest.TestCase):

    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.filename = os.path.join(
            self.temp_dir.name,
            "performance.json",
        )

    def tearDown(self):
        self.temp_dir.cleanup()

    def valid_record(self, direction="LONG"):
        if direction == "LONG":
            entry = 100.0
            stop = 95.0
            targets = [105.0, 110.0, 115.0]
        else:
            entry = 100.0
            stop = 105.0
            targets = [95.0, 90.0, 85.0]

        return {
            "id": 1,
            "market": "BTC/USD",
            "direction": direction,
            "status": "OPEN",
            "entry": entry,
            "stop_loss": stop,
            "take_profits": targets,
            "confidence": 85,
            "highest_target_hit": 0,
            "pending_events": [],
            "market_context": {},
        }

    def write_records(self, records):
        with open(self.filename, "w", encoding="utf-8") as file:
            json.dump(records, file)

    def test_valid_long_record_loads(self):
        self.write_records([self.valid_record("LONG")])

        engine = PerformanceEngine(filename=self.filename)

        self.assertIsNone(engine.load_error)
        self.assertEqual(len(engine.records), 1)

    def test_valid_short_record_loads(self):
        self.write_records([self.valid_record("SHORT")])

        engine = PerformanceEngine(filename=self.filename)

        self.assertIsNone(engine.load_error)
        self.assertEqual(len(engine.records), 1)

    def test_legacy_minimal_record_remains_supported(self):
        self.write_records([{
            "id": 1,
            "market": "BTC/USD",
            "direction": "LONG",
            "status": "OPEN",
            "pending_events": [],
            "market_context": {},
        }])

        engine = PerformanceEngine(filename=self.filename)

        self.assertIsNone(engine.load_error)
        self.assertEqual(len(engine.records), 1)

    def test_invalid_entry_is_rejected(self):
        record = self.valid_record()
        record["entry"] = 0

        self.write_records([record])
        engine = PerformanceEngine(filename=self.filename)

        self.assertIsNotNone(engine.load_error)
        self.assertEqual(engine.records, [])

    def test_invalid_long_stop_is_rejected(self):
        record = self.valid_record()
        record["stop_loss"] = 105

        self.write_records([record])
        engine = PerformanceEngine(filename=self.filename)

        self.assertIsNotNone(engine.load_error)
        self.assertEqual(engine.records, [])

    def test_invalid_short_stop_is_rejected(self):
        record = self.valid_record("SHORT")
        record["stop_loss"] = 95

        self.write_records([record])
        engine = PerformanceEngine(filename=self.filename)

        self.assertIsNotNone(engine.load_error)
        self.assertEqual(engine.records, [])

    def test_invalid_long_target_order_is_rejected(self):
        record = self.valid_record()
        record["take_profits"] = [110, 105, 115]

        self.write_records([record])
        engine = PerformanceEngine(filename=self.filename)

        self.assertIsNotNone(engine.load_error)
        self.assertEqual(engine.records, [])

    def test_invalid_short_target_order_is_rejected(self):
        record = self.valid_record("SHORT")
        record["take_profits"] = [90, 95, 85]

        self.write_records([record])
        engine = PerformanceEngine(filename=self.filename)

        self.assertIsNotNone(engine.load_error)
        self.assertEqual(engine.records, [])

    def test_invalid_target_count_is_rejected(self):
        record = self.valid_record()
        record["take_profits"] = [105, 110]

        self.write_records([record])
        engine = PerformanceEngine(filename=self.filename)

        self.assertIsNotNone(engine.load_error)
        self.assertEqual(engine.records, [])

    def test_invalid_target_progress_is_rejected(self):
        record = self.valid_record()
        record["highest_target_hit"] = 4

        self.write_records([record])
        engine = PerformanceEngine(filename=self.filename)

        self.assertIsNotNone(engine.load_error)
        self.assertEqual(engine.records, [])

    def test_boolean_target_progress_is_rejected(self):
        record = self.valid_record()
        record["highest_target_hit"] = True

        self.write_records([record])
        engine = PerformanceEngine(filename=self.filename)

        self.assertIsNotNone(engine.load_error)
        self.assertEqual(engine.records, [])

    def test_invalid_confidence_is_rejected(self):
        record = self.valid_record()
        record["confidence"] = "high"

        self.write_records([record])
        engine = PerformanceEngine(filename=self.filename)

        self.assertIsNotNone(engine.load_error)
        self.assertEqual(engine.records, [])

    def test_partial_price_fields_are_rejected(self):
        record = self.valid_record()
        del record["stop_loss"]

        self.write_records([record])
        engine = PerformanceEngine(filename=self.filename)

        self.assertIsNotNone(engine.load_error)
        self.assertEqual(engine.records, [])

    def test_invalid_record_is_not_overwritten(self):
        record = self.valid_record()
        record["entry"] = -10

        self.write_records([record])

        with open(self.filename, "rb") as file:
            original = file.read()

        engine = PerformanceEngine(filename=self.filename)

        self.assertIsNotNone(engine.load_error)

        with self.assertRaises(RuntimeError):
            engine.save()

        with open(self.filename, "rb") as file:
            self.assertEqual(file.read(), original)

        self.assertFalse(
            os.path.exists(self.filename + ".tmp")
        )


if __name__ == "__main__":
    unittest.main(verbosity=2)
