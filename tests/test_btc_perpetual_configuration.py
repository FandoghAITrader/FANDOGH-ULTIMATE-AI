import unittest
from unittest.mock import patch

from market_data import (
    MARKET_SYMBOLS,
    fetch_live_contract_price,
)


class BTCPerpetualConfigurationTests(unittest.TestCase):
    def test_btc_uses_toobit_usdt_perpetual_contract(self):
        self.assertEqual(
            MARKET_SYMBOLS["BTC/USD"],
            {"symbol": "BTC-SWAP-USDT", "source": "TOOBIT_PERPETUAL"},
        )

    def test_btc_live_contract_ticker_is_supported(self):
        now_ms = 1_800_000_000_000

        class FakeResponse:
            def raise_for_status(self):
                return None

            def json(self):
                return [{
                    "s": "BTC-SWAP-USDT",
                    "c": "65000.5",
                    "t": str(now_ms),
                }]

        with patch("market_data.SESSION.get", return_value=FakeResponse()):
            result = fetch_live_contract_price("BTC/USD", now_ms=now_ms)

        self.assertEqual(result["price"], 65000.5)
        self.assertEqual(result["symbol"], "BTC-SWAP-USDT")
        self.assertEqual(result["source"], "TOOBIT_PERPETUAL_LIVE_TICKER")

    def test_live_contract_ticker_rejects_unknown_market(self):
        with self.assertRaises(ValueError):
            fetch_live_contract_price("UNKNOWN/USD", now_ms=1_800_000_000_000)


if __name__ == "__main__":
    unittest.main()
