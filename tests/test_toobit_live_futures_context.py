import unittest
from unittest.mock import patch

import pandas as pd

from market_data import (
    INTERVALS,
    fetch_current_funding_rate,
    fetch_live_best_bid_ask,
    fetch_live_order_book_depth,
    fetch_live_mark_price,
    fetch_market_data,
)
from performance_engine import PerformanceEngine


class FakeResponse:
    def __init__(self, payload):
        self.payload = payload
        self.status_code = 200
        self.headers = {}

    def raise_for_status(self):
        return None

    def json(self):
        return self.payload


class ToobitLiveFuturesContextTests(unittest.TestCase):
    def setUp(self):
        self.now = 2_000_000_000_000
        self.symbol = "BTC-SWAP-USDT"

    def test_fresh_mark_price_is_returned_with_perpetual_source(self):
        with patch(
            "market_data._get_historical_page",
            return_value=FakeResponse({
                "symbolId": self.symbol,
                "price": "65000.25",
                "time": str(self.now - 10_000),
            }),
        ) as get:
            result = fetch_live_mark_price("BTC/USD", now_ms=self.now)

        self.assertEqual(result["symbol"], self.symbol)
        self.assertEqual(result["price"], 65000.25)
        self.assertEqual(result["source"], "TOOBIT_PERPETUAL_MARK_PRICE")
        self.assertEqual(get.call_args.args[0], {"symbol": self.symbol})
        self.assertIn("/quote/v1/markPrice", get.call_args.kwargs["url"])

    def test_stale_mark_price_is_rejected(self):
        with patch(
            "market_data._get_historical_page",
            return_value=FakeResponse({
                "symbolId": self.symbol,
                "price": "65000.25",
                "time": str(self.now - 121_000),
            }),
        ):
            with self.assertRaisesRegex(ValueError, "stale"):
                fetch_live_mark_price("BTC/USD", now_ms=self.now)

    def test_mark_price_symbol_mismatch_is_rejected(self):
        with patch(
            "market_data._get_historical_page",
            return_value=FakeResponse({
                "symbolId": "BTCUSDT",
                "price": "65000.25",
                "time": str(self.now),
            }),
        ):
            with self.assertRaisesRegex(ValueError, "symbol"):
                fetch_live_mark_price("BTC/USD", now_ms=self.now)


    def test_best_bid_ask_quote_and_spread_are_validated(self):
        with patch(
            "market_data._get_historical_page",
            return_value=FakeResponse([{
                "s": self.symbol, "b": "64999.0", "bq": "2.5",
                "a": "65001.0", "aq": "3.0", "t": str(self.now - 2_000),
            }]),
        ) as get:
            result = fetch_live_best_bid_ask("BTC/USD", now_ms=self.now)
        self.assertEqual(result["best_bid"], 64999.0)
        self.assertEqual(result["best_ask"], 65001.0)
        self.assertEqual(result["best_bid_quantity"], 2.5)
        self.assertEqual(result["best_ask_quantity"], 3.0)
        self.assertAlmostEqual(result["spread_bps"], (2.0 / 65000.0) * 10_000.0)
        self.assertEqual(result["source"], "TOOBIT_PERPETUAL_BEST_BID_ASK")
        self.assertIn("/quote/v1/contract/ticker/bookTicker", get.call_args.kwargs["url"])

    def test_best_bid_ask_rejects_crossed_or_invalid_book(self):
        with patch(
            "market_data._get_historical_page",
            return_value=FakeResponse([{
                "s": self.symbol, "b": "65002.0", "bq": "2.5",
                "a": "65001.0", "aq": "3.0", "t": str(self.now),
            }]),
        ):
            with self.assertRaisesRegex(ValueError, "Invalid Toobit best bid/ask"):
                fetch_live_best_bid_ask("BTC/USD", now_ms=self.now)

    def test_best_bid_ask_rejects_stale_quote(self):
        with patch(
            "market_data._get_historical_page",
            return_value=FakeResponse([{
                "s": self.symbol, "b": "64999.0", "bq": "2.5",
                "a": "65001.0", "aq": "3.0", "t": str(self.now - 121_000),
            }]),
        ):
            with self.assertRaisesRegex(ValueError, "stale"):
                fetch_live_best_bid_ask("BTC/USD", now_ms=self.now)


    def test_depth_snapshot_computes_five_and_twenty_level_imbalance(self):
        bids = [[str(100.0 - i * 0.1), "2.0"] for i in range(20)]
        asks = [[str(100.2 + i * 0.1), "1.0"] for i in range(20)]
        with patch("market_data._get_historical_page", return_value=FakeResponse({
            "t": str(self.now - 2_000), "b": bids, "a": asks,
        })) as get:
            result = fetch_live_order_book_depth("BTC/USD", now_ms=self.now, limit=20)
        self.assertEqual(result["bid_quantity_5"], 10.0)
        self.assertEqual(result["ask_quantity_5"], 5.0)
        self.assertAlmostEqual(result["imbalance_5"], 1.0 / 3.0)
        self.assertEqual(result["bid_quantity_20"], 40.0)
        self.assertEqual(result["ask_quantity_20"], 20.0)
        self.assertAlmostEqual(result["imbalance_20"], 1.0 / 3.0)
        self.assertEqual(result["source"], "TOOBIT_USDT_PERPETUAL_ORDER_BOOK_DEPTH")
        self.assertEqual(get.call_args.args[0], {"symbol": self.symbol, "limit": 20})
        self.assertIn("/quote/v1/depth", get.call_args.kwargs["url"])

    def test_depth_snapshot_rejects_stale_or_unsorted_book(self):
        bids = [[str(100.0 - i * 0.1), "2.0"] for i in range(20)]
        asks = [[str(100.2 + i * 0.1), "1.0"] for i in range(20)]
        with patch("market_data._get_historical_page", return_value=FakeResponse({
            "t": str(self.now - 121_000), "b": bids, "a": asks,
        })):
            with self.assertRaisesRegex(ValueError, "stale"):
                fetch_live_order_book_depth("BTC/USD", now_ms=self.now)
        unsorted = list(bids)
        unsorted[0], unsorted[1] = unsorted[1], unsorted[0]
        with patch("market_data._get_historical_page", return_value=FakeResponse({
            "t": str(self.now), "b": unsorted, "a": asks,
        })):
            with self.assertRaisesRegex(ValueError, "not sorted"):
                fetch_live_order_book_depth("BTC/USD", now_ms=self.now)

    def test_current_funding_rate_is_validated_and_returned(self):
        with patch(
            "market_data._get_historical_page",
            return_value=FakeResponse([{
                "symbol": self.symbol,
                "rate": "0.0001",
                "period": "8H",
                "nextFundingTime": str(self.now + 3_600_000),
                "fundingRateCap": "0.003",
                "fundingRateFloor": "-0.003",
            }]),
        ) as get:
            result = fetch_current_funding_rate("BTC/USD", now_ms=self.now)

        self.assertEqual(result["rate"], 0.0001)
        self.assertEqual(result["period"], "8H")
        self.assertEqual(result["period_ms"], 8 * 3_600_000)
        self.assertEqual(result["next_funding_time"], self.now + 3_600_000)
        self.assertEqual(result["source"], "TOOBIT_CURRENT_PERPETUAL_FUNDING_RATE")
        self.assertIn("/api/v1/futures/fundingRate", get.call_args.kwargs["url"])

    def test_current_funding_outside_exchange_cap_is_rejected(self):
        with patch(
            "market_data._get_historical_page",
            return_value=FakeResponse([{
                "symbol": self.symbol,
                "rate": "0.004",
                "period": "8H",
                "nextFundingTime": str(self.now + 3_600_000),
                "fundingRateCap": "0.003",
                "fundingRateFloor": "-0.003",
            }]),
        ):
            with self.assertRaisesRegex(ValueError, "funding values"):
                fetch_current_funding_rate("BTC/USD", now_ms=self.now)

    def test_expired_next_funding_time_is_rejected(self):
        with patch(
            "market_data._get_historical_page",
            return_value=FakeResponse([{
                "symbol": self.symbol,
                "rate": "0.0001",
                "period": "8H",
                "nextFundingTime": str(self.now - 1),
                "fundingRateCap": "0.003",
                "fundingRateFloor": "-0.003",
            }]),
        ):
            with self.assertRaisesRegex(ValueError, "not in the future"):
                fetch_current_funding_rate("BTC/USD", now_ms=self.now)

    def test_market_data_attaches_mark_and_funding_context_for_both_perpetuals(self):
        interval_ms = INTERVALS["15m"]
        last_open = (self.now // interval_ms) * interval_ms - interval_ms
        candles = pd.DataFrame([{
            "time": last_open,
            "open": 100.0,
            "high": 102.0,
            "low": 99.0,
            "close": 101.0,
            "volume": 10.0,
        }])
        rules = {
            "symbol": self.symbol,
            "instrument_type": "USDT_PERPETUAL",
            "contract_multiplier": "0.001",
            "tick_size": "0.1",
        }
        live = {
            "price": 101.0, "time": self.now, "age_seconds": 0.0,
            "source": "TOOBIT_PERPETUAL_LIVE_TICKER", "symbol": self.symbol,
        }
        mark = {
            "price": 100.9, "time": self.now, "age_seconds": 0.0,
            "source": "TOOBIT_PERPETUAL_MARK_PRICE", "symbol": self.symbol,
        }
        funding = {
            "rate": 0.0001, "period": "8H", "period_ms": 28_800_000,
            "next_funding_time": self.now + 3_600_000,
            "funding_rate_cap": 0.003, "funding_rate_floor": -0.003,
            "retrieved_at": self.now,
            "source": "TOOBIT_CURRENT_PERPETUAL_FUNDING_RATE",
            "symbol": self.symbol,
        }
        with patch("market_data.time.time", return_value=self.now / 1000):
            with patch("market_data.fetch_interval", return_value=candles):
                with patch("market_data.fetch_market_rules", return_value=rules):
                    with patch("market_data.fetch_timeframes", return_value={"15m": []}):
                        with patch("market_data.fetch_live_contract_price", return_value=live):
                            with patch("market_data.fetch_live_mark_price", return_value=mark):
                                with patch("market_data.fetch_live_best_bid_ask", return_value={
                                    "best_bid": 100.8, "best_ask": 101.0,
                                    "best_bid_quantity": 2.0, "best_ask_quantity": 3.0,
                                    "mid_price": 100.9, "spread_bps": 19.8216,
                                    "time": self.now, "age_seconds": 0.0,
                                    "source": "TOOBIT_PERPETUAL_BEST_BID_ASK",
                                    "symbol": self.symbol,
                                }):
                                    with patch("market_data.fetch_live_order_book_depth", return_value={
                                        "bid_quantity_5": 10.0, "ask_quantity_5": 5.0,
                                        "imbalance_5": 1.0 / 3.0, "bid_quantity_20": 40.0,
                                        "ask_quantity_20": 20.0, "imbalance_20": 1.0 / 3.0,
                                        "levels_received": 20, "time": self.now,
                                        "age_seconds": 0.0,
                                        "source": "TOOBIT_USDT_PERPETUAL_ORDER_BOOK_DEPTH",
                                        "symbol": self.symbol,
                                    }):
                                        with patch("market_data.fetch_current_funding_rate", return_value=funding):
                                            result = fetch_market_data()

        for market in ("BTC/USD", "XAU/USD"):
            self.assertEqual(result[market]["status"], "OK")
            self.assertEqual(result[market]["mark_price"], 100.9)
            self.assertAlmostEqual(result[market]["mark_basis_bps"], (101.0 / 100.9 - 1.0) * 10_000.0)
            self.assertAlmostEqual(result[market]["spread_bps"], 19.8216, places=3)
            self.assertAlmostEqual(result[market]["depth_imbalance_5"], 1.0 / 3.0)
            self.assertAlmostEqual(result[market]["depth_imbalance_20"], 1.0 / 3.0)
            self.assertEqual(result[market]["best_bid"], 100.8)
            self.assertEqual(result[market]["best_ask"], 101.0)
            self.assertEqual(result[market]["funding_rate"], 0.0001)
            self.assertEqual(result[market]["funding_period"], "8H")

    def test_mark_or_funding_unavailable_is_not_replaced_or_fatal_to_candle_data(self):
        interval_ms = INTERVALS["15m"]
        last_open = (self.now // interval_ms) * interval_ms - interval_ms
        candles = pd.DataFrame([{
            "time": last_open, "open": 100.0, "high": 102.0,
            "low": 99.0, "close": 101.0, "volume": 10.0,
        }])
        rules = {
            "symbol": self.symbol, "instrument_type": "USDT_PERPETUAL",
            "contract_multiplier": "0.001", "tick_size": "0.1",
        }
        live = {
            "price": 101.0, "time": self.now, "age_seconds": 0.0,
            "source": "TOOBIT_PERPETUAL_LIVE_TICKER", "symbol": self.symbol,
        }
        with patch("market_data.time.time", return_value=self.now / 1000):
            with patch("market_data.fetch_interval", return_value=candles):
                with patch("market_data.fetch_market_rules", return_value=rules):
                    with patch("market_data.fetch_timeframes", return_value={"15m": []}):
                        with patch("market_data.fetch_live_contract_price", return_value=live):
                            with patch("market_data.fetch_live_mark_price", side_effect=ValueError("offline")):
                                with patch("market_data.fetch_live_best_bid_ask", side_effect=ValueError("offline")):
                                    with patch("market_data.fetch_live_order_book_depth", side_effect=ValueError("offline")):
                                        with patch("market_data.fetch_current_funding_rate", side_effect=ValueError("offline")):
                                            result = fetch_market_data()

        for market in ("BTC/USD", "XAU/USD"):
            self.assertEqual(result[market]["status"], "OK")
            self.assertIsNone(result[market]["mark_price"])
            self.assertIsNone(result[market]["funding_rate"])
            self.assertIsNone(result[market]["spread_bps"])
            self.assertIsNone(result[market]["depth_imbalance_5"])
            self.assertIsNone(result[market]["depth_imbalance_20"])
            self.assertIn("book_error", result[market])
            self.assertIn("depth_error", result[market])
            self.assertIn("mark_price_error", result[market])
            self.assertIn("funding_error", result[market])

    def test_perpetual_context_fields_are_persistable(self):
        context = {
            "contract_symbol": "BTC-SWAP-USDT",
            "instrument_type": "USDT_PERPETUAL",
            "contract_multiplier": 0.001,
            "mark_price": 65000.0,
            "mark_price_time": self.now,
            "mark_price_age_seconds": 2.0,
            "mark_price_source": "TOOBIT_PERPETUAL_MARK_PRICE",
            "mark_basis_bps": 12.5,
            "best_bid": 64999.0,
            "best_ask": 65001.0,
            "best_bid_quantity": 2.5,
            "best_ask_quantity": 3.0,
            "book_mid_price": 65000.0,
            "spread_bps": 0.30769,
            "book_time": self.now,
            "book_age_seconds": 2.0,
            "book_source": "TOOBIT_PERPETUAL_BEST_BID_ASK",
            "depth_bid_quantity_5": 10.0,
            "depth_ask_quantity_5": 5.0,
            "depth_imbalance_5": 1.0 / 3.0,
            "depth_bid_quantity_20": 40.0,
            "depth_ask_quantity_20": 20.0,
            "depth_imbalance_20": 1.0 / 3.0,
            "depth_levels_received": 20,
            "depth_time": self.now,
            "depth_age_seconds": 2.0,
            "depth_source": "TOOBIT_USDT_PERPETUAL_ORDER_BOOK_DEPTH",
            "funding_rate": 0.0001,
            "funding_period": "8H",
            "funding_period_ms": 28_800_000,
            "next_funding_time": self.now + 3_600_000,
            "funding_rate_cap": 0.003,
            "funding_rate_floor": -0.003,
            "funding_retrieved_at": self.now,
            "funding_source": "TOOBIT_CURRENT_PERPETUAL_FUNDING_RATE",
        }
        self.assertEqual(PerformanceEngine.sanitize_market_context(context), context)


if __name__ == "__main__":
    unittest.main()
