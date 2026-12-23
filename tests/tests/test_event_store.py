
import json
import os
import tempfile
import unittest
from unittest.mock import patch

from event_store import EventStore


class TestEventStore(unittest.TestCase):

    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.filename = os.path.join(
            self.temp_dir.name,
            "event_store.json",
        )
        self.store = EventStore(self.filename)

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_add_event(self):
        event_id, created = self.store.add(
            {"type": "TEST", "value": 123}
        )
        self.assertTrue(created)
        self.assertTrue(event_id)
        self.assertEqual(self.store.count()["total"], 1)

    def test_duplicate_event_is_rejected(self):
        payload = {"type": "TEST", "value": 123}

        first_id, first_created = self.store.add(payload)
        second_id, second_created = self.store.add(payload)

        self.assertEqual(first_id, second_id)
        self.assertTrue(first_created)
        self.assertFalse(second_created)
        self.assertEqual(self.store.count()["total"], 1)

    def test_pending_event(self):
        self.store.add({"type": "TEST"})

        pending = self.store.pending()

        self.assertEqual(len(pending), 1)
        self.assertEqual(pending[0]["status"], "PENDING")

    def test_mark_event_sent(self):
        event_id, _ = self.store.add({"type": "TEST"})

        result = self.store.mark_sent(event_id)

        self.assertTrue(result)
        self.assertEqual(self.store.count()["sent"], 1)
        self.assertEqual(self.store.count()["pending"], 0)

    def test_mark_unknown_event(self):
        result = self.store.mark_sent("unknown-id")
        self.assertFalse(result)

    def test_reload_persisted_events(self):
        self.store.add({"type": "PERSISTENCE"})

        restored = EventStore(self.filename)

        self.assertEqual(restored.count()["total"], 1)
        self.assertEqual(restored.count()["pending"], 1)

    def test_reload_sent_status(self):
        event_id, _ = self.store.add({"type": "SENT_TEST"})
        self.store.mark_sent(event_id)

        restored = EventStore(self.filename)

        self.assertEqual(restored.count()["sent"], 1)
        self.assertEqual(restored.count()["pending"], 0)

    def test_clear_sent(self):
        sent_id, _ = self.store.add({"type": "SENT"})
        pending_id, _ = self.store.add({"type": "PENDING"})

        self.store.mark_sent(sent_id)
        self.store.clear_sent()

        self.assertEqual(self.store.count()["total"], 1)
        self.assertEqual(
            self.store.all_events()[0]["id"],
            pending_id,
        )

    def test_invalid_payload(self):
        with self.assertRaises(ValueError):
            self.store.add("invalid")

    def test_rollback_after_save_failure(self):
        with patch.object(
            self.store,
            "save",
            side_effect=OSError("simulated failure"),
        ):
            with self.assertRaises(OSError):
                self.store.add({"type": "FAILURE"})

        self.assertEqual(self.store.count()["total"], 0)

    def test_corrupted_json_is_rejected(self):
        with open(self.filename, "w", encoding="utf-8") as file:
            file.write("{invalid json")

        with self.assertRaises(json.JSONDecodeError):
            EventStore(self.filename)

    def test_duplicate_id_in_file_is_removed(self):
        payload = {"type": "DUPLICATE"}
        event_id = EventStore.make_id(payload)

        data = {
            "version": 1,
            "events": [
                {
                    "id": event_id,
                    "payload": payload,
                    "status": "PENDING",
                },
                {
                    "id": event_id,
                    "payload": payload,
                    "status": "PENDING",
                },
            ],
        }

        with open(self.filename, "w", encoding="utf-8") as file:
            json.dump(data, file)

        restored = EventStore(self.filename)

        self.assertEqual(restored.count()["total"], 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
