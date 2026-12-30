import os
import unittest
from unittest.mock import patch

import pandas as pd

from production_signal_provider import ProductionSignalProvider
from execution_cost_engine import ExecutionCostEngine


class FakeUltimateAI:
    def __init__(self, response=None):
        self.last_market = None
        self.last_item = None
        self.last_timeframe = None
        self.response = response

    def analyze_market(self, market, item, timeframe=None):
        self.last_market = market
        self.last_item = item
        self.last_timeframe = timeframe
        if self.response is not None:
            return self.response
        return {
            "signal": "LONG",
            "quality_score": 78.5,
            "strategy": "FANDOGH_MULTI_FACTOR",
            "signal_candle_time": item["candles"][-1]["time"],
            "risk": {"entry": 100.5},
            "market_context": {"atr": 12.5, "market_regime": "TREND"},
            "reasons": ["closed-candle trend confirmation"],
        }


def frame(times):
    return pd.DataFrame({
        "time": times,
        "open": [100.0] * len(times),
        "high": [101.0] * len(times),
        "low": [99.0] * len(times),
        "close": [100.5] * len(times),
        "volume": [10.0] * len(times),
    })


class ProductionSignalProviderTests(unittest.TestCase):
    def test_1h_signal_uses_1h_logic_and_only_completed_auxiliary_candles(self):
        last_open = 1_700_000_000_000
        cutoff = last_open + 3_600_000
        ai = FakeUltimateAI()
        provider = ProductionSignalProvider(
            market="BTC/USD",
            timeframe_candles={
                "15m": frame([cutoff - 30 * 60_000, cutoff - 15 * 60_000, cutoff]),
                "4h": frame([cutoff - 4 * 3_600_000, cutoff - 3 * 3_600_000]),
                "5m": frame([cutoff - 5 * 60_000, cutoff]),
                "1d": frame([cutoff - 86_400_000, cutoff]),
            },
            tick_size=0.1,
            trading_rules={"symbol": "BTC-SWAP-USDT", "instrument_type": "USDT_PERPETUAL", "status": "TRADING"},
            data_source="TEST_FIXTURE",
            signal_timeframe="1h",
            ai=ai,
        )

        result = provider(frame([
            last_open - 2 * 3_600_000,
            last_open - 3_600_000,
            last_open,
        ]))

        self.assertEqual(result["signal"], "LONG")
        self.assertEqual(result["atr"], 12.5)
        self.assertEqual(result["quality_score"], 78.5)
        self.assertEqual(result["signal_context"]["market_regime"], "TREND")
        self.assertEqual(result["signal_reasons"], ["closed-candle trend confirmation"])
        self.assertEqual(ai.last_market, "BTC/USD")
        self.assertEqual(ai.last_timeframe, "1h")
        self.assertEqual(ai.last_item["signal_timeframe"], "1h")
        self.assertEqual(len(ai.last_item["timeframes"]["15m"]), 2)
        self.assertEqual(len(ai.last_item["timeframes"]["5m"]), 1)
        self.assertEqual(len(ai.last_item["timeframes"]["4h"]), 1)
        self.assertEqual(len(ai.last_item["timeframes"]["1d"]), 1)
        self.assertEqual(ai.last_item["timeframes"]["1h"][-1]["time"], last_open)
        self.assertEqual(ai.last_item["data_source"], "TOOBIT_PERPETUAL")
        self.assertEqual(ai.last_item["historical_data_source"], "TEST_FIXTURE")
        self.assertIs(ai.last_item["paper_backtest_mode"], True)
        self.assertEqual(ai.last_item["source_symbol"], "BTC-SWAP-USDT")
        self.assertEqual(result["signal_context"]["data_source"], "TOOBIT_PERPETUAL")
        self.assertEqual(result["signal_context"]["historical_data_source"], "TEST_FIXTURE")
        self.assertEqual(result["signal_context"]["contract_symbol"], "BTC-SWAP-USDT")
        # The production context must pass instrument validation in execution
        # telemetry; with no historical order book, only the book check fails.
        execution_context = {
            **result["signal_context"],
            "contract_multiplier": 0.001,
        }
        quote = ExecutionCostEngine.estimate_entry(
            market="BTC/USD",
            direction="LONG",
            planned_entry=result["reference_entry"],
            position_size={
                "quantity": 10.0,
                "underlying_quantity": 0.01,
                "contract_multiplier": 0.001,
                "quantity_unit": "CONTRACTS",
                "instrument_type": "USDT_PERPETUAL",
                "symbol": "BTC-SWAP-USDT",
            },
            market_context=execution_context,
            now_ms=last_open + 3_600_000,
        )
        self.assertEqual(quote["entry_quote_status"], "INVALID_OR_MISSING_BOOK")
        self.assertNotEqual(quote["entry_quote_status"], "INSTRUMENT_MISMATCH")
        self.assertEqual(quote["execution_cost_status"], "UNAVAILABLE")
        self.assertEqual(ai.last_item["age_minutes"], 0.0)
        self.assertFalse(
            provider.ai.is_in_cooldown("BTC/USD", last_open, timeframe="1h")
        )
        provider.close()

    def test_4h_signal_uses_4h_logic_and_completed_1h_auxiliary_candles(self):
        last_open = 1_700_000_000_000
        cutoff = last_open + 4 * 3_600_000
        ai = FakeUltimateAI()
        provider = ProductionSignalProvider(
            market="XAU/USD",
            timeframe_candles={
                "1h": frame([cutoff - 2 * 3_600_000, cutoff - 3_600_000, cutoff]),
                "15m": frame([cutoff - 15 * 60_000, cutoff]),
                "5m": frame([cutoff - 5 * 60_000, cutoff]),
                "1d": frame([cutoff - 86_400_000, cutoff]),
            },
            tick_size=0.01,
            trading_rules={"symbol": "XAU-SWAP-USDT", "instrument_type": "USDT_PERPETUAL"},
            data_source="TEST_FIXTURE",
            signal_timeframe="4h",
            ai=ai,
        )

        result = provider(frame([
            last_open - 8 * 3_600_000,
            last_open - 4 * 3_600_000,
            last_open,
        ]))

        self.assertEqual(result["signal"], "LONG")
        self.assertEqual(ai.last_timeframe, "4h")
        self.assertEqual(ai.last_item["signal_timeframe"], "4h")
        self.assertEqual(ai.last_item["timeframes"]["4h"][-1]["time"], last_open)
        self.assertEqual(len(ai.last_item["timeframes"]["1h"]), 2)
        self.assertEqual(len(ai.last_item["timeframes"]["15m"]), 1)
        self.assertEqual(len(ai.last_item["timeframes"]["5m"]), 1)
        self.assertEqual(len(ai.last_item["timeframes"]["1d"]), 1)
        self.assertFalse(
            provider.ai.is_in_cooldown("XAU/USD", last_open, timeframe="4h")
        )
        provider.close()

    def test_auxiliary_feed_cannot_duplicate_signal_timeframe(self):
        with self.assertRaises(ValueError):
            ProductionSignalProvider(
                market="BTC/USD",
                timeframe_candles={"4h": frame([1_700_000_000_000])},
                tick_size=0.1,
                trading_rules={"symbol": "BTC-SWAP-USDT", "instrument_type": "USDT_PERPETUAL"},
                data_source="TEST",
                signal_timeframe="4h",
                ai=FakeUltimateAI(),
            )

    def test_mismatched_historical_contract_rules_are_rejected(self):
        with self.assertRaisesRegex(ValueError, "exact Toobit USDT perpetual contract"):
            ProductionSignalProvider(
                market="BTC/USD", timeframe_candles={}, tick_size=0.1,
                trading_rules={"symbol": "BTCUSDT", "instrument_type": "SPOT"},
                data_source="TEST", ai=FakeUltimateAI(),
            )

    def test_missing_exchange_rules_are_rejected(self):
        with self.assertRaises(ValueError):
            ProductionSignalProvider(
                market="BTC/USD",
                timeframe_candles={},
                tick_size=0.1,
                trading_rules={},
                data_source="TEST",
                ai=FakeUltimateAI(),
            )


    def test_default_provider_runs_without_telegram_credentials(self):
        with patch.dict(os.environ, {}, clear=True):
            provider = ProductionSignalProvider(
                market="BTC/USD",
                timeframe_candles={},
                tick_size=0.1,
                trading_rules={"symbol": "BTC-SWAP-USDT", "instrument_type": "USDT_PERPETUAL"},
                data_source="TEST_FIXTURE",
                signal_timeframe="1h",
            )
            try:
                self.assertIsNotNone(provider.ai)
                self.assertFalse(provider.ai.telegram.send_signal("offline"))
                self.assertFalse(provider.ai.telegram.send_status("offline"))
            finally:
                provider.close()

    def test_invalid_signal_is_returned_as_wait(self):
        ai = FakeUltimateAI(response=None)

        class WaitingAI(FakeUltimateAI):
            def analyze_market(self, market, item, timeframe=None):
                return None

        provider = ProductionSignalProvider(
            market="XAU/USD",
            timeframe_candles={},
            tick_size=0.01,
            trading_rules={"symbol": "XAU-SWAP-USDT", "instrument_type": "USDT_PERPETUAL"},
            data_source="TEST",
            signal_timeframe="1h",
            ai=WaitingAI(),
        )
        result = provider(frame([
            1_700_000_000_000 - 2 * 3_600_000,
            1_700_000_000_000 - 3_600_000,
            1_700_000_000_000,
        ]))
        self.assertEqual(result, {"signal": "WAIT"})
        provider.close()


if __name__ == "__main__":
    unittest.main()
