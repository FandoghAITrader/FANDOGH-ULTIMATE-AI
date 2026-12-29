
import json
import os
import tempfile
import unittest
from unittest.mock import patch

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

    def valid_records(self):
        return [{
            "id": 1,
            "market": "BTC/USD",
            "direction": "LONG",
            "status": "OPEN",
            "pending_events": [],
            "market_context": {},
        }]

    def write_valid_storage(self):
        with open(self.filename, "w", encoding="utf-8") as file:
            json.dump(self.valid_records(), file)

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
        self.write_valid_storage()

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

    def test_failed_atomic_replace_preserves_original_file(self):
        self.write_valid_storage()
        original = self.read_bytes()

        engine = PerformanceEngine(filename=self.filename)
        self.assertIsNone(engine.load_error)

        engine.records[0]["market"] = "ETH/USD"

        with patch(
            "performance_engine.os.replace",
            side_effect=OSError("Simulated replacement failure"),
        ):
            with self.assertRaises(OSError):
                engine.save()

        self.assertEqual(self.read_bytes(), original)
        self.assertFalse(
            os.path.exists(self.filename + ".tmp")
        )

    def test_successful_save_replaces_file_and_cleans_temporary_file(self):
        self.write_valid_storage()

        engine = PerformanceEngine(filename=self.filename)
        self.assertIsNone(engine.load_error)

        engine.records[0]["market"] = "ETH/USD"
        engine.save()

        with open(self.filename, "r", encoding="utf-8") as file:
            saved = json.load(file)

        self.assertEqual(saved[0]["market"], "ETH/USD")
        self.assertFalse(
            os.path.exists(self.filename + ".tmp")
        )


    def test_successful_save_syncs_parent_directory_after_replace(self):
        self.write_valid_storage()
        engine = PerformanceEngine(filename=self.filename)

        with patch("performance_engine._fsync_parent_directory") as sync_parent:
            engine.save()

        sync_parent.assert_called_once_with(self.filename)

    def test_parent_directory_sync_closes_descriptor(self):
        from performance_engine import _fsync_parent_directory

        with patch("performance_engine.os.name", "posix"):
            with patch("performance_engine.os.open", return_value=321) as open_directory:
                with patch("performance_engine.os.fsync") as sync_descriptor:
                    with patch("performance_engine.os.close") as close_descriptor:
                        _fsync_parent_directory(self.filename)

        open_directory.assert_called_once()
        sync_descriptor.assert_called_once_with(321)
        close_descriptor.assert_called_once_with(321)



if __name__ == "__main__":
    unittest.main(verbosity=2)
