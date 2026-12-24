
import json
import os
import tempfile
import unittest

from performance_engine import PerformanceEngine


class PerformanceStorageSafetyTests(unittest.TestCase):

    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.filename = os.path.join(
            self.temp_dir.name,
            "performance.json",
        )

    def tearDown(self):
        self.temp_dir.cleanup()

    def write_bytes(self, content):
        with open(self.filename, "wb") as file:
            file.write(content)

    def read_bytes(self):
        with open(self.filename, "rb") as file:
            return file.read()

    def test_corrupted_json_is_not_silently_overwritten(self):
        original = b'{"records": [broken json'
        self.write_bytes(original)

        engine = PerformanceEngine(filename=self.filename)

        self.assertEqual(engine.records, [])
        self.assertIsNotNone(engine.load_error)

        with self.assertRaises(RuntimeError):
            engine.save()

        self.assertEqual(self.read_bytes(), original)

    def test_non_list_json_root_is_not_overwritten(self):
        original = json.dumps({
            "records": [],
            "version": 1,
        }).encode("utf-8")

        self.write_bytes(original)

        engine = PerformanceEngine(filename=self.filename)

        self.assertEqual(engine.records, [])
        self.assertIsNotNone(engine.load_error)

        with self.assertRaises(RuntimeError):
            engine.save()

        self.assertEqual(self.read_bytes(), original)

    def test_valid_existing_records_load_without_error(self):
        records = [{
            "id": 1,
            "market": "BTC/USD",
            "direction": "LONG",
            "status": "OPEN",
            "pending_events": [],
            "market_context": {},
        }]

        self.write_bytes(
            json.dumps(records).encode("utf-8")
        )

        engine = PerformanceEngine(filename=self.filename)

        self.assertIsNone(engine.load_error)
        self.assertEqual(len(engine.records), 1)
        self.assertEqual(engine.records[0]["id"], 1)

    def test_missing_file_starts_with_clean_storage(self):
        engine = PerformanceEngine(filename=self.filename)

        self.assertIsNone(engine.load_error)
        self.assertEqual(engine.records, [])

        engine.save()

        self.assertTrue(os.path.exists(self.filename))

        with open(self.filename, "r", encoding="utf-8") as file:
            self.assertEqual(json.load(file), [])

    def test_corrupted_storage_does_not_create_replacement_file(self):
        original = b"{invalid"
        self.write_bytes(original)

        engine = PerformanceEngine(filename=self.filename)

        with self.assertRaises(RuntimeError):
            engine.save()

        self.assertFalse(
            os.path.exists(self.filename + ".tmp")
        )
        self.assertEqual(self.read_bytes(), original)


if __name__ == "__main__":
    unittest.main(verbosity=2)
