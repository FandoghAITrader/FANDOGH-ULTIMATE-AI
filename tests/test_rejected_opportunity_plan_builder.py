import unittest

from risk_engine import RiskEngine
from ultimate_ai import UltimateAI


class RejectedOpportunityPlanBuilderTests(unittest.TestCase):
    def setUp(self):
        self.bot = UltimateAI.__new__(UltimateAI)
        self.bot.risk_engine = RiskEngine()

    def _item(self, market="BTC/USD", timeframe="1h"):
        symbol = {
            "BTC/USD": "BTC-SWAP-USDT",
            "XAU/USD": "XAU-SWAP-USDT",
        }[market]
        return {
            "data_source": "TOOBIT_PERPETUAL",
            "source_symbol": symbol,
            "trading_rules": {
                "symbol": symbol,
                "instrument_type": "USDT_PERPETUAL",
            },
            "tick_size": 0.01,
            "best_bid": 99.9 if market == "BTC/USD" else 1999.9,
            "best_ask": 100.1 if market == "BTC/USD" else 2000.1,
            "book_age_seconds": 1.0,
            "signal_timeframe": timeframe,
        }

    def test_builds_long_plan_for_verified_btc_perpetual(self):
        plan = self.bot.build_replay_plan(
            "BTC/USD",
            "LONG",
            self._item("BTC/USD", "1h"),
            1_700_000_000_000,
            indicators={"price": 100.0, "atr": 2.0},
            timeframe_results={"15m": {"price": 100.0}},
        )
        self.assertIsNotNone(plan)
        self.assertEqual(plan["direction"], "LONG")
        self.assertEqual(plan["contract_symbol"], "BTC-SWAP-USDT")
        self.assertEqual(plan["instrument_type"], "USDT_PERPETUAL")
        self.assertEqual(plan["entry"], 100.0)
        self.assertLess(plan["stop_loss"], plan["entry"])
        self.assertEqual(len(plan["take_profits"]), 3)
        self.assertEqual(plan["mode"], "PAPER_ONLY")

    def test_builds_short_plan_for_verified_gold_perpetual(self):
        plan = self.bot.build_replay_plan(
            "XAU/USD",
            "SHORT",
            self._item("XAU/USD", "4h"),
            1_700_000_000_000,
            indicators={"price": 2000.0, "atr": 5.0},
            timeframe_results={"1h": {"price": 2000.0}},
        )
        self.assertIsNotNone(plan)
        self.assertEqual(plan["direction"], "SHORT")
        self.assertEqual(plan["contract_symbol"], "XAU-SWAP-USDT")
        self.assertGreater(plan["stop_loss"], plan["entry"])
        self.assertEqual(len(plan["take_profits"]), 3)

    def test_refuses_spot_or_mismatched_contract_provenance(self):
        item = self._item()
        item["data_source"] = "TOOBIT_SPOT"
        self.assertIsNone(self.bot.build_replay_plan(
            "BTC/USD", "LONG", item, 1_700_000_000_000,
            indicators={"price": 100.0, "atr": 2.0},
            timeframe_results={"15m": {"price": 100.0}},
        ))

        item = self._item()
        item["source_symbol"] = "BTC-USDT"
        self.assertIsNone(self.bot.build_replay_plan(
            "BTC/USD", "LONG", item, 1_700_000_000_000,
            indicators={"price": 100.0, "atr": 2.0},
            timeframe_results={"15m": {"price": 100.0}},
        ))

    def test_refuses_missing_entry_timeframe_or_bad_atr(self):
        item = self._item()
        self.assertIsNone(self.bot.build_replay_plan(
            "BTC/USD", "LONG", item, 1_700_000_000_000,
            indicators={"price": 100.0, "atr": 2.0},
            timeframe_results={},
        ))
        self.assertIsNone(self.bot.build_replay_plan(
            "BTC/USD", "LONG", item, 1_700_000_000_000,
            indicators={"price": 100.0, "atr": 0},
            timeframe_results={"15m": {"price": 100.0}},
        ))


if __name__ == "__main__":
    unittest.main(verbosity=2)
