import csv
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
import shutil

import pandas as pd

from walk_forward_backtest import WalkForwardBacktester


class FakeRiskEngine:
    max_risk_percent = 1.0

    def calculate(self, direction, entry, atr, account_balance, tick_size=None):
        return {
            "entry": entry,
            "stop_loss": entry - 1.0,
            "take_profits": [entry + 1.0, entry + 2.0, entry + 3.0],
            "risk_amount": account_balance * 0.01,
        }


def make_candles():
    start = 1_700_000_000_000
    rows = [(100,101,99,100)] * 3 + [
        (100,101.2,99.5,101),
        (101,102.2,100.5,102),
        (102,103.2,101.5,103),
        (103,103.5,102.5,103),
        (103,103.5,102.5,103),
    ]
    return pd.DataFrame([
        {"time":start+i*60_000,"open":row[0],"high":row[1],
         "low":row[2],"close":row[3],"volume":10.0}
        for i,row in enumerate(rows)
    ])


RULES = {
    "market": "BTC/USD",
    "symbol": "BTC-SWAP-USDT",
    "instrument_type": "USDT_PERPETUAL",
    "quantity_unit": "CONTRACTS",
    "lot_size_unit": "BASE_ASSET",
    "contract_multiplier": "0.001",
    "min_trade_precision": "0.1",
    "min_qty": "0.001",
    "max_qty": "1000",
    "underlying_step_size": "0.001",
    "min_notional": "0",
}


class WalkForwardOrderBookObservationTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.frame = make_candles()
        self.entry_time = int(self.frame.iloc[3]["time"])
        self.day = datetime.fromtimestamp(
            self.entry_time / 1000, tz=timezone.utc
        ).strftime("%Y-%m-%d")
        self.path = (
            self.root / "BTC_USDT_PERPETUAL" / "5m" / f"{self.day}.csv"
        )
        self.path.parent.mkdir(parents=True)

    def tearDown(self):
        shutil.rmtree(self.root)

    def write_snapshot(self, timestamp_ms):
        bid, ask = 99.9, 100.1
        mid = (bid + ask) / 2
        row = {
            "timestamp_ms": str(timestamp_ms),
            "timestamp_utc": datetime.fromtimestamp(
                timestamp_ms / 1000, tz=timezone.utc
            ).isoformat(),
            "market": "BTC/USD",
            "symbol": "BTC-SWAP-USDT",
            "best_bid": str(bid),
            "best_ask": str(ask),
            "mid_price": str(mid),
            "spread_bps": str((ask-bid)/mid*10_000),
            "quantity_unit": "UNVERIFIED_BY_PUBLIC_SPEC",
        }
        fields = list(row)
        with self.path.open("w", newline="", encoding="utf-8") as handle:
            writer = csv.DictWriter(handle, fieldnames=fields)
            writer.writeheader()
            writer.writerow(row)

    def run_backtest(self):
        def provider(history):
            return {"signal":"LONG","atr":1.0} if len(history)==3 else {"signal":"WAIT"}
        return WalkForwardBacktester(FakeRiskEngine()).run(
            self.frame, provider, "BTC/USD", "1m",
            warmup=3, test_window=5,
            trading_rules=RULES,
            cost_model={"fee_rate":0.0008,"slippage_bps":1.0,"source":"TEST"},
            orderbook_archive_root=self.root,
        )

    def test_prior_snapshot_is_attached_as_observation_not_fill(self):
        self.write_snapshot(self.entry_time - 60_000)
        trade = self.run_backtest()["trades"][0]
        observation = trade["entry_execution_observation"]
        self.assertEqual(observation["entry_quote_status"], "OK")
        self.assertEqual(observation["entry_quote_side"], "ASK")
        self.assertEqual(observation["entry_quote_price"], 100.1)
        self.assertEqual(observation["book_age_seconds"], 60.0)
        self.assertEqual(
            observation["observation_type"],
            "ENTRY_TOP_OF_BOOK_OBSERVATION_NOT_EXECUTION",
        )
        self.assertEqual(trade["entry"], 100.0)
        self.assertEqual(trade["status"], "CLOSED")

    def test_future_or_stale_quote_is_unavailable_and_does_not_change_trade(self):
        self.write_snapshot(self.entry_time + 1_000)
        trade = self.run_backtest()["trades"][0]
        self.assertEqual(
            trade["entry_execution_observation"]["entry_quote_status"],
            "UNAVAILABLE",
        )
        self.assertEqual(trade["entry"], 100.0)
        self.assertEqual(trade["status"], "CLOSED")

    def test_missing_archive_is_unavailable_not_a_backtest_failure(self):
        trade = self.run_backtest()["trades"][0]
        self.assertEqual(
            trade["entry_execution_observation"]["entry_quote_status"],
            "UNAVAILABLE",
        )
        self.assertEqual(trade["status"], "CLOSED")


if __name__ == "__main__":
    unittest.main()
