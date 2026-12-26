import unittest

from run_cycle import market_instrument_label


class MarketInstrumentLabelTests(unittest.TestCase):

    def test_btc_label_discloses_usdt_perpetual_contract(self):
        label = market_instrument_label("BTC/USD", "TOOBIT_PERPETUAL", "BTC-SWAP-USDT")
        self.assertIn("BTC-SWAP-USDT", label)
        self.assertIn("USDT", label)
        self.assertIn("قرارداد دائمی", label)

    def test_gold_label_discloses_perpetual_contract(self):
        label = market_instrument_label("XAU/USD", "TOOBIT_PERPETUAL", "XAU-SWAP-USDT")
        self.assertIn("XAU-SWAP-USDT", label)
        self.assertIn("قرارداد دائمی", label)
        self.assertIn("USDT", label)

    def test_unknown_instrument_keeps_original_market_label(self):
        self.assertEqual(market_instrument_label("CUSTOM/PAIR", "UNKNOWN", "CUSTOM"), "CUSTOM/PAIR")


if __name__ == "__main__":
    unittest.main(verbosity=2)
