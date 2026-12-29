
import json
import os
import tempfile
import unittest
import multiprocessing

from performance_engine import PerformanceEngine


def _register_production_signal_in_process(filename, report, barrier, results):
    try:
        engine = PerformanceEngine(filename)
        barrier.wait(timeout=15)
        results.put(engine.register_signal(report))
    except Exception as exc:
        results.put({"error": f"{type(exc).__name__}: {exc}"})


class PerformanceIdempotencyIntegrityTests(unittest.TestCase):

    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.filename = os.path.join(
            self.temp_dir.name,
            "performance.json",
        )
        self.engine = PerformanceEngine(self.filename)

    def tearDown(self):
        self.temp_dir.cleanup()

    def register_signal(self):
        return self.engine.register_signal({
            "market": "TEST/USD",
            "signal": "LONG",
            "strategy": "INTEGRITY_TEST",
            "risk": {
                "entry": 100,
                "stop_loss": 95,
                "take_profits": [105, 110, 115],
            },
        })

    def sample_event(self):
        return {
            "event": "TARGET_HIT",
            "level": "TP1",
            "price": 105,
            "candle_time": 1234567890000,
        }

    def write_storage(self, records):
        with open(self.filename, "w", encoding="utf-8") as file:
            json.dump(records, file)

    def read_storage(self):
        with open(self.filename, "r", encoding="utf-8") as file:
            return json.load(file)

    def valid_record(self, record_id, notification_id=None):
        pending = []

        if notification_id is not None:
            pending.append({
                "event": "TARGET_HIT",
                "level": "TP1",
                "notification_id": notification_id,
                "notification_status": "PENDING",
            })

        return {
            "id": record_id,
            "market": f"TEST-{record_id}",
            "direction": "LONG",
            "status": "OPEN",
            "pending_events": pending,
            "market_context": {},
        }

    def test_duplicate_event_after_restart_is_not_queued(self):
        signal_id = self.register_signal()
        event = self.sample_event()

        self.assertTrue(
            self.engine.queue_event_notification(signal_id, event)
        )

        restored = PerformanceEngine(self.filename)
        self.assertIsNone(restored.load_error)

        self.assertFalse(
            restored.queue_event_notification(signal_id, event)
        )

        self.assertEqual(
            len(restored.records[0]["pending_events"]),
            1,
        )

        self.assertEqual(
            len(restored.pending_event_notifications()),
            1,
        )

    def test_marking_sent_twice_is_idempotent(self):
        signal_id = self.register_signal()

        self.assertTrue(
            self.engine.queue_event_notification(
                signal_id,
                self.sample_event(),
            )
        )

        notification = (
            self.engine.pending_event_notifications()[0]
        )
        notification_id = notification["notification_id"]

        self.assertTrue(
            self.engine.mark_event_notification_sent(notification_id)
        )

        sent_at = (
            self.engine.records[0]["pending_events"][0]["sent_at"]
        )

        self.assertTrue(
            self.engine.mark_event_notification_sent(notification_id)
        )

        saved = self.engine.records[0]["pending_events"][0]

        self.assertEqual(saved["notification_status"], "SENT")
        self.assertEqual(saved["sent_at"], sent_at)
        self.assertEqual(
            self.engine.pending_event_notifications(),
            [],
        )

    def test_duplicate_record_ids_reject_entire_storage(self):
        original_records = [
            self.valid_record(1),
            self.valid_record(1),
        ]
        self.write_storage(original_records)

        original_bytes = open(self.filename, "rb").read()

        restored = PerformanceEngine(self.filename)

        self.assertEqual(restored.records, [])
        self.assertIsNotNone(restored.load_error)

        with self.assertRaises(RuntimeError):
            restored.save()

        self.assertEqual(
            open(self.filename, "rb").read(),
            original_bytes,
        )

    def test_duplicate_notification_ids_across_records_are_rejected(self):
        original_records = [
            self.valid_record(1, "duplicate-event-id"),
            self.valid_record(2, "duplicate-event-id"),
        ]
        self.write_storage(original_records)

        original_bytes = open(self.filename, "rb").read()

        restored = PerformanceEngine(self.filename)

        self.assertEqual(restored.records, [])
        self.assertIsNotNone(restored.load_error)

        with self.assertRaises(RuntimeError):
            restored.save()

        self.assertEqual(
            open(self.filename, "rb").read(),
            original_bytes,
        )

    def test_history_and_pending_results_are_defensive_copies(self):
        signal_id = self.register_signal()

        self.engine.queue_event_notification(
            signal_id,
            self.sample_event(),
        )

        history = self.engine.history()
        pending = self.engine.pending_event_notifications()

        history[0]["market"] = "CORRUPTED"
        history[0]["pending_events"][0]["level"] = "CORRUPTED"
        pending[0]["level"] = "CORRUPTED"

        self.assertEqual(
            self.engine.records[0]["market"],
            "TEST/USD",
        )
        self.assertEqual(
            self.engine.records[0]["pending_events"][0]["level"],
            "TP1",
        )
        self.assertEqual(
            self.engine.pending_event_notifications()[0]["level"],
            "TP1",
        )

    def test_duplicate_record_ids_do_not_replace_existing_data(self):
        original_records = [
            self.valid_record(1),
            self.valid_record(2),
        ]
        self.write_storage(original_records)

        restored = PerformanceEngine(self.filename)
        self.assertIsNone(restored.load_error)

        self.assertEqual(len(restored.records), 2)
        self.assertEqual(
            [record["id"] for record in restored.records],
            [1, 2],
        )


    def production_report(self):
        return {
            "market": "BTC/USD",
            "signal": "LONG",
            "strategy": "CONCURRENCY_TEST",
            "risk": {
                "entry": 100.0,
                "stop_loss": 95.0,
                "take_profits": [105.0, 110.0, 115.0],
                "position_size": {
                    "quantity": 10.0,
                    "quantity_unit": "CONTRACTS",
                    "underlying_quantity": 0.01,
                    "contract_multiplier": 0.001,
                    "symbol": "BTC-SWAP-USDT",
                    "instrument_type": "USDT_PERPETUAL",
                    "sizing_mode": "PAPER_ONLY_EXCHANGE_RULES",
                    "estimated_stop_loss": 5.0,
                    "risk_budget": 5.0,
                },
            },
            "aggregate_risk_cap": 100.0,
            "quality_score": 90.0,
            "timeframe": "15m",
            "signal_candle_time": "2026-12-29T12:00:00+00:00",
            "market_context": {
                "data_source": "TOOBIT_PERPETUAL",
                "contract_symbol": "BTC-SWAP-USDT",
                "instrument_type": "USDT_PERPETUAL",
                "contract_multiplier": 0.001,
            },
            "enforce_market_uniqueness": True,
        }

    def test_concurrent_engine_instances_register_only_one_active_market_signal(self):
        from concurrent.futures import ThreadPoolExecutor

        first = PerformanceEngine(self.filename)
        second = PerformanceEngine(self.filename)
        report = self.production_report()

        with ThreadPoolExecutor(max_workers=2) as executor:
            futures = [
                executor.submit(first.register_signal, report),
                executor.submit(second.register_signal, report),
            ]
            results = [future.result(timeout=10) for future in futures]

        registered = [value for value in results if value is not None]
        rejected = [value for value in results if value is None]
        self.assertEqual(len(registered), 1)
        self.assertEqual(len(rejected), 1)

        restored = PerformanceEngine(self.filename)
        self.assertIsNone(restored.load_error)
        self.assertEqual(len(restored.records), 1)
        self.assertEqual(restored.records[0]["market"], "BTC/USD")
        self.assertEqual(restored.records[0]["status"], "OPEN")



    def test_separate_processes_register_only_one_active_market_signal(self):
        context = multiprocessing.get_context("spawn")
        report = self.production_report()
        barrier = context.Barrier(2)
        results = context.Queue()
        processes = [
            context.Process(
                target=_register_production_signal_in_process,
                args=(self.filename, report, barrier, results),
            )
            for _ in range(2)
        ]

        for process in processes:
            process.start()

        for process in processes:
            process.join(timeout=30)
            if process.is_alive():
                process.terminate()
                process.join(timeout=5)

        self.assertTrue(all(process.exitcode == 0 for process in processes))
        outcomes = [results.get(timeout=5) for _ in processes]
        self.assertFalse(any(isinstance(value, dict) and "error" in value for value in outcomes))
        self.assertEqual(sum(value is not None for value in outcomes), 1)

        restored = PerformanceEngine(self.filename)
        self.assertIsNone(restored.load_error)
        self.assertEqual(len(restored.records), 1)
        self.assertEqual(restored.records[0]["status"], "OPEN")



if __name__ == "__main__":
    unittest.main(verbosity=2)
