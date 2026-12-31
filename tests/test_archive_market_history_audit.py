import csv
import tempfile
import unittest
from datetime import datetime, timezone
from unittest.mock import patch
from pathlib import Path

from scripts.archive_toobit_history import SYMBOLS as COLLECTOR_SYMBOLS
from scripts.audit_market_history_archive import (
    FEEDS,
    REQUIRED_BACKTEST_DAYS,
    _coverage_days,
    audit_archive,
    audit_feed,
    required_auxiliary_coverage_days,
)


class ArchiveIntegrityAuditTests(unittest.TestCase):
    def test_pull_request_archive_audit_checks_candidate_revision(self):
        workflow = Path(__file__).resolve().parents[1] / ".github" / "workflows" / "toobit-archive-integrity-audit.yml"
        content = workflow.read_text(encoding="utf-8")
        self.assertIn("github.event.pull_request.head.sha || 'main'", content)

    def test_candle_archive_schedule_is_staggered_off_quarter_hours(self):
        workflow = Path(__file__).resolve().parents[1] / ".github" / "workflows" / "archive-toobit-history.yml"
        content = workflow.read_text(encoding="utf-8")
        self.assertIn('cron: "*/5 * * * *"', content)
        self.assertNotIn('cron: "4,19,34,49 * * * *"', content)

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
        self.assertEqual(report["integrity_status"], "INTEGRITY_OK")
        self.assertEqual(report["freshness_status"], "FRESH")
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
        self.assertEqual(len(report["lifecycle_feeds"]), 2)
        self.assertTrue(all(feed["status"] == "EMPTY" for feed in report["lifecycle_feeds"]))
        self.assertEqual(report["lifecycle_archive_status"], "COLLECTING_LIFECYCLE_HISTORY")
        self.assertFalse(report["backtest_ready"])
        self.assertEqual(report["backtest_readiness"], "COLLECTING_HISTORY")
        self.assertEqual(report["ready_targets"], [])


    def test_one_minute_lifecycle_archive_is_audited_separately_from_backtest_feeds(self):
        interval = 60_000
        for market in ("BTC_USDT_PERPETUAL", "XAU_USDT_PERPETUAL"):
            self.write_feed(market, "1m", [
                self.candle(self.now_ms - 2 * interval),
                self.candle(self.now_ms - interval),
            ])
        report = audit_archive(self.root, now_ms=self.now_ms)
        self.assertEqual(report["lifecycle_archive_status"], "INTEGRITY_OK")
        self.assertEqual(len(report["lifecycle_feeds"]), 2)
        self.assertTrue(all(feed["status"] == "INTEGRITY_OK" for feed in report["lifecycle_feeds"]))
        # The 1m lifecycle archive does not falsely satisfy 5m/15m backtest coverage.
        self.assertFalse(report["backtest_ready"])

    def test_stale_feed_is_not_marked_healthy(self):
        interval = 300_000
        old_timestamp = self.now_ms - 20 * interval
        self.write_feed(
            "BTC_USDT_PERPETUAL", "5m",
            [self.candle(old_timestamp)], day="2027-01-15",
        )
        report = audit_feed(
            self.root, "BTC_USDT_PERPETUAL", "5m", interval,
            now_ms=self.now_ms,
        )
        self.assertEqual(report["integrity_status"], "INTEGRITY_OK")
        self.assertEqual(report["freshness_status"], "STALE")
        self.assertEqual(report["status"], "STALE")

    def test_target_coverage_accounts_for_warmup_and_auxiliary_context(self):
        self.assertEqual(
            required_auxiliary_coverage_days(21, "1h", "5m"), 10.75
        )
        self.assertEqual(
            required_auxiliary_coverage_days(21, "1h", "15m"), 11.166667
        )
        self.assertEqual(
            required_auxiliary_coverage_days(84, "4h", "15m"), 42.791667
        )
        self.assertEqual(
            required_auxiliary_coverage_days(90, "1h", "5m"), 79.75
        )

    def test_available_archive_supports_shorter_targets_but_not_90_day_targets(self):
        def fake_audit(root, market_key, interval, interval_ms, now_ms=None):
            return {
                "market": market_key,
                "interval": interval,
                "status": "INTEGRITY_OK",
                "freshness_status": "FRESH",
                "coverage_days": 12.0 if interval == "5m" else 45.0,
            }
        with patch("scripts.audit_market_history_archive.audit_feed", side_effect=fake_audit):
            report = audit_archive(self.root, now_ms=self.now_ms)
        self.assertEqual(report["ready_targets"], ["1h_21d", "4h_84d"])
        self.assertTrue(report["targets"]["1h_21d"]["auxiliary_archive_ready"])
        self.assertTrue(report["targets"]["4h_84d"]["auxiliary_archive_ready"])
        self.assertFalse(report["targets"]["1h_90d"]["auxiliary_archive_ready"])
        self.assertFalse(report["targets"]["4h_90d"]["auxiliary_archive_ready"])

    def test_target_readiness_reports_conditional_collection_estimates(self):
        last_closed = datetime.fromtimestamp(
            (self.now_ms - 900_000) / 1000, timezone.utc
        ).isoformat()

        def fake_audit(root, market_key, interval, interval_ms, now_ms=None):
            return {
                "market": market_key,
                "interval": interval,
                "status": "INTEGRITY_OK",
                "freshness_status": "FRESH",
                "coverage_days": 12.0 if interval == "5m" else 45.0,
                "last_closed_candle_utc": last_closed,
            }

        with patch("scripts.audit_market_history_archive.audit_feed", side_effect=fake_audit):
            report = audit_archive(self.root, now_ms=self.now_ms)

        one_hour = report["targets"]["1h_90d"]
        self.assertAlmostEqual(
            one_hour["markets"]["BTC_USDT_PERPETUAL"]["feeds"]["5m"][
                "additional_contiguous_collection_days"
            ],
            67.75,
        )
        self.assertEqual(
            one_hour["markets"]["BTC_USDT_PERPETUAL"]["feeds"]["5m"]["estimate_status"],
            "CONDITIONAL_ON_CONTIGUOUS_COLLECTION",
        )
        four_hour = report["targets"]["4h_90d"]
        self.assertAlmostEqual(
            four_hour["markets"]["BTC_USDT_PERPETUAL"]["feeds"]["15m"][
                "additional_contiguous_collection_days"
            ],
            3.791667,
        )
        self.assertIsNotNone(four_hour["estimated_ready_at_utc"])
        self.assertIn("uninterrupted", four_hour["estimate_note"])

    def test_unhealthy_feed_has_no_readiness_eta(self):
        def fake_audit(root, market_key, interval, interval_ms, now_ms=None):
            return {
                "market": market_key,
                "interval": interval,
                "status": "STALE",
                "freshness_status": "STALE",
                "coverage_days": 30.0,
                "last_closed_candle_utc": datetime.fromtimestamp(
                    (self.now_ms - 20 * interval_ms) / 1000, timezone.utc
                ).isoformat(),
            }

        with patch("scripts.audit_market_history_archive.audit_feed", side_effect=fake_audit):
            report = audit_archive(self.root, now_ms=self.now_ms)

        feed = report["targets"]["4h_90d"]["markets"]["BTC_USDT_PERPETUAL"]["feeds"]["15m"]
        self.assertIsNone(feed["additional_contiguous_collection_days"])
        self.assertIsNone(feed["estimated_ready_at_utc"])
        self.assertEqual(feed["estimate_status"], "BLOCKED_UNHEALTHY_OR_MISSING_FEED")
        self.assertIsNone(report["targets"]["4h_90d"]["estimated_ready_at_utc"])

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
