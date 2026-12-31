import unittest
from unittest.mock import patch

import pandas as pd

import run_cycle


class MarketSummaryTimeframeLabelTests(unittest.TestCase):
    def test_market_summary_labels_main_candle_as_fifteen_minutes(self):
        candles = pd.DataFrame([
            {
                "time": 1_798_324_800_000,
                "open": 100.0,
                "high": 102.0,
                "low": 99.0,
                "close": 101.0,
                "volume": 10.0,
            }
        ])

        class FakeBot:
            @staticmethod
            def normalize_candles(_raw):
                return candles

        indicators = {
            "price": 101.0,
            "ema20": 100.0,
            "ema50": 99.0,
            "rsi": 55.0,
            "adx": 20.0,
        }

        item = {
            "status": "OK",
            "candles": candles,
            "age_minutes": 2.0,
            "data_source": "TOOBIT_PERPETUAL",
            "source_symbol": "BTC-SWAP-USDT",
            "trading_rules": {
                "market": "BTC/USD",
                "symbol": "BTC-SWAP-USDT",
                "instrument_type": "USDT_PERPETUAL",
                "quantity_unit": "CONTRACTS",
                "lot_size_unit": "BASE_ASSET",
                "contract_multiplier": "0.001",
            },
        }

        with patch.object(
            run_cycle.TechnicalIndicators,
            "calculate",
            return_value=indicators,
        ), patch.object(
            run_cycle,
            "opportunity_summary",
            return_value="",
        ):
            report = run_cycle.market_summary(
                "BTC/USD",
                item,
                FakeBot(),
            )

        self.assertIn("آخرین کندل بسته‌شده ۱۵ دقیقه‌ای", report)
        self.assertNotIn("آخرین کندل ۱ ساعته", report)

    def test_market_summary_rejects_spot_data(self):
        item = {
            "status": "OK",
            "candles": candles if False else [],
            "data_source": "TOOBIT_SPOT",
            "source_symbol": "BTCUSDT",
        }
        report = run_cycle.market_summary("BTC/USD", item, object())
        self.assertIn("داده فیوچرز تأیید نشد", report)


if __name__ == "__main__":
    unittest.main(verbosity=2)
