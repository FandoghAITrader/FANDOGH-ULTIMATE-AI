
import os
import tempfile
import unittest
from unittest.mock import patch

from performance_engine import PerformanceEngine


class PerformanceOutboxTests(unittest.TestCase):

    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.filename = os.path.join(
            self.temp_dir.name,
            "performance.json",
        )
        self.engine = PerformanceEngine(self.filename)

        self.signal_id = self.engine.register_signal({
            "market": "BTC/USD",
            "direction": "LONG",
            "entry": 100,
            "stop_loss": 95,
            "take_profits": [105, 110, 115],
            "confidence": 85,
        })

        self.event = {
            "event": "TARGET_HIT",
            "level": "TP1",
            "price": 105,
            "candle_time": 123456789,
        }

    def tearDown(self):
        self.temp_dir.cleanup()

    def queue_event(self):
        self.engine.queue_event_notification(
            self.signal_id,
            self.event,
        )

        return self.engine.pending_event_notifications()[0]

    def test_event_is_persisted_after_queueing(self):
        event = self.queue_event()

        restored = PerformanceEngine(self.filename)
        pending = restored.pending_event_notifications()

        self.assertEqual(len(pending), 1)
        self.assertEqual(
            pending[0]["notification_id"],
            event["notification_id"],
        )
        self.assertEqual(
            pending[0]["notification_status"],
            "PENDING",
        )

    def test_sent_status_survives_reload(self):
        event = self.queue_event()

        result = self.engine.mark_event_notification_sent(
            event["notification_id"]
        )

        self.assertTrue(result)

        restored = PerformanceEngine(self.filename)

        self.assertEqual(
            restored.pending_event_notifications(),
            [],
        )

        saved_event = restored.records[0]["pending_events"][0]
        self.assertEqual(
            saved_event["notification_status"],
            "SENT",
        )
        self.assertTrue(saved_event["sent_at"])

    def test_save_failure_restores_pending_event(self):
        event = self.queue_event()

        with patch(
            "performance_engine.os.replace",
            side_effect=OSError("Simulated disk failure"),
        ):
            with self.assertRaises(OSError):
                self.engine.mark_event_notification_sent(
                    event["notification_id"]
                )

        memory_event = self.engine.records[0]["pending_events"][0]

        self.assertEqual(
            memory_event["notification_status"],
            "PENDING",
        )

        restored = PerformanceEngine(self.filename)
        disk_event = restored.records[0]["pending_events"][0]

        self.assertEqual(
            disk_event["notification_status"],
            "PENDING",
        )

    def test_event_can_be_marked_sent_after_retry(self):
        event = self.queue_event()

        with patch(
            "performance_engine.os.replace",
            side_effect=OSError("Simulated disk failure"),
        ):
            with self.assertRaises(OSError):
                self.engine.mark_event_notification_sent(
                    event["notification_id"]
                )

        result = self.engine.mark_event_notification_sent(
            event["notification_id"]
        )

        self.assertTrue(result)

        restored = PerformanceEngine(self.filename)

        self.assertEqual(
            restored.pending_event_notifications(),
            [],
        )

        saved_event = restored.records[0]["pending_events"][0]

        self.assertEqual(
            saved_event["notification_status"],
            "SENT",
        )


if __name__ == "__main__":
    unittest.main(verbosity=2)
