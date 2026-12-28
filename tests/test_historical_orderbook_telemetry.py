import csv
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

from historical_orderbook_telemetry import (
    observe_historical_entry_quote,
    summarize_historical_entry_quotes,
)


class HistoricalOrderBookTelemetryTests(unittest.TestCase):
    def setUp(self):
        self.entry_time = 1_798_460_400_000
        self.book_time = self.entry_time - 60_000
        self.root = Path(tempfile.mkdtemp())
        self.path = (
            self.root / "BTC_USDT_PERPETUAL" / "5m" / "2026-12-28.csv"
        )
        self.path.parent.mkdir(parents=True)
        self.row = {
            "timestamp_ms": str(self.book_time),
            "timestamp_utc": datetime.fromtimestamp(
                self.book_time / 1000, tz=timezone.utc
            ).isoformat(),
            "market": "BTC/USD",
            "symbol": "BTC-SWAP-USDT",
            "best_bid": "64999",
            "best_ask": "65001",
            "mid_price": "65000",
            "spread_bps": str(2 / 65000 * 10000),
            "bid_levels_json": "[]",
            "ask_levels_json": "[]",
            "quantity_unit": "UNVERIFIED_BY_PUBLIC_SPEC",
        }
        self.fields = list(self.row)
        self.trade = {
            "status": "CLOSED",
            "direction": "LONG",
            "entry": 65000,
            "entry_candle_time": self.entry_time,
            "position_size": {
                "quantity": 10,
                "quantity_unit": "CONTRACTS",
                "underlying_quantity": 0.01,
                "contract_multiplier": 0.001,
                "symbol": "BTC-SWAP-USDT",
                "instrument_type": "USDT_PERPETUAL",
            },
        }
        self.rules = {
            "symbol": "BTC-SWAP-USDT",
            "instrument_type": "USDT_PERPETUAL",
            "contract_multiplier": 0.001,
        }

    def tearDown(self):
        import shutil
        shutil.rmtree(self.root)

    def write_rows(self, rows):
        with self.path.open("w", newline="", encoding="utf-8") as handle:
            writer = csv.DictWriter(handle, fieldnames=self.fields)
            writer.writeheader()
            writer.writerows(rows)

    def test_long_uses_archived_ask_and_is_observation_not_fill(self):
        self.write_rows([self.row])
        result = observe_historical_entry_quote(
            self.trade, "BTC/USD", self.rules,
            {"fee_rate": 0.0008, "source": "TEST_EXPLICIT_FEE"},
            archive_root=self.root,
        )
        self.assertEqual(result["status"], "QUOTE_OBSERVED")
        self.assertEqual(result["entry_quote_side"], "ASK")
        self.assertEqual(result["entry_quote_price"], 65001)
        self.assertEqual(result["book_time"], self.book_time)
        self.assertEqual(result["book_age_seconds"], 60)
        self.assertFalse(result["quote_is_execution_fill"])
        self.assertEqual(result["execution_cost_status"], "ENTRY_SPREAD_AND_CONFIGURED_FEE")
        self.assertEqual(result["depth_impact_status"], "WITHHELD_UNVERIFIED_DEPTH_QUANTITY_UNIT")

    def test_short_uses_bid_and_never_uses_future_quote(self):
        self.write_rows([self.row])
        trade = dict(self.trade, direction="SHORT")
        result = observe_historical_entry_quote(
            trade, "BTC/USD", self.rules, archive_root=self.root
        )
        self.assertEqual(result["entry_quote_side"], "BID")
        self.assertEqual(result["entry_quote_price"], 64999)

        future = dict(self.row, timestamp_ms=str(self.entry_time + 1000))
        future["timestamp_utc"] = datetime.fromtimestamp(
            (self.entry_time + 1000) / 1000, tz=timezone.utc
        ).isoformat()
        self.write_rows([future])
        result = observe_historical_entry_quote(
            self.trade, "BTC/USD", self.rules, archive_root=self.root
        )
        self.assertEqual(result["status"], "UNAVAILABLE")
        self.assertEqual(result["reason"], "NO_PRIOR_SNAPSHOT_WITHIN_TOLERANCE")

    def test_stale_missing_and_wrong_contract_fail_closed(self):
        stale = dict(self.row, timestamp_ms=str(self.entry_time - 121_000))
        stale["timestamp_utc"] = datetime.fromtimestamp(
            (self.entry_time - 121_000) / 1000, tz=timezone.utc
        ).isoformat()
        self.write_rows([stale])
        result = observe_historical_entry_quote(
            self.trade, "BTC/USD", self.rules, archive_root=self.root
        )
        self.assertEqual(result["status"], "UNAVAILABLE")

        self.write_rows([dict(self.row, symbol="BTCUSDT")])
        result = observe_historical_entry_quote(
            self.trade, "BTC/USD", self.rules, archive_root=self.root
        )
        self.assertEqual(result["status"], "UNAVAILABLE")
        self.assertEqual(result["reason"], "ORDERBOOK_ARCHIVE_INVALID")

    def test_incomplete_trade_is_explicitly_unavailable(self):
        result = observe_historical_entry_quote(
            {"status": "REJECTED"}, "BTC/USD", self.rules,
            archive_root=self.root,
        )
        self.assertEqual(result["status"], "UNAVAILABLE")
        self.assertEqual(result["reason"], "POSITION_SIZE_UNAVAILABLE")

    def test_summary_does_not_claim_fill_or_profitability(self):
        self.write_rows([self.row])
        trade = dict(self.trade)
        trade["entry_quote_observation"] = observe_historical_entry_quote(
            trade, "BTC/USD", self.rules, archive_root=self.root
        )
        summary = summarize_historical_entry_quotes([trade, {
            "entry_quote_observation": {
                "status": "UNAVAILABLE", "reason": "NO_PRIOR_SNAPSHOT_WITHIN_TOLERANCE"
            }
        }])
        self.assertEqual(summary["quotes_observed"], 1)
        self.assertEqual(summary["quotes_unavailable"], 1)
        self.assertFalse(summary["quote_is_execution_fill"])
        self.assertFalse(summary["pnl_or_fill_model_changed"])
        self.assertEqual(summary["depth_impact_status"], "WITHHELD_UNVERIFIED_DEPTH_QUANTITY_UNIT")


if __name__ == "__main__":
    unittest.main()
