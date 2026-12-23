
import os
import tempfile
import unittest

from performance_engine import PerformanceEngine


class PerformanceEngineTests(unittest.TestCase):

    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.filename = os.path.join(
            self.temp_dir.name, "performance.json"
        )
        self.engine = PerformanceEngine(filename=self.filename)

    def tearDown(self):
        self.temp_dir.cleanup()

    def register_long(self):
        return self.engine.register_signal({
            "market": "BTC/USD",
            "signal": "LONG",
            "strategy": "UNIT_TEST",
            "quality_score": 85,
            "risk": {
                "entry": 100.0,
                "stop_loss": 95.0,
                "take_profits": [105.0, 110.0, 115.0],
            },
        })

    def test_signal_is_saved_and_reloaded(self):
        signal_id = self.register_long()
        self.assertEqual(signal_id, 1)

        reloaded = PerformanceEngine(filename=self.filename)
        self.assertEqual(len(reloaded.records), 1)
        self.assertEqual(reloaded.records[0]["status"], "OPEN")
        self.assertEqual(reloaded.records[0]["mode"], "PAPER_ONLY")

    def test_event_is_persisted_and_reloaded(self):
        signal_id = self.register_long()

        event = {
            "event": "TARGET_HIT",
            "level": "TP1",
            "price": 105.0,
            "candle_time": 1234567890000,
        }

        self.assertTrue(
            self.engine.queue_event_notification(signal_id, event)
        )

        reloaded = PerformanceEngine(filename=self.filename)
        pending = reloaded.pending_event_notifications()

        self.assertEqual(len(pending), 1)
        self.assertEqual(pending[0]["event"], "TARGET_HIT")
        self.assertEqual(pending[0]["level"], "TP1")
        self.assertEqual(pending[0]["price"], 105.0)
        self.assertEqual(pending[0]["notification_status"], "PENDING")

    def test_duplicate_event_is_not_queued(self):
        signal_id = self.register_long()

        event = {
            "event": "TARGET_HIT",
            "level": "TP1",
            "price": 105.0,
            "candle_time": 1234567890000,
        }

        self.assertTrue(
            self.engine.queue_event_notification(signal_id, event)
        )

        self.assertFalse(
            self.engine.queue_event_notification(signal_id, event)
        )

        self.assertEqual(
            len(self.engine.pending_event_notifications()), 1
        )

    def test_sent_event_is_not_pending_after_reload(self):
        signal_id = self.register_long()

        event = {
            "event": "WIN",
            "level": "TP3",
            "price": 115.0,
            "candle_time": 1234567890000,
        }

        self.engine.queue_event_notification(signal_id, event)

        pending = self.engine.pending_event_notifications()
        notification_id = pending[0]["notification_id"]

        self.assertTrue(
            self.engine.mark_event_notification_sent(notification_id)
        )

        reloaded = PerformanceEngine(filename=self.filename)

        self.assertEqual(
            reloaded.pending_event_notifications(), []
        )

        saved = reloaded.records[0]["pending_events"][0]
        self.assertEqual(saved["notification_status"], "SENT")
        self.assertIsNotNone(saved["sent_at"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
