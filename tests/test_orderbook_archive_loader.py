import csv
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

from orderbook_archive_loader import load_orderbook_snapshot


class OrderBookArchiveLoaderTests(unittest.TestCase):
    def setUp(self):
        self.decision = 1_798_460_400_000
        self.snapshot_time = self.decision - 60_000
        self.root = Path(tempfile.mkdtemp())
        self.path = (
            self.root / "BTC_USDT_PERPETUAL" / "5m" / "2026-12-28.csv"
        )
        self.path.parent.mkdir(parents=True)
        self.row = {
            "timestamp_ms": str(self.snapshot_time),
            "timestamp_utc": datetime.fromtimestamp(
                self.snapshot_time / 1000, tz=timezone.utc
            ).isoformat(),
            "market": "BTC/USD",
            "symbol": "BTC-SWAP-USDT",
            "best_bid": "48151.7",
            "best_ask": "48151.8",
            "mid_price": "48151.75",
            "spread_bps": str((48151.8 - 48151.7) / 48151.75 * 10_000),
            "bid_levels_json": "[]",
            "ask_levels_json": "[]",
            "quantity_unit": "UNVERIFIED_BY_PUBLIC_SPEC",
        }
        self.fields = list(self.row)

    def tearDown(self):
        import shutil
        shutil.rmtree(self.root)

    def write_rows(self, rows):
        with self.path.open("w", newline="", encoding="utf-8") as handle:
            writer = csv.DictWriter(handle, fieldnames=self.fields)
            writer.writeheader()
            writer.writerows(rows)

    def test_returns_latest_prior_snapshot_with_exact_contract_provenance(self):
        older = dict(self.row, timestamp_ms=str(self.snapshot_time - 30_000))
        older["timestamp_utc"] = datetime.fromtimestamp(
            (self.snapshot_time - 30_000) / 1000, tz=timezone.utc
        ).isoformat()
        self.write_rows([older, self.row])
        result = load_orderbook_snapshot(self.root, "BTC/USD", self.decision)
        self.assertEqual(result["status"], "OK")
        self.assertEqual(result["contract_symbol"], "BTC-SWAP-USDT")
        self.assertEqual(result["book_time"], self.snapshot_time)
        self.assertEqual(result["book_age_seconds"], 60.0)
        self.assertEqual(result["book_source"], "TOOBIT_PERPETUAL_ORDER_BOOK_ARCHIVE")
        self.assertEqual(result["quantity_unit"], "UNVERIFIED_BY_PUBLIC_SPEC")
        self.assertFalse(result["quantity_unit_verified"])
        self.assertFalse(result["depth_impact_estimation_allowed"])

    def test_never_uses_future_or_stale_snapshot(self):
        future = dict(self.row, timestamp_ms=str(self.decision + 1_000))
        future["timestamp_utc"] = datetime.fromtimestamp(
            (self.decision + 1_000) / 1000, tz=timezone.utc
        ).isoformat()
        self.write_rows([future])
        result = load_orderbook_snapshot(self.root, "BTC/USD", self.decision)
        self.assertEqual(result["status"], "UNAVAILABLE")
        self.assertIsNone(result["book_time"])

        stale = dict(self.row, timestamp_ms=str(self.decision - 121_000))
        stale["timestamp_utc"] = datetime.fromtimestamp(
            (self.decision - 121_000) / 1000, tz=timezone.utc
        ).isoformat()
        self.write_rows([stale])
        result = load_orderbook_snapshot(self.root, "BTC/USD", self.decision)
        self.assertEqual(result["status"], "UNAVAILABLE")

    def test_rejects_spot_cross_market_and_unknown_quantity_provenance(self):
        self.write_rows([dict(self.row, symbol="BTCUSDT")])
        with self.assertRaisesRegex(ValueError, "instrument mismatch"):
            load_orderbook_snapshot(self.root, "BTC/USD", self.decision)
        self.write_rows([dict(self.row, quantity_unit="CONTRACTS")])
        with self.assertRaisesRegex(ValueError, "quantity-unit provenance"):
            load_orderbook_snapshot(self.root, "BTC/USD", self.decision)

    def test_rejects_inconsistent_spread_and_timestamp_partition(self):
        self.write_rows([dict(self.row, spread_bps="1.0")])
        with self.assertRaisesRegex(ValueError, "spread is inconsistent"):
            load_orderbook_snapshot(self.root, "BTC/USD", self.decision)
        bad = dict(self.row, timestamp_utc="2026-12-27T23:59:00+00:00")
        self.write_rows([bad])
        with self.assertRaisesRegex(ValueError, "daily partition"):
            load_orderbook_snapshot(self.root, "BTC/USD", self.decision)

    def test_xau_contract_is_separate_and_missing_data_is_explicit(self):
        result = load_orderbook_snapshot(self.root, "XAU/USD", self.decision)
        self.assertEqual(result["status"], "UNAVAILABLE")
        self.assertEqual(result["contract_symbol"], "XAU-SWAP-USDT")
        with self.assertRaisesRegex(ValueError, "Unsupported market"):
            load_orderbook_snapshot(self.root, "ETH/USD", self.decision)


if __name__ == "__main__":
    unittest.main()
