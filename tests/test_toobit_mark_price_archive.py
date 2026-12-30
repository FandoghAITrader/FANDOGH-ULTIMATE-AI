import csv
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts.archive_toobit_mark_prices import (
    INTERVAL_MS,
    append_archive,
    collect_feed,
    fetch_history,
    latest_archived_timestamp,
    normalize_rows,
)


class FakeResponse:
    def __init__(self, payload):
        self.payload = payload

    def raise_for_status(self):
        return None

    def json(self):
        return self.payload


class FakeSession:
    def __init__(self, payloads):
        self.payloads = list(payloads)
        self.calls = []

    def get(self, url, params, timeout):
        self.calls.append(dict(params))
        return FakeResponse(self.payloads.pop(0))


class ToobitMarkPriceArchiveTests(unittest.TestCase):
    def setUp(self):
        self.symbol = "BTC-SWAP-USDT"
        self.base = 1_800_000_000_000

    def row(self, timestamp, open_price="100", high="102", low="99", close="101"):
        return {
            "symbol": self.symbol,
            "time": timestamp,
            "open": open_price,
            "high": high,
            "low": low,
            "close": close,
        }

    def test_normalize_sorts_deduplicates_and_discards_open_candle(self):
        rows = [
            self.row(self.base + INTERVAL_MS),
            self.row(self.base),
            self.row(self.base + INTERVAL_MS),
            self.row(self.base + 2 * INTERVAL_MS),
        ]
        result = normalize_rows(rows, self.symbol, self.base + 2 * INTERVAL_MS)
        self.assertEqual(
            [row["time"] for row in result],
            [self.base, self.base + INTERVAL_MS],
        )

    def test_normalize_rejects_conflicting_duplicate_timestamp_rows(self):
        rows = [
            self.row(self.base),
            self.row(self.base, close="100.5"),
        ]
        with self.assertRaisesRegex(ValueError, "Conflicting Toobit mark-price rows"):
            normalize_rows(rows, self.symbol, self.base + INTERVAL_MS)

    def test_normalize_rejects_wrong_contract_symbol(self):
        row = self.row(self.base)
        row["symbol"] = "BTCUSDT"
        with self.assertRaisesRegex(ValueError, "perpetual mark-price"):
            normalize_rows([row], self.symbol, self.base + INTERVAL_MS)

    def test_normalize_rejects_invalid_mark_ohlc(self):
        row = self.row(self.base, open_price="100", high="98", low="99", close="101")
        with self.assertRaisesRegex(ValueError, "Invalid Toobit mark-price OHLC"):
            normalize_rows([row], self.symbol, self.base + INTERVAL_MS)

    def test_fetch_history_uses_from_to_and_non_overlapping_pages(self):
        first = [
            self.row(self.base),
            self.row(self.base + INTERVAL_MS),
        ]
        second = [self.row(self.base + 2 * INTERVAL_MS)]
        session = FakeSession([first, second])
        with patch("scripts.archive_toobit_mark_prices.PAGE_LIMIT", 2):
            result, empty_pages = fetch_history(
                session, self.symbol, self.base,
                self.base + 2 * INTERVAL_MS,
                self.base + 4 * INTERVAL_MS,
            )
        self.assertEqual(
            [row["time"] for row in result],
            [
                self.base,
                self.base + INTERVAL_MS,
                self.base + 2 * INTERVAL_MS,
            ],
        )
        self.assertEqual(empty_pages, [])
        self.assertEqual(session.calls[0]["from"], self.base)
        self.assertEqual(session.calls[0]["to"], self.base + INTERVAL_MS)
        self.assertEqual(
            session.calls[1]["from"], self.base + 2 * INTERVAL_MS
        )

    def test_collect_feed_rejects_leading_gap_without_archiving_partial_rows(self):
        now_ms = self.base + 15 * 86_400_000 + 2 * INTERVAL_MS
        start_ms = ((now_ms - 15 * 86_400_000) // INTERVAL_MS) * INTERVAL_MS
        partial = [{
            "time": start_ms + INTERVAL_MS,
            "open": "100", "high": "102", "low": "99", "close": "101",
        }]
        with tempfile.TemporaryDirectory() as directory:
            with patch(
                "scripts.archive_toobit_mark_prices.fetch_history",
                return_value=(partial, []),
            ):
                with self.assertRaisesRegex(
                    RuntimeError, "MARK_ARCHIVE_COVERAGE_INCOMPLETE"
                ):
                    collect_feed(
                        FakeSession([]), Path(directory),
                        "BTC_USDT_PERPETUAL", self.symbol, now_ms,
                    )
            self.assertFalse(list(Path(directory).rglob("*.csv")))

    def test_archive_is_idempotent_and_latest_timestamp_is_readable(self):
        candles = [
            {"time": self.base, "open": "100", "high": "102", "low": "99", "close": "101"},
            {"time": self.base + INTERVAL_MS, "open": "101", "high": "103", "low": "100", "close": "102"},
        ]
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.assertEqual(
                append_archive(root, "BTC_USDT_PERPETUAL", candles), 2
            )
            self.assertEqual(
                append_archive(root, "BTC_USDT_PERPETUAL", candles), 0
            )
            self.assertEqual(
                latest_archived_timestamp(root, "BTC_USDT_PERPETUAL"),
                self.base + INTERVAL_MS,
            )
            files = list((root / "BTC_USDT_PERPETUAL" / "15m").glob("*.csv"))
            with files[0].open(encoding="utf-8", newline="") as handle:
                self.assertEqual(len(list(csv.DictReader(handle))), 2)


    def test_archive_rejects_timestamp_conflicts_and_invalid_headers(self):
        candle = {"time": self.base, "open": "100", "high": "102",
                  "low": "99", "close": "101"}
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            append_archive(root, "BTC_USDT_PERPETUAL", [candle])
            conflict = dict(candle, close="100.5")
            with self.assertRaisesRegex(ValueError, "Conflicting archived mark candle"):
                append_archive(root, "BTC_USDT_PERPETUAL", [conflict])
            path = next(root.rglob("*.csv"))
            path.write_text("timestamp,open,high,low,close\n", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "Invalid archive header"):
                append_archive(root, "BTC_USDT_PERPETUAL", [candle])



if __name__ == "__main__":
    unittest.main()
