import unittest

from market_data import MARKET_SYMBOLS
from telegram_bot import TelegramBot


class BTCPerpetualConfigurationTests(unittest.TestCase):
    def test_btc_market_data_source_is_toobit_perpetual(self):
        self.assertEqual(
            MARKET_SYMBOLS["BTC/USD"],
            {"symbol": "BTC-SWAP-USDT", "source": "TOOBIT_PERPETUAL"},
        )

    def test_btc_source_label_discloses_perpetual(self):
        label = TelegramBot._format_source("BTC/USD", MARKET_SYMBOLS["BTC/USD"]["source"])
        self.assertIn("Perpetual", label)
        self.assertNotIn("Spot", label)


if __name__ == "__main__":
    unittest.main()
