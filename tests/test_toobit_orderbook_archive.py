import json
import tempfile
import unittest
from pathlib import Path

from scripts.archive_toobit_orderbook import append_snapshot, normalize_snapshot


class ToobitOrderBookArchiveTests(unittest.TestCase):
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


if __name__ == "__main__":
    unittest.main()
