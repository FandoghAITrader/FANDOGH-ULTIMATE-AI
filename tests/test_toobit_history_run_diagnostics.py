import csv
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts.run_toobit_history_archive import (
    latest_archived_timestamp, matrix, parse,
)


class ToobitHistoryDiagnosticsTests(unittest.TestCase):
    def write_archive(self, root, kind, interval, fields, rows, symbol="BTC"):
        key = "BTC_USDT_PERPETUAL" if symbol == "BTC" else "XAU_USDT_PERPETUAL"
        path = Path(root) / key / interval / "2026-12-30.csv"
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("w", newline="", encoding="utf-8") as handle:
            writer = csv.DictWriter(handle, fieldnames=fields)
            writer.writeheader()
            writer.writerows(rows)
        return path

    def feed(self, kind="candle", interval="1m"):
        return {"feed": kind, "symbol": "BTC-SWAP-USDT", "interval": interval}

    def test_candle_writer_has_independent_concurrency_group(self):
        workflow = Path(__file__).resolve().parents[1] / ".github" / "workflows" / "archive-toobit-history.yml"
        content = workflow.read_text(encoding="utf-8")
        self.assertIn("group: toobit-perpetual-candle-archive-main", content)
        self.assertNotIn("group: toobit-perpetual-archive-main", content)

    def test_matrix_has_all_ten_perpetual_feeds(self):
        feeds = matrix()
        self.assertEqual(len(feeds), 10)
        self.assertEqual({f["feed"] for f in feeds}, {"candle", "mark"})

    def test_no_new_statuses_are_normalized(self):
        item = parse({"symbol": "BTC-SWAP-USDT", "interval": "1m",
                      "status": "NO_NEW_DATA"}, "candle")
        self.assertEqual(item["status"], "NO_NEW_CLOSED_CANDLES")

    def test_unknown_status_fails_closed(self):
        item = parse({"symbol": "BTC-SWAP-USDT", "interval": "5m",
                      "status": "MYSTERY_SUCCESS"}, "candle")
        self.assertEqual(item["status"], "ERROR")
        self.assertIn("unsupported", item["error"])

    def test_archived_with_gaps_fails_closed(self):
        item = parse({"symbol": "XAU-SWAP-USDT", "interval": "15m",
                      "status": "ARCHIVED_WITH_GAPS"}, "candle")
        self.assertEqual(item["status"], "ERROR")

    def test_candle_no_new_reads_real_ohlcv_archive(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.write_archive(tmp, "candle", "1m",
                ("time", "open", "high", "low", "close", "volume"),
                [{"time": 1798632000000, "open": "1", "high": "2",
                  "low": "1", "close": "2", "volume": "3"}])
            with patch.dict(os.environ, {"FANDOGH_HISTORY_DIR": tmp}):
                self.assertTrue(latest_archived_timestamp(self.feed()).startswith("2026-12-30T"))

    def test_mark_no_new_reads_real_mark_archive(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.write_archive(tmp, "mark", "15m",
                ("time", "open", "high", "low", "close"),
                [{"time": 1798632000000, "open": "1", "high": "2",
                  "low": "1", "close": "2"}])
            with patch.dict(os.environ, {"FANDOGH_MARK_PRICE_HISTORY_DIR": tmp}):
                self.assertTrue(latest_archived_timestamp(self.feed("mark", "15m")).startswith("2026-12-30T"))


    def test_empty_archive_cannot_report_successful_no_new_data(self):
        with tempfile.TemporaryDirectory() as tmp:
            with patch.dict(os.environ, {"FANDOGH_HISTORY_DIR": tmp}):
                with self.assertRaisesRegex(ValueError, "no timestamp rows"):
                    latest_archived_timestamp(self.feed())

    def test_corrupt_candle_header_is_not_silently_skipped(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = self.write_archive(tmp, "candle", "1m", ("time", "open"),
                                      [{"time": 1798632000000, "open": "1"}])
            with patch.dict(os.environ, {"FANDOGH_HISTORY_DIR": tmp}):
                with self.assertRaisesRegex(ValueError, "invalid archive CSV header"):
                    latest_archived_timestamp(self.feed())

    def test_corrupt_mark_row_is_not_silently_skipped(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.write_archive(tmp, "mark", "15m",
                ("time", "open", "high", "low", "close"),
                [{"time": "not-a-time", "open": "1", "high": "2",
                  "low": "1", "close": "2"}])
            with patch.dict(os.environ, {"FANDOGH_MARK_PRICE_HISTORY_DIR": tmp}):
                with self.assertRaisesRegex(ValueError, "corrupt archive row"):
                    latest_archived_timestamp(self.feed("mark", "15m"))


if __name__ == "__main__":
    unittest.main()
