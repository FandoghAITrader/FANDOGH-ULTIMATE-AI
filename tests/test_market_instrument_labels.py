import unittest

from run_cycle import market_instrument_label


class MarketInstrumentLabelTests(unittest.TestCase):

    def test_btc_label_discloses_perpetual_contract(self):
        label = market_instrument_label("BTC/USD", "TOOBIT_PERPETUAL", "BTC-SWAP-USDT")
        self.assertIn("BTC-SWAP-USDT", label)
        self.assertIn("قرارداد دائمی", label)
        self.assertIn("USDT", label)

    def test_gold_label_discloses_perpetual_contract(self):
        label = market_instrument_label("XAU/USD", "TOOBIT_PERPETUAL", "XAU-SWAP-USDT")
        self.assertIn("XAU-SWAP-USDT", label)
        self.assertIn("قرارداد دائمی", label)
        self.assertIn("USDT", label)

    def test_spot_btc_source_is_never_labeled_as_spot(self):
        label = market_instrument_label("BTC/USD", "TOOBIT_SPOT", "BTCUSDT")
        self.assertIn("فیوچرز", label)
        self.assertNotIn("بازار نقدی", label)

    def test_invalid_gold_source_is_not_labeled_as_a_valid_contract(self):
        label = market_instrument_label("XAU/USD", "TOOBIT_SPOT", "XAUUSDT")
        self.assertIn("نامعتبر", label)
        self.assertNotIn("قرارداد دائمی", label)

    def test_unknown_instrument_keeps_original_market_label(self):
        self.assertEqual(market_instrument_label("CUSTOM/PAIR", "UNKNOWN", "CUSTOM"), "CUSTOM/PAIR")


if __name__ == "__main__":
    unittest.main(verbosity=2)
