import csv
import os
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

from scripts.audit_orderbook_archive import audit_archive, audit_market, render_quality_summary, RECENT_WINDOW_MS
from orderbook_archive_loader import REQUIRED_FIELDS


class OrderBookArchiveAuditTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.folder = self.root / "BTC_USDT_PERPETUAL" / "5m"
        self.folder.mkdir(parents=True)
        self.now = int(datetime(2026, 12, 28, 12, 20, tzinfo=timezone.utc).timestamp() * 1000)

    def tearDown(self):
        import shutil
        shutil.rmtree(self.root)

    def row(self, timestamp_ms, bid=100.0, ask=100.2):
        mid = (bid + ask) / 2.0
        return {
            "timestamp_ms": str(timestamp_ms),
            "timestamp_utc": datetime.fromtimestamp(timestamp_ms / 1000, timezone.utc).isoformat(),
            "market": "BTC/USD",
            "symbol": "BTC-SWAP-USDT",
            "best_bid": str(bid),
            "best_ask": str(ask),
            "mid_price": str(mid),
            "spread_bps": str((ask - bid) / mid * 10000.0),
            "quantity_unit": "UNVERIFIED_BY_PUBLIC_SPEC",
        }

    def write(self, rows, day="2026-12-28"):
        path = self.folder / f"{day}.csv"
        with path.open("w", newline="", encoding="utf-8") as handle:
            writer = csv.DictWriter(handle, fieldnames=sorted(REQUIRED_FIELDS))
            writer.writeheader()
            writer.writerows(rows)
        return path

    def six_hour_regular_rows(self):
        start = self.now - RECENT_WINDOW_MS
        return [self.row(start + 300_000 + i * 300_000) for i in range(72)]

    def test_fresh_regular_archive_is_reported_as_healthy(self):
        self.write(self.six_hour_regular_rows())
        result = audit_market(self.root, "BTC/USD", now_ms=self.now)
        self.assertEqual(result["status"], "FRESH_AND_REGULAR")
        self.assertEqual(result["snapshot_count"], 72)
        self.assertEqual(result["recent_snapshot_count"], 72)
        self.assertEqual(result["recent_median_gap_minutes"], 5.0)
        self.assertEqual(result["short_snapshot_count"], 6)
        self.assertEqual(result["short_median_gap_minutes"], 5.0)
        self.assertEqual(result["short_max_gap_minutes"], 5.0)
        self.assertTrue(result["short_cadence_ok"])
        self.assertTrue(result["cadence_ok"])
        self.assertFalse(result["depth_impact_estimation_allowed"])

    def test_sparse_recent_archive_is_not_mislabeled_as_regular(self):
        start = self.now - RECENT_WINDOW_MS + 300_000
        rows = [self.row(start + i * 300_000) for i in range(50)]
        rows.extend([
            self.row(self.now - 60 * 60_000),
            self.row(self.now - 10 * 60_000),
        ])
        self.write(rows)
        result = audit_market(self.root, "BTC/USD", now_ms=self.now)
        self.assertEqual(result["status"], "SPARSE")
        self.assertEqual(result["recent_max_gap_minutes"], 50.0)
        self.assertFalse(result["cadence_ok"])

    def test_fresh_but_short_history_is_warming_up(self):
        self.write([
            self.row(self.now - 2 * 60_000),
            self.row(self.now - 60_000),
            self.row(self.now - 10_000),
        ])
        result = audit_market(self.root, "BTC/USD", now_ms=self.now)
        self.assertEqual(result["status"], "WARMING_UP")
        self.assertTrue(result["freshness_ok"])
        self.assertFalse(result["recent_window_complete"])
        self.assertFalse(result["cadence_ok"])

    def test_old_lifetime_gap_does_not_poison_recovered_recent_cadence(self):
        old = self.now - RECENT_WINDOW_MS - 60 * 60_000
        rows = [self.row(old), self.row(old + 60 * 60_000)]
        rows.extend(self.six_hour_regular_rows())
        self.write(rows)
        result = audit_market(self.root, "BTC/USD", now_ms=self.now)
        self.assertEqual(result["status"], "FRESH_AND_REGULAR")
        self.assertFalse(result["lifetime_cadence_ok"])
        self.assertTrue(result["cadence_ok"])
        self.assertGreater(result["max_observed_gap_minutes"], 15)

    def test_short_window_exposes_recovery_without_overriding_six_hour_warmup(self):
        rows = []
        for batch_start in (25, 15, 5):
            rows.extend([
                self.row(self.now - batch_start * 60_000),
                self.row(self.now - (batch_start - 1) * 60_000),
                self.row(self.now - (batch_start - 2) * 60_000),
            ])
        self.write(rows)
        result = audit_market(self.root, "BTC/USD", now_ms=self.now)
        self.assertEqual(result["status"], "WARMING_UP")
        self.assertTrue(result["short_window_complete"])
        self.assertTrue(result["short_cadence_ok"])
        self.assertEqual(result["short_max_gap_minutes"], 8.0)
        self.assertFalse(result["recent_window_complete"])

    def test_stale_archive_is_explicit(self):
        start = int(datetime(2026, 12, 28, 11, 0, tzinfo=timezone.utc).timestamp() * 1000)
        self.write([self.row(start), self.row(start + 5 * 60_000)])
        result = audit_market(self.root, "BTC/USD", now_ms=self.now)
        self.assertEqual(result["status"], "STALE")
        self.assertFalse(result["freshness_ok"])

    def test_conflicting_duplicate_timestamp_is_integrity_error(self):
        start = self.now - 20 * 60_000
        self.write([self.row(start), self.row(start, bid=100.1, ask=100.3)])
        result = audit_market(self.root, "BTC/USD", now_ms=self.now)
        self.assertEqual(result["status"], "INTEGRITY_ERROR")
        self.assertIn("CONFLICTING_DUPLICATE_TIMESTAMP", result["integrity_errors"][0]["error"])

    def test_archive_level_status_flags_missing_market_data(self):
        report = audit_archive(self.root, now_ms=self.now)
        self.assertEqual(report["overall_status"], "INCOMPLETE_OR_STALE_COVERAGE")
        self.assertEqual(report["markets"][1]["status"], "NO_DATA")

    def test_quality_summary_distinguishes_green_execution_from_sparse_coverage(self):
        report = audit_archive(self.root, now_ms=self.now)
        summary = render_quality_summary(report)
        self.assertIn("INCOMPLETE_OR_STALE_COVERAGE", summary)
        self.assertIn("BTC/USD", summary)
        self.assertIn("NO_DATA", summary)
        self.assertIn("does **not** mean sampling coverage is complete", summary)
        self.assertIn("rolling six-hour window", summary)
        self.assertIn("rolling 30-minute diagnostic window", summary)

    def test_cli_runs_from_scripts_path_and_writes_report(self):
        import subprocess
        import sys

        output = self.root / "quality.json"
        summary = self.root / "github-summary.md"
        script = Path(__file__).resolve().parents[1] / "scripts" / "audit_orderbook_archive.py"
        env = os.environ.copy()
        env["GITHUB_STEP_SUMMARY"] = str(summary)
        result = subprocess.run(
            [sys.executable, str(script), "--root", str(self.root), "--output", str(output)],
            capture_output=True,
            text=True,
            check=False,
            env=env,
        )
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        self.assertTrue(output.exists())
        self.assertIn('"overall_status": "INCOMPLETE_OR_STALE_COVERAGE"', output.read_text())
        self.assertTrue(summary.exists())
        self.assertIn("INCOMPLETE_OR_STALE_COVERAGE", summary.read_text())
        self.assertIn("::warning title=Order-book coverage incomplete::", result.stdout)


if __name__ == "__main__":
    unittest.main()
