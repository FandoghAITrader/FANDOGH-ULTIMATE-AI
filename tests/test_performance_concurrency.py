import os
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor

from performance_engine import PerformanceEngine


class PerformanceConcurrencyTests(unittest.TestCase):

    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.filename = os.path.join(
            self.temp_dir.name,
            "performance.json",
        )
        self.engine = PerformanceEngine(filename=self.filename)

    def tearDown(self):
        self.temp_dir.cleanup()

    @staticmethod
    def report(index):
        return {
            "market": "BTC/USD",
            "signal": "LONG",
            "strategy": f"THREAD_TEST_{index}",
            "quality_score": 80,
            "risk": {
                "entry": 100.0,
                "stop_loss": 95.0,
                "take_profits": [
                    105.0,
                    110.0,
                    115.0,
                ],
            },
        }

    def test_concurrent_registration_preserves_unique_ids(self):
        total = 60

        with ThreadPoolExecutor(max_workers=12) as executor:
            ids = list(executor.map(
                self.engine.register_signal,
                [
                    self.report(index)
                    for index in range(total)
                ],
            ))

        self.assertEqual(len(ids), total)
        self.assertEqual(len(set(ids)), total)
        self.assertEqual(sorted(ids), list(range(1, total + 1)))

        self.assertEqual(len(self.engine.records), total)

        reloaded = PerformanceEngine(filename=self.filename)

        self.assertIsNone(reloaded.load_error)
        self.assertEqual(len(reloaded.records), total)

        saved_ids = [
            record["id"]
            for record in reloaded.records
        ]

        self.assertEqual(len(set(saved_ids)), total)
        self.assertEqual(sorted(saved_ids), list(range(1, total + 1)))

    def test_concurrent_duplicate_event_is_queued_only_once(self):
        signal_id = self.engine.register_signal(
            self.report(1)
        )

        event = {
            "event": "TARGET_HIT",
            "level": "TP1",
            "target_number": 1,
            "price": 105.0,
            "candle_time": 1234567890000,
        }

        def queue_event(_):
            return self.engine.queue_event_notification(
                signal_id,
                event,
            )

        with ThreadPoolExecutor(max_workers=12) as executor:
            results = list(executor.map(queue_event, range(40)))

        self.assertEqual(sum(results), 1)

        pending = self.engine.pending_event_notifications()
        self.assertEqual(len(pending), 1)

        reloaded = PerformanceEngine(filename=self.filename)

        self.assertEqual(
            len(reloaded.pending_event_notifications()),
            1,
        )

    def test_concurrent_history_reads_do_not_corrupt_records(self):
        for index in range(10):
            self.engine.register_signal(self.report(index))

        def read_history(_):
            return self.engine.history(limit=10)

        with ThreadPoolExecutor(max_workers=12) as executor:
            results = list(executor.map(read_history, range(50)))

        self.assertEqual(len(results), 50)

        for history in results:
            self.assertEqual(len(history), 10)
            self.assertEqual(
                len({record["id"] for record in history}),
                10,
            )

        self.assertEqual(len(self.engine.records), 10)


if __name__ == "__main__":
    unittest.main(verbosity=2)
