import unittest
from unittest.mock import patch

import market_data


class TestPerpetualFeedAllowlist(unittest.TestCase):
    def feed_calls(self):
        return [
            ("market rules", lambda: market_data.fetch_market_rules("BTC/USD")),
            ("tick size", lambda: market_data.fetch_market_tick_size("BTC/USD")),
            ("live ticker", lambda: market_data.fetch_live_contract_price("BTC/USD")),
            ("mark price", lambda: market_data.fetch_live_mark_price("BTC/USD")),
            ("order-book depth", lambda: market_data.fetch_live_order_book_depth("BTC/USD")),
            ("best bid ask", lambda: market_data.fetch_live_best_bid_ask("BTC/USD")),
            ("current funding", lambda: market_data.fetch_current_funding_rate("BTC/USD")),
            ("historical funding", lambda: market_data.fetch_historical_funding_rates("BTC/USD", 1, 2)),
            ("historical mark", lambda: market_data.fetch_historical_mark_prices("BTC/USD", 1, 2)),
            ("archived mark", lambda: market_data.load_archived_mark_price_history("BTC/USD", 1, 2)),
            ("live candles", lambda: market_data.fetch_toobit("BTC/USD")),
            ("historical candles", lambda: market_data.fetch_historical_toobit("BTC/USD", "1h", 1, 2)),
        ]

    def assert_every_feed_fails_closed(self, invalid_config):
        with patch.dict(market_data.MARKET_SYMBOLS, {"BTC/USD": invalid_config}):
            with patch.object(market_data, "_get_historical_page") as historical:
                with patch.object(market_data.SESSION, "get") as direct:
                    for name, call in self.feed_calls():
                        with self.subTest(feed=name):
                            with self.assertRaisesRegex(
                                ValueError, "exact approved Toobit USDT perpetual"
                            ):
                                call()
                    historical.assert_not_called()
                    direct.assert_not_called()

    def test_spot_source_is_rejected_by_every_market_feed_before_network(self):
        self.assert_every_feed_fails_closed({
            "symbol": "BTC-SWAP-USDT",
            "source": "TOOBIT_SPOT",
        })

    def test_spot_symbol_is_rejected_even_if_source_label_claims_perpetual(self):
        self.assert_every_feed_fails_closed({
            "symbol": "BTCUSDT",
            "source": "TOOBIT_PERPETUAL",
        })

    def test_exact_approved_perpetual_symbols_are_configured(self):
        self.assertEqual(
            market_data.require_perpetual_market_config("BTC/USD")["symbol"],
            "BTC-SWAP-USDT",
        )
        self.assertEqual(
            market_data.require_perpetual_market_config("XAU/USD")["symbol"],
            "XAU-SWAP-USDT",
        )


if __name__ == "__main__":
    unittest.main()
