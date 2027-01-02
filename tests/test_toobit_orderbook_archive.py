import json
import os
import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path

from scripts.archive_toobit_orderbook import append_snapshot, normalize_snapshot, collect_snapshots, fetch_snapshot, main


class ToobitOrderBookArchiveTests(unittest.TestCase):
    def test_scheduled_collection_is_offset_from_top_of_hour(self):
        workflow = Path(__file__).resolve().parents[1] / ".github" / "workflows" / "archive-toobit-orderbook.yml"
        content = workflow.read_text(encoding="utf-8")
        self.assertIn('cron: "4-59/5 * * * *"', content)
        self.assertNotIn('cron: "*/5 * * * *"', content)

    def test_orderbook_and_candle_writers_have_independent_concurrency_groups(self):
        root = Path(__file__).resolve().parents[1]
        orderbook = (root / ".github" / "workflows" / "archive-toobit-orderbook.yml").read_text(encoding="utf-8")
        candles = (root / ".github" / "workflows" / "archive-toobit-history.yml").read_text(encoding="utf-8")
        self.assertIn("group: toobit-perpetual-orderbook-archive-main", orderbook)
        self.assertIn("group: toobit-perpetual-candle-archive-main", candles)
        self.assertNotIn("toobit-perpetual-archive-main", orderbook + candles)

    def test_workflow_uploads_run_diagnostics_even_after_collection_step(self):
        workflow = Path(__file__).resolve().parents[1] / ".github" / "workflows" / "archive-toobit-orderbook.yml"
        content = workflow.read_text(encoding="utf-8")
        self.assertIn("Upload per-run collection diagnostics", content)
        self.assertIn("if: always()", content)
        self.assertIn("path: orderbook_collection_run.json", content)

    def test_main_writes_run_metadata_and_snapshot_timestamps(self):
        sample = {
            "market": "BTC/USD",
            "symbol": "BTC-SWAP-USDT",
            "timestamp_utc": "2026-12-30T16:20:00+00:00",
            "sample_index": 1,
            "status": "ARCHIVED",
        }
        original_cwd = os.getcwd()
        with tempfile.TemporaryDirectory() as directory:
            try:
                os.chdir(directory)
                with patch.dict(os.environ, {
                    "GITHUB_RUN_ID": "12345",
                    "GITHUB_RUN_ATTEMPT": "2",
                    "GITHUB_EVENT_NAME": "schedule",
                    "GITHUB_WORKFLOW_REF": "owner/repo/.github/workflows/archive.yml@refs/heads/main",
                    "GITHUB_SHA": "abc123",
                }), patch("scripts.archive_toobit_orderbook.collect_snapshots", return_value=([sample], [])) as collect_mock:
                    main()
                collect_mock.assert_called_once()
                self.assertEqual(collect_mock.call_args.kwargs, {
                    "sample_count": 6, "interval_seconds": 30.0,
                })
                report = json.loads(Path("orderbook_collection_run.json").read_text(encoding="utf-8"))
                self.assertEqual(report["run_id"], "12345")
                self.assertEqual(report["run_attempt"], "2")
                self.assertEqual(report["event_name"], "schedule")
                self.assertEqual(report["head_sha"], "abc123")
                self.assertLessEqual(report["collector_started_at"], report["collector_finished_at"])
                self.assertEqual(report["samples_per_market_target"], 6)
                self.assertEqual(report["sample_interval_seconds"], 30.0)
                self.assertEqual(report["sample_cadence"], "BOUNDED_30_SECOND_SAMPLES")
                self.assertEqual(report["results"], [sample])
                self.assertEqual(report["errors"], [])
                self.assertTrue(report["read_only"])
            finally:
                os.chdir(original_cwd)

    def test_main_persists_run_diagnostics_when_collection_has_errors(self):
        failed = [{
            "market": "XAU/USD",
            "symbol": "XAU-SWAP-USDT",
            "sample_index": 2,
            "status": "ERROR",
            "error": "temporary API timeout",
        }]
        original_cwd = os.getcwd()
        with tempfile.TemporaryDirectory() as directory:
            try:
                os.chdir(directory)
                with patch("scripts.archive_toobit_orderbook.collect_snapshots", return_value=([], failed)):
                    with self.assertRaises(SystemExit):
                        main()
                report = json.loads(Path("orderbook_collection_run.json").read_text(encoding="utf-8"))
                self.assertEqual(report["feeds_failed"], 1)
                self.assertEqual(report["errors"], failed)
                self.assertEqual(report["snapshots_archived"], 0)
            finally:
                os.chdir(original_cwd)

    def test_main_records_unexpected_collector_failure_before_reraising(self):
        original_cwd = os.getcwd()
        with tempfile.TemporaryDirectory() as directory:
            try:
                os.chdir(directory)
                with patch("scripts.archive_toobit_orderbook.collect_snapshots", side_effect=RuntimeError("collector orchestration failed")):
                    with self.assertRaisesRegex(RuntimeError, "collector orchestration failed"):
                        main()
                report = json.loads(Path("orderbook_collection_run.json").read_text(encoding="utf-8"))
                self.assertEqual(report["feeds_failed"], 1)
                self.assertEqual(report["errors"], [{
                    "scope": "collector",
                    "status": "ERROR",
                    "error_type": "RuntimeError",
                    "error": "collector orchestration failed",
                }])
            finally:
                os.chdir(original_cwd)

    def setUp(self):
        self.now = 2_000_000_000_000
        self.market = "BTC/USD"
        self.symbol = "BTC-SWAP-USDT"
        self.payload = {
            "t": self.now - 1_000,
            "b": [[str(65000 - i), "1.25"] for i in range(20)],
            "a": [[str(65002 + i), "1.50"] for i in range(20)],
        }

    def test_normalize_valid_book_and_preserve_unknown_quantity_unit(self):
        row = normalize_snapshot(self.payload, self.market, self.symbol, self.now)
        self.assertEqual(row["best_bid"], 65000.0)
        self.assertEqual(row["best_ask"], 65002.0)
        self.assertAlmostEqual(row["mid_price"], 65001.0)
        self.assertEqual(row["quantity_unit"], "UNVERIFIED_BY_PUBLIC_SPEC")
        self.assertEqual(len(json.loads(row["bid_levels_json"])), 20)

    def test_reject_spot_and_cross_market_symbols(self):
        with self.assertRaisesRegex(ValueError, "does not match"):
            normalize_snapshot(self.payload, self.market, "BTCUSDT", self.now)
        with self.assertRaisesRegex(ValueError, "does not match"):
            normalize_snapshot(self.payload, self.market, "XAU-SWAP-USDT", self.now)

    def test_fetch_retries_transient_http_error_then_succeeds(self):
        import requests
        calls, sleeps = [], []
        success = requests.Response()
        success.status_code = 200
        success._content = json.dumps(self.payload).encode("utf-8")
        transient = requests.Response()
        transient.status_code = 503
        transient._content = b'{"error":"temporarily unavailable"}'
        class FakeSession:
            def get(self, *args, **kwargs):
                calls.append((args, kwargs))
                return transient if len(calls) == 1 else success
        row = fetch_snapshot(
            FakeSession(), self.market, self.symbol, self.now,
            max_attempts=3, retry_delay_seconds=1, sleep_fn=sleeps.append,
        )
        self.assertEqual(row["symbol"], self.symbol)
        self.assertEqual(len(calls), 2)
        self.assertEqual(sleeps, [1.0])


    def test_fetch_uses_bounded_connect_and_read_timeouts(self):
        calls = []
        success = __import__("requests").Response()
        success.status_code = 200
        success._content = json.dumps(self.payload).encode("utf-8")
        class FakeSession:
            def get(self, *args, **kwargs):
                calls.append(kwargs)
                return success
        fetch_snapshot(FakeSession(), self.market, self.symbol, self.now)
        self.assertEqual(calls[0]["timeout"], (3.05, 5.0))

    def test_retry_after_is_capped_to_fit_collector_runtime_budget(self):
        import requests
        calls, sleeps = [], []
        transient = requests.Response()
        transient.status_code = 429
        transient.headers["Retry-After"] = "120"
        transient._content = b'{"error":"rate limited"}'
        success = requests.Response()
        success.status_code = 200
        success._content = json.dumps(self.payload).encode("utf-8")
        class FakeSession:
            def get(self, *args, **kwargs):
                calls.append(kwargs)
                return transient if len(calls) == 1 else success
        fetch_snapshot(
            FakeSession(), self.market, self.symbol, self.now,
            max_attempts=3, sleep_fn=sleeps.append,
        )
        self.assertEqual(sleeps, [3.0])

    def test_fetch_does_not_retry_permanent_http_error(self):
        import requests
        calls, sleeps = [], []
        permanent = requests.Response()
        permanent.status_code = 400
        permanent._content = b'{"error":"bad request"}'
        class FakeSession:
            def get(self, *args, **kwargs):
                calls.append(1)
                return permanent
        with self.assertRaises(requests.HTTPError):
            fetch_snapshot(
                FakeSession(), self.market, self.symbol, self.now,
                max_attempts=3, sleep_fn=sleeps.append,
            )
        self.assertEqual(len(calls), 1)
        self.assertEqual(sleeps, [])

    def test_fetch_retries_connection_timeout(self):
        import requests
        calls, sleeps = [], []
        success = requests.Response()
        success.status_code = 200
        success._content = json.dumps(self.payload).encode("utf-8")
        class FakeSession:
            def get(self, *args, **kwargs):
                calls.append(1)
                if len(calls) == 1:
                    raise requests.Timeout("temporary timeout")
                return success
        row = fetch_snapshot(
            FakeSession(), self.market, self.symbol, self.now,
            max_attempts=3, retry_delay_seconds=0.5, sleep_fn=sleeps.append,
        )
        self.assertEqual(row["market"], self.market)
        self.assertEqual(len(calls), 2)
        self.assertEqual(sleeps, [0.5])

    def test_reject_stale_future_crossed_and_unsorted_books(self):
        with self.assertRaisesRegex(ValueError, "Stale"):
            normalize_snapshot(self.payload, self.market, self.symbol, self.now + 121_000)
        future = dict(self.payload, t=self.now + 6_000)
        with self.assertRaisesRegex(ValueError, "future"):
            normalize_snapshot(future, self.market, self.symbol, self.now)
        crossed = dict(self.payload, a=[["64999", "1"]] + self.payload["a"][1:])
        with self.assertRaisesRegex(ValueError, "crossed"):
            normalize_snapshot(crossed, self.market, self.symbol, self.now)
        unsorted = dict(self.payload, b=list(reversed(self.payload["b"])))
        with self.assertRaisesRegex(ValueError, "sorted"):
            normalize_snapshot(unsorted, self.market, self.symbol, self.now)

    def test_reject_invalid_or_insufficient_depth(self):
        bad = dict(self.payload, b=[["65000", "0"]])
        with self.assertRaisesRegex(ValueError, "Insufficient"):
            normalize_snapshot(bad, self.market, self.symbol, self.now)
        bad = dict(self.payload, a=[["nan", "1"]] + self.payload["a"][1:])
        with self.assertRaisesRegex(ValueError, "Invalid ask price"):
            normalize_snapshot(bad, self.market, self.symbol, self.now)


    def test_collect_snapshots_takes_one_round_for_both_perpetual_markets(self):
        sleeps, calls = [], []
        clock_values = iter(self.now + index * 60_000 for index in range(2))
        def fake_fetch(session, market, symbol, now_ms):
            calls.append((market, symbol, now_ms))
            if market == "BTC/USD":
                payload, symbol = self.payload, self.symbol
            else:
                payload = {
                    "t": now_ms - 1_000,
                    "b": [[str(2500 - i), "1.25"] for i in range(20)],
                    "a": [[str(2502 + i), "1.50"] for i in range(20)],
                }
                symbol = "XAU-SWAP-USDT"
            payload = dict(payload, t=now_ms - 1_000)
            return normalize_snapshot(payload, market, symbol, now_ms)
        with tempfile.TemporaryDirectory() as directory:
            with patch("scripts.archive_toobit_orderbook.fetch_snapshot", side_effect=fake_fetch):
                results, errors = collect_snapshots(
                    session=object(), root=Path(directory), sample_count=1,
                    interval_seconds=0, sleep_fn=sleeps.append,
                    clock_fn=lambda: next(clock_values),
                )
            self.assertEqual(len(results), 2)
            self.assertEqual(errors, [])
            self.assertEqual(len(calls), 2)
            self.assertEqual(sleeps, [])
            self.assertEqual({item[0] for item in calls}, {"BTC/USD", "XAU/USD"})
            for market_key in ("BTC_USDT_PERPETUAL", "XAU_USDT_PERPETUAL"):
                archive_files = list((Path(directory) / market_key / "5m").glob("*.csv"))
                self.assertEqual(len(archive_files), 1)
                self.assertEqual(len(archive_files[0].read_text().splitlines()), 2)

    def test_collect_snapshots_samples_both_markets_at_configured_interval(self):
        calls, sleeps = [], []
        clock = iter(self.now + index * 30_000 for index in range(4))

        def fake_fetch(session, market, symbol, now_ms):
            calls.append((market, symbol, now_ms))
            payload = self.payload if market == "BTC/USD" else {
                "t": now_ms - 1_000,
                "b": [[str(2500 - i), "1.25"] for i in range(20)],
                "a": [[str(2502 + i), "1.50"] for i in range(20)],
            }
            return normalize_snapshot(
                dict(payload, t=now_ms - 1_000), market, symbol, now_ms
            )

        with tempfile.TemporaryDirectory() as directory:
            with patch("scripts.archive_toobit_orderbook.fetch_snapshot", side_effect=fake_fetch):
                results, errors = collect_snapshots(
                    session=object(), root=Path(directory), sample_count=2,
                    interval_seconds=30, sleep_fn=sleeps.append,
                    clock_fn=lambda: next(clock),
                )
        self.assertEqual(len(results), 4)
        self.assertEqual(errors, [])
        self.assertEqual(len(calls), 4)
        self.assertEqual(sleeps, [30.0])
        self.assertEqual([call[0] for call in calls], [
            "BTC/USD", "XAU/USD", "BTC/USD", "XAU/USD",
        ])

    def test_collect_snapshots_rejects_invalid_sampling_configuration(self):
        with self.assertRaisesRegex(ValueError, "sample_count"):
            collect_snapshots(object(), sample_count=0)
        with self.assertRaisesRegex(ValueError, "interval_seconds"):
            collect_snapshots(object(), interval_seconds=-1)

    def test_daily_archive_is_idempotent_and_rejects_timestamp_conflict(self):
        row = normalize_snapshot(self.payload, self.market, self.symbol, self.now)
        with tempfile.TemporaryDirectory() as directory:
            first = append_snapshot(Path(directory), row)
            second = append_snapshot(Path(directory), row)
            self.assertEqual(first["added"], 1)
            self.assertEqual(second["status"], "ALREADY_ARCHIVED")
            conflicting = dict(row, best_bid=row["best_bid"] - 1)
            with self.assertRaisesRegex(ValueError, "Conflicting"):
                append_snapshot(Path(directory), conflicting)


    def test_archive_rejects_header_and_non_price_field_conflicts(self):
        row = normalize_snapshot(self.payload, self.market, self.symbol, self.now)
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            append_snapshot(root, row)
            changed_metadata = dict(row, quantity_unit="DIFFERENT_UNIT")
            with self.assertRaisesRegex(ValueError, "Conflicting order-book snapshot"):
                append_snapshot(root, changed_metadata)
            path = next(root.rglob("*.csv"))
            path.write_text("timestamp_ms,wrong\n", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "Invalid order-book archive header"):
                append_snapshot(root, row)



if __name__ == "__main__":
    unittest.main()
