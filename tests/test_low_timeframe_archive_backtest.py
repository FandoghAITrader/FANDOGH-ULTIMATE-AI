import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd

from run_paper_backtest import (
    load_archived_low_timeframe_candles,
    ARCHIVE_MARKET_KEYS,
    merge_low_timeframe_history,
)


class LowTimeframeArchiveBacktestTests(unittest.TestCase):
    def setUp(self):
        self.interval = 300_000
        self.base = 1_800_000_000_000
        self.end = self.base + 3 * self.interval

    def frame(self, timestamps, close_offset=0):
        rows = []
        for index, timestamp in enumerate(timestamps):
            close = 11 + index + close_offset
            rows.append({
                "time": timestamp,
                "open": close - 1,
                "high": close + 1,
                "low": close - 2,
                "close": close,
                "volume": 5,
            })
        return pd.DataFrame(rows, columns=[
            "time", "open", "high", "low", "close", "volume"
        ])

    def test_merge_uses_archive_and_api_and_prefers_api_duplicates(self):
        archive = self.frame([self.base, self.base + self.interval])
        api = self.frame(
            [self.base + self.interval, self.base + 2 * self.interval],
            close_offset=100,
        )
        result = merge_low_timeframe_history(
            "BTC/USD", "5m", self.base, self.end, api, archive
        )
        self.assertEqual(
            result["time"].tolist(),
            [self.base, self.base + self.interval, self.base + 2 * self.interval],
        )
        self.assertEqual(result["close"].iloc[1], 111)

    def test_merge_fails_closed_when_any_expected_candle_is_missing(self):
        archive = self.frame([self.base])
        api = self.frame([self.base + 2 * self.interval])
        with self.assertRaisesRegex(ValueError, "ARCHIVE_COVERAGE_INCOMPLETE"):
            merge_low_timeframe_history(
                "BTC/USD", "5m", self.base, self.end, api, archive
            )

    def test_archive_loader_reads_only_requested_market_and_range(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            timestamp = self.base
            day = datetime.fromtimestamp(
                timestamp / 1000, timezone.utc
            ).strftime("%Y-%m-%d")
            folder = root / "BTC_USDT_PERPETUAL" / "5m"
            folder.mkdir(parents=True)
            self.frame([timestamp]).to_csv(
                folder / f"{day}.csv", index=False
            )
            other = root / "XAU_USDT_PERPETUAL" / "5m"
            other.mkdir(parents=True)
            self.frame([timestamp + self.interval]).to_csv(
                other / f"{day}.csv", index=False
            )
            result = load_archived_low_timeframe_candles(
                "BTC/USD", "5m", timestamp, timestamp, archive_root=root
            )
            self.assertEqual(result["time"].tolist(), [timestamp])

    def test_btc_archive_key_is_perpetual_not_spot(self):
        self.assertEqual(ARCHIVE_MARKET_KEYS["BTC/USD"], "BTC_USDT_PERPETUAL")

    def test_missing_archive_returns_empty_frame_without_fabrication(self):
        with tempfile.TemporaryDirectory() as directory:
            result = load_archived_low_timeframe_candles(
                "BTC/USD", "15m", self.base, self.end, archive_root=directory
            )
        self.assertTrue(result.empty)
        self.assertEqual(
            list(result.columns),
            ["time", "open", "high", "low", "close", "volume"],
        )

    def test_merge_rejects_unsupported_market_or_timeframe(self):
        empty = pd.DataFrame(columns=[
            "time", "open", "high", "low", "close", "volume"
        ])
        with self.assertRaises(ValueError):
            load_archived_low_timeframe_candles(
                "ETH/USD", "5m", self.base, self.end
            )
        with self.assertRaises(ValueError):
            merge_low_timeframe_history(
                "BTC/USD", "1h", self.base, self.end, empty, empty
            )


if __name__ == "__main__":
    unittest.main()
