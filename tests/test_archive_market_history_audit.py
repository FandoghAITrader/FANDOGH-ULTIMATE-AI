import csv
import tempfile
import unittest
from pathlib import Path

from scripts.archive_toobit_history import SYMBOLS as COLLECTOR_SYMBOLS
from scripts.audit_market_history_archive import (
    FEEDS,
    REQUIRED_BACKTEST_DAYS,
    _coverage_days,
    audit_archive,
    audit_feed,
)


class ArchiveIntegrityAuditTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.now_ms = 1_800_000_000_000

    def tearDown(self):
        self.temp.cleanup()

    def write_feed(self, market, interval, rows, day="2027-01-15"):
        path = self.root / market / interval / f"{day}.csv"
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("w", newline="", encoding="utf-8") as handle:
            writer = csv.DictWriter(
                handle, fieldnames=("time", "open", "high", "low", "close", "volume")
            )
            writer.writeheader()
            writer.writerows(rows)
        return path

    @staticmethod
    def candle(timestamp, close="101"):
        return {
            "time": timestamp, "open": "100", "high": "102",
            "low": "99", "close": close, "volume": "10",
        }

    def test_complete_feed_is_clean(self):
        interval = 300_000
        self.write_feed("BTC_USDT_PERPETUAL", "5m", [
            self.candle(1_800_000_000_000 - 2 * interval),
            self.candle(1_800_000_000_000 - interval),
        ], day="2027-01-15")
        report = audit_feed(
            self.root, "BTC_USDT_PERPETUAL", "5m", interval,
            now_ms=1_800_000_000_000,
        )
        self.assertEqual(report["status"], "INTEGRITY_OK")
        self.assertEqual(report["row_count"], 2)
        self.assertEqual(report["gap_count"], 0)
        self.assertFalse(report["backtest_ready"])
        self.assertLess(report["coverage_days"], REQUIRED_BACKTEST_DAYS)

    def test_missing_candle_is_reported(self):
        interval = 300_000
        self.write_feed("BTC_USDT_PERPETUAL", "5m", [
            self.candle(1_800_000_000_000 - 3 * interval),
            self.candle(1_800_000_000_000 - interval),
        ], day="2027-01-15")
        report = audit_feed(
            self.root, "BTC_USDT_PERPETUAL", "5m", interval,
            now_ms=1_800_000_000_000,
        )
        self.assertEqual(report["status"], "ISSUES_FOUND")
        self.assertEqual(report["gap_count"], 1)
        self.assertEqual(report["missing_candle_count_between_rows"], 1)

    def test_duplicate_timestamp_is_reported(self):
        interval = 300_000
        row = self.candle(1_800_000_000_000 - interval)
        self.write_feed("BTC_USDT_PERPETUAL", "5m", [row, row], day="2027-01-15")
        report = audit_feed(
            self.root, "BTC_USDT_PERPETUAL", "5m", interval,
            now_ms=1_800_000_000_000,
        )
        self.assertEqual(report["duplicate_count"], 1)
        self.assertEqual(report["status"], "ISSUES_FOUND")

    def test_invalid_ohlcv_is_reported(self):
        interval = 300_000
        row = self.candle(1_800_000_000_000 - interval)
        row["high"] = "98"
        self.write_feed("BTC_USDT_PERPETUAL", "5m", [row], day="2027-01-15")
        report = audit_feed(
            self.root, "BTC_USDT_PERPETUAL", "5m", interval,
            now_ms=1_800_000_000_000,
        )
        self.assertEqual(report["status"], "ISSUES_FOUND")
        self.assertEqual(report["errors"][0]["error"], "INVALID_OHLCV")

    def test_archive_requires_all_four_feeds(self):
        report = audit_archive(self.root, now_ms=self.now_ms)
        self.assertEqual(report["overall_status"], "ISSUES_FOUND")
        self.assertEqual(len(report["feeds"]), 4)
        self.assertTrue(all(feed["status"] == "EMPTY" for feed in report["feeds"]))
        self.assertFalse(report["backtest_ready"])
        self.assertEqual(report["backtest_readiness"], "COLLECTING_HISTORY")
        self.assertTrue(all(feed["days_remaining_for_backtest"] == 90 for feed in report["feeds"]))


    def test_audit_feed_mapping_matches_collector_perpetual_contracts(self):
        expected = {
            "BTC_USDT_PERPETUAL": "BTC-SWAP-USDT",
            "XAU_USDT_PERPETUAL": "XAU-SWAP-USDT",
        }
        self.assertEqual(
            {key: value["symbol"] for key, value in FEEDS.items()},
            expected,
        )
        self.assertEqual(COLLECTOR_SYMBOLS, expected)

    def test_coverage_days_uses_inclusive_candle_duration(self):
        interval = 300_000
        first = 1_800_000_000_000 - 90 * 86_400_000
        last = 1_800_000_000_000 - interval
        self.assertEqual(_coverage_days([first, last], interval), 90.0)


if __name__ == "__main__":
    unittest.main()
