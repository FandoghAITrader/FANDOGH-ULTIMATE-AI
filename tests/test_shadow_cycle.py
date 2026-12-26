import json
import os
import tempfile
import unittest
from unittest.mock import Mock, patch

from run_shadow_cycle import run_shadow_cycle
from ultimate_ai import UltimateAI


class ShadowCycleTests(unittest.TestCase):
    def test_shadow_cycle_only_analyzes_and_writes_observation(self):
        original_cwd = os.getcwd()
        bot = Mock()
        bot.MARKETS = ("BTC/USD", "XAU/USD")
        bot.analyze_market.side_effect = [
            {"signal": {"signal": "LONG"}, "quality_score": 72},
            None,
        ]
        bot.telegram.close = Mock()

        fetcher = Mock(return_value={
            "BTC/USD": {
                "status": "OK", "age_minutes": 2.0,
                "data_source": "TEST", "source_symbol": "BTCUSDT",
                "candles": [],
            },
            "XAU/USD": {
                "status": "OK", "age_minutes": 3.0,
                "data_source": "TEST", "source_symbol": "XAU-SWAP-USDT",
                "candles": [],
            },
        })
        factory = Mock(return_value=bot)

        with tempfile.TemporaryDirectory() as directory:
            output = os.path.join(directory, "shadow.json")
            result = run_shadow_cycle(
                fetcher=fetcher,
                bot_factory=factory,
                output_path=output,
            )
            with open(output, "r", encoding="utf-8") as handle:
                saved = json.load(handle)

        self.assertEqual(os.getcwd(), original_cwd)
        self.assertEqual(result["mode"], "SHADOW_READ_ONLY")
        self.assertEqual(saved["markets"]["BTC/USD"]["direction"], "LONG")
        self.assertTrue(saved["markets"]["BTC/USD"]["candidate_signal"])
        self.assertFalse(saved["markets"]["XAU/USD"]["candidate_signal"])
        self.assertEqual(bot.analyze_market.call_count, 2)
        bot.telegram.close.assert_called_once()
        self.assertFalse(hasattr(bot, "run") and bot.run.called)

    def test_unavailable_market_is_skipped_without_analysis(self):
        bot = Mock()
        bot.MARKETS = ("BTC/USD", "XAU/USD")
        bot.telegram.close = Mock()
        fetcher = Mock(return_value={
            "BTC/USD": {"status": "ERROR", "error": "stale"},
            "XAU/USD": None,
        })

        with tempfile.TemporaryDirectory() as directory:
            result = run_shadow_cycle(
                fetcher=fetcher,
                bot_factory=Mock(return_value=bot),
                output_path=os.path.join(directory, "shadow.json"),
            )

        bot.analyze_market.assert_not_called()
        self.assertEqual(result["markets"]["BTC/USD"]["analysis_status"], "SKIPPED")
        self.assertEqual(result["markets"]["XAU/USD"]["analysis_status"], "SKIPPED")


    def test_real_bot_initializes_without_telegram_credentials(self):
        # Real constructor must use the fail-closed Telegram stub.
        with tempfile.TemporaryDirectory() as directory:
            result = run_shadow_cycle(
                fetcher=Mock(return_value={
                    "BTC/USD": {"status": "ERROR", "error": "test skip"},
                    "XAU/USD": {"status": "ERROR", "error": "test skip"},
                }),
                bot_factory=UltimateAI,
                output_path=os.path.join(directory, "shadow.json"),
            )
        self.assertEqual(result["mode"], "SHADOW_READ_ONLY")
        self.assertEqual(result["markets"]["BTC/USD"]["analysis_status"], "SKIPPED")
        self.assertEqual(result["markets"]["XAU/USD"]["analysis_status"], "SKIPPED")

if __name__ == "__main__":
    unittest.main()
