import unittest

from market_data import MARKET_SYMBOLS
from telegram_bot import TelegramBot


class BTCSpotConfigurationTests(unittest.TestCase):
    def test_btc_market_data_source_is_explicitly_spot(self):
        self.assertEqual(
            MARKET_SYMBOLS["BTC/USD"],
            {"symbol": "BTCUSDT", "source": "TOOBIT_SPOT"},
        )

    def test_btc_source_label_does_not_claim_perpetual(self):
        label = TelegramBot._format_source("BTC/USD", "TOOBIT_SPOT")
        self.assertIn("Spot", label)
        self.assertNotIn("Perpetual", label)


if __name__ == "__main__":
    unittest.main()
