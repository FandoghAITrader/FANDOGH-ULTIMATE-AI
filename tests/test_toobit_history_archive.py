import csv
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts.archive_toobit_history import (
    append_archive,
    BOOTSTRAP_DAYS,
    INTERVALS_MS,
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


class ToobitHistoryArchiveTests(unittest.TestCase):
    def test_normalize_sorts_deduplicates_and_discards_open_candle(self):
        interval = 300_000
        base = 1_800_000_000_000
        rows = [
            [base, "10", "12", "9", "11", "5"],
            [base - interval, "8", "10", "7", "9", "4"],
            [base, "10", "12", "9", "11", "5"],
            [base + interval, "11", "13", "10", "12", "6"],
        ]
        result = normalize_rows(rows, "5m", base + interval)
        self.assertEqual([row["time"] for row in result], [base - interval, base])

    def test_normalize_rejects_conflicting_duplicate_timestamp_rows(self):
        base = 1_800_000_000_000
        rows = [
            [base, "10", "12", "9", "11", "5"],
            [base, "10", "12", "9", "10.5", "5"],
        ]
        with self.assertRaisesRegex(ValueError, "Conflicting Toobit OHLCV rows"):
            normalize_rows(rows, "5m", base + 300_000)

    def test_one_minute_perpetual_ohlcv_is_supported_and_open_candle_is_discarded(self):
        interval = 60_000
        base = 1_800_000_000_000
        rows = [
            [base, "10", "12", "9", "11", "5"],
            [base + interval, "11", "13", "10", "12", "6"],
            [base + 2 * interval, "12", "14", "11", "13", "7"],
        ]
        result = normalize_rows(rows, "1m", base + 2 * interval)
        self.assertEqual([row["time"] for row in result], [base, base + interval])
        self.assertEqual(BOOTSTRAP_DAYS["1m"], 0.5)
        self.assertEqual(INTERVALS_MS["1m"], interval)

    def test_one_minute_incremental_archive_is_durable_and_gap_checked(self):
        interval = 60_000
        base = 1_800_000_000_000
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            append_archive(root, "BTC_USDT_PERPETUAL", "1m", [{
                "time": base, "open": "10", "high": "12", "low": "9",
                "close": "11", "volume": "5",
            }])
            next_candle = {
                "time": base + interval, "open": "11", "high": "13",
                "low": "10", "close": "12", "volume": "6",
            }
            following_candle = {
                "time": base + 2 * interval, "open": "12", "high": "14",
                "low": "11", "close": "13", "volume": "7",
            }
            with patch(
                "scripts.archive_toobit_history.fetch_history",
                return_value=[next_candle, following_candle],
            ):
                result = collect_feed(
                    FakeSession([]), root, "BTC_USDT_PERPETUAL",
                    "BTC-SWAP-USDT", "1m", base + 3 * interval,
                )
            self.assertEqual(result["status"], "ARCHIVED")
            self.assertEqual(result["downloaded"], 2)
            self.assertEqual(
                latest_archived_timestamp(root, "BTC_USDT_PERPETUAL", "1m"),
                base + 2 * interval,
            )


    def test_bootstrap_request_timestamps_are_integers_for_fractional_and_whole_days(self):
        now_ms = 1_800_000_000_000 + 123_456
        for interval in ("1m", "5m", "15m"):
            with self.subTest(interval=interval), tempfile.TemporaryDirectory() as directory:
                captured = {}

                def capture_fetch(session, symbol, requested_interval, start_ms, end_ms, request_now_ms):
                    captured.update(start_ms=start_ms, end_ms=end_ms, now_ms=request_now_ms)
                    return []

                with patch("scripts.archive_toobit_history.fetch_history", side_effect=capture_fetch):
                    with self.assertRaisesRegex(RuntimeError, "BOOTSTRAP_EMPTY"):
                        collect_feed(
                            FakeSession([]), Path(directory), "BTC_USDT_PERPETUAL",
                            "BTC-SWAP-USDT", interval, now_ms,
                        )

                self.assertIs(type(captured["start_ms"]), int)
                self.assertIs(type(captured["end_ms"]), int)
                self.assertIs(type(captured["now_ms"]), int)
                self.assertEqual(
                    captured["start_ms"] % INTERVALS_MS[interval], 0
                )

    def test_normalize_rejects_invalid_ohlc(self):
        base = 1_800_000_000_000
        with self.assertRaises(ValueError):
            normalize_rows([[base, "10", "9", "8", "11", "1"]],
                           "5m", base + 300_000)

    def test_fetch_history_pages_without_overlapping_or_skipping(self):
        interval = 300_000
        base = 1_800_000_000_000
        first = [
            [base, "10", "12", "9", "11", "5"],
            [base + interval, "11", "13", "10", "12", "6"],
        ]
        second = [[base + 2 * interval, "12", "14", "11", "13", "7"]]
        session = FakeSession([first, second])
        with patch("scripts.archive_toobit_history.PAGE_LIMIT", 2):
            result = fetch_history(
                session, "BTC-SWAP-USDT", "5m", base,
                base + 2 * interval, base + 4 * interval,
            )
        self.assertEqual(
            [row["time"] for row in result],
            [base, base + interval, base + 2 * interval],
        )
        self.assertEqual(session.calls[1]["startTime"], base + 2 * interval)

    def test_collect_feed_rejects_leading_gap_without_archiving_partial_rows(self):
        interval = 300_000
        now_ms = 1_800_000_000_000 + 6 * 86_400_000 + 123_456
        start_ms = ((now_ms - 6 * 86_400_000) // interval) * interval
        partial = [{
            "time": start_ms + interval,
            "open": "10", "high": "12", "low": "9",
            "close": "11", "volume": "5",
        }]
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            with patch("scripts.archive_toobit_history.fetch_history",
                       return_value=partial):
                with self.assertRaisesRegex(
                    RuntimeError, "ARCHIVE_COVERAGE_INCOMPLETE"
                ):
                    collect_feed(
                        FakeSession([]), root, "BTC_USDT_PERPETUAL", "BTCUSDT",
                        "5m", now_ms,
                    )
            self.assertFalse(list(root.rglob("*.csv")))

    def test_archive_is_idempotent_and_latest_timestamp_is_readable(self):
        base = 1_800_000_000_000
        candles = [
            {"time": base, "open": "10", "high": "12", "low": "9",
             "close": "11", "volume": "5"},
            {"time": base + 300_000, "open": "11", "high": "13", "low": "10",
             "close": "12", "volume": "6"},
        ]
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.assertEqual(append_archive(root, "BTC_USDT_SPOT", "5m", candles), 2)
            self.assertEqual(append_archive(root, "BTC_USDT_SPOT", "5m", candles), 0)
            self.assertEqual(
                latest_archived_timestamp(root, "BTC_USDT_SPOT", "5m"),
                base + 300_000,
            )
            files = list((root / "BTC_USDT_SPOT" / "5m").glob("*.csv"))
            with files[0].open(encoding="utf-8", newline="") as handle:
                self.assertEqual(len(list(csv.DictReader(handle))), 2)


    def test_archive_rejects_timestamp_conflicts_and_invalid_headers(self):
        base = 1_800_000_000_000
        candle = {"time": base, "open": "10", "high": "12", "low": "9",
                  "close": "11", "volume": "5"}
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            append_archive(root, "BTC_USDT_PERPETUAL", "5m", [candle])
            conflict = dict(candle, close="10.5")
            with self.assertRaisesRegex(ValueError, "Conflicting archived candle"):
                append_archive(root, "BTC_USDT_PERPETUAL", "5m", [conflict])
            path = next(root.rglob("*.csv"))
            path.write_text("timestamp,open,high,low,close,volume\n", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "Invalid archive header"):
                append_archive(root, "BTC_USDT_PERPETUAL", "5m", [candle])



if __name__ == "__main__":
    unittest.main()
