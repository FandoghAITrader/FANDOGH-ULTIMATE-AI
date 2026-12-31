import unittest

import pandas as pd

from run_cycle import latest_market_price


class LatestMarketPriceFreshnessTests(unittest.TestCase):
    NOW_MS = 1_798_390_800_000

    class Bot:
        @staticmethod
        def normalize_candles(raw):
            return pd.DataFrame(raw)

    def item(self, age_minutes=10, *, interval="15m", timestamp=None):
        interval_ms = 900_000
        candle_open = (
            self.NOW_MS - interval_ms - int(age_minutes * 60_000)
            if timestamp is None else timestamp
        )
        candles = [
            {"time": candle_open, "close": 100.0}
            for _ in range(250)
        ]
        return {
            "status": "OK",
            "main_interval": interval,
            "candles": candles,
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

    def test_fresh_closed_candle_is_reportable(self):
        item = self.item(age_minutes=10)
        price, candle_time = latest_market_price(
            item, self.Bot(), now_ms=self.NOW_MS
        )
        self.assertEqual(price, 100.0)
        self.assertEqual(candle_time, self.NOW_MS - 1_500_000)

    def test_stale_candle_is_not_reportable_even_if_status_says_ok(self):
        item = self.item(age_minutes=21)
        self.assertEqual(
            latest_market_price(item, self.Bot(), now_ms=self.NOW_MS),
            (None, None),
        )

    def test_future_candle_is_not_reportable(self):
        item = self.item(timestamp=self.NOW_MS + 60_000)
        self.assertEqual(
            latest_market_price(item, self.Bot(), now_ms=self.NOW_MS),
            (None, None),
        )

    def test_missing_candle_timestamp_fails_closed(self):
        item = self.item()
        for candle in item["candles"]:
            candle.pop("time")
        self.assertEqual(
            latest_market_price(item, self.Bot(), now_ms=self.NOW_MS),
            (None, None),
        )

    def test_non_finite_or_non_positive_price_is_not_reportable(self):
        item = self.item()
        item["candles"][-1]["close"] = float("nan")
        self.assertEqual(
            latest_market_price(item, self.Bot(), now_ms=self.NOW_MS),
            (None, None),
        )

    def test_wrong_logical_market_fails_closed_even_with_valid_btc_contract(self):
        item = self.item()
        self.assertEqual(
            latest_market_price(item, self.Bot(), now_ms=self.NOW_MS, market="XAU/USD"),
            (None, None),
        )

    def test_wrong_rules_market_fails_closed_when_market_is_inferred(self):
        item = self.item()
        item["trading_rules"]["market"] = "XAU/USD"
        self.assertEqual(
            latest_market_price(item, self.Bot(), now_ms=self.NOW_MS),
            (None, None),
        )

    def test_unknown_interval_fails_closed(self):
        item = self.item(interval="2h")
        self.assertEqual(
            latest_market_price(item, self.Bot(), now_ms=self.NOW_MS),
            (None, None),
        )


if __name__ == "__main__":
    unittest.main()
