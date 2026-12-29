import csv
import json
import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path

from scripts.archive_toobit_orderbook import append_snapshot, normalize_snapshot, collect_snapshots


class ToobitOrderBookArchiveTests(unittest.TestCase):
    def test_scheduled_collection_is_offset_from_top_of_hour(self):
        workflow = Path(__file__).resolve().parents[1] / ".github" / "workflows" / "archive-toobit-orderbook.yml"
        content = workflow.read_text(encoding="utf-8")
        self.assertIn('cron: "1-59/5 * * * *"', content)
        self.assertNotIn('cron: "*/5 * * * *"', content)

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


    def test_collect_snapshots_takes_three_rounds_for_both_perpetual_markets(self):
        sleeps, calls = [], []
        clock_values = iter(self.now + index * 60_000 for index in range(6))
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
                    session=object(), root=Path(directory), sample_count=3,
                    interval_seconds=60, sleep_fn=sleeps.append,
                    clock_fn=lambda: next(clock_values),
                )
            self.assertEqual(len(results), 6)
            self.assertEqual(errors, [])
            self.assertEqual(len(calls), 6)
            self.assertEqual(sleeps, [60.0, 60.0])
            self.assertEqual({item[0] for item in calls}, {"BTC/USD", "XAU/USD"})
            for market_key in ("BTC_USDT_PERPETUAL", "XAU_USDT_PERPETUAL"):
                archive_files = list((Path(directory) / market_key / "5m").glob("*.csv"))
                self.assertEqual(len(archive_files), 1)
                self.assertEqual(len(archive_files[0].read_text().splitlines()), 4)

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


    def test_duplicate_timestamp_quantity_conflict_is_rejected(self):
        row = normalize_snapshot(self.payload, self.market, self.symbol, self.now)
        with tempfile.TemporaryDirectory() as directory:
            append_snapshot(Path(directory), row)
            conflicting = dict(
                row,
                bid_levels_json='[[100.0,999.0],[99.0,10.0],[98.0,10.0],[97.0,10.0],[96.0,10.0]]',
            )
            with self.assertRaisesRegex(ValueError, "Conflicting order-book snapshot"):
                append_snapshot(Path(directory), conflicting)
            path = next(Path(directory).rglob("*.csv"))
            with path.open(encoding="utf-8", newline="") as handle:
                rows = list(csv.DictReader(handle))
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["bid_levels_json"], row["bid_levels_json"])


if __name__ == "__main__":
    unittest.main()
