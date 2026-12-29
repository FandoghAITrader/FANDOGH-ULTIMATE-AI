import tempfile
import unittest
from pathlib import Path

from run_paper_backtest import (
    ARCHIVE_MARKET_KEYS,
    load_archived_low_timeframe_candles,
)


class LegacySpotArchiveQuarantineTests(unittest.TestCase):
    def test_historical_loader_ignores_spot_archive_even_when_present(self):
        self.assertEqual(ARCHIVE_MARKET_KEYS, {
            "BTC/USD": "BTC_USDT_PERPETUAL",
            "XAU/USD": "XAU_USDT_PERPETUAL",
        })
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            spot = root / "BTC_USDT_SPOT" / "5m"
            spot.mkdir(parents=True)
            (spot / "2026-12-29.csv").write_text(
                "time,open,high,low,close,volume\n"
                "1798500000000,100,101,99,100,10\n",
                encoding="utf-8",
            )

            start_ms = 1_798_500_000_000
            end_ms = start_ms + 300_000
            result = load_archived_low_timeframe_candles(
                "BTC/USD", "5m", start_ms, end_ms, archive_root=root
            )
            self.assertTrue(result.empty)

    def test_perpetual_archive_is_selected_without_falling_back_to_spot(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            spot = root / "BTC_USDT_SPOT" / "5m"
            perp = root / "BTC_USDT_PERPETUAL" / "5m"
            spot.mkdir(parents=True)
            perp.mkdir(parents=True)
            stamp = 1_798_500_000_000
            header = "time,open,high,low,close,volume\n"
            (spot / "2026-12-29.csv").write_text(
                header + f"{stamp},100,101,99,100,10\n", encoding="utf-8"
            )
            (perp / "2026-12-29.csv").write_text(
                header + f"{stamp},200,201,199,200,20\n", encoding="utf-8"
            )

            result = load_archived_low_timeframe_candles(
                "BTC/USD", "5m", stamp, stamp + 300_000, archive_root=root
            )
            self.assertEqual(len(result), 1)
            self.assertEqual(float(result.iloc[0]["close"]), 200.0)


if __name__ == "__main__":
    unittest.main()
