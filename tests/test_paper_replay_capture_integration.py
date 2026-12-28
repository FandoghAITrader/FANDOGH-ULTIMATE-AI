import unittest
from unittest.mock import Mock

from ultimate_ai import UltimateAI


class PaperReplayCaptureIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.bot = UltimateAI.__new__(UltimateAI)
        self.bot.opportunity_audit = Mock()

    def test_capture_uses_only_exact_toobit_perpetual_contracts(self):
        market_results = {
            "BTC/USD": {
                "status": "OK",
                "data_source": "TOOBIT_PERPETUAL",
                "source_symbol": "BTC-SWAP-USDT",
                "trading_rules": {
                    "symbol": "BTC-SWAP-USDT",
                    "instrument_type": "USDT_PERPETUAL",
                },
                "timeframes": {
                    "1h": [{"time": 1_800_000_000_000, "open": 100, "high": 102, "low": 99, "close": 101}],
                    "4h": [{"time": 1_800_000_000_000, "open": 100, "high": 102, "low": 99, "close": 101}],
                },
            },
            "XAU/USD": {
                "status": "OK",
                "data_source": "TOOBIT_PERPETUAL",
                "source_symbol": "XAU-OTHER-USDT",
                "trading_rules": {
                    "symbol": "XAU-OTHER-USDT",
                    "instrument_type": "USDT_PERPETUAL",
                },
                "timeframes": {
                    "1h": [{"time": 1_800_000_000_000, "open": 2000, "high": 2002, "low": 1999, "close": 2001}],
                    "4h": [{"time": 1_800_000_000_000, "open": 2000, "high": 2002, "low": 1999, "close": 2001}],
                },
            },
        }

        self.bot.capture_rejected_opportunity_forward_data(
            market_results, 1_800_000_100_000
        )

        self.assertEqual(self.bot.opportunity_audit.capture_forward_candles.call_count, 2)
        for call in self.bot.opportunity_audit.capture_forward_candles.call_args_list:
            self.assertEqual(call.kwargs["market"], "BTC/USD")
            self.assertEqual(call.kwargs["data_source"], "TOOBIT_PERPETUAL")
            self.assertEqual(call.kwargs["instrument_type"], "USDT_PERPETUAL")
            self.assertEqual(call.kwargs["completed_before_ms"], 1_800_000_100_000)

    def test_non_perpetual_source_is_not_captured(self):
        market_results = {
            "BTC/USD": {
                "status": "OK",
                "data_source": "TOOBIT_SPOT",
                "source_symbol": "BTC-SWAP-USDT",
                "trading_rules": {
                    "symbol": "BTC-SWAP-USDT",
                    "instrument_type": "USDT_PERPETUAL",
                },
                "timeframes": {"1h": [], "4h": []},
            }
        }

        self.bot.capture_rejected_opportunity_forward_data(
            market_results, 1_800_000_100_000
        )

        self.bot.opportunity_audit.capture_forward_candles.assert_not_called()


if __name__ == "__main__":
    unittest.main(verbosity=2)
