import unittest

import pandas as pd

from production_signal_provider import ProductionSignalProvider


class FakeUltimateAI:
    def __init__(self):
        self.last_market = None
        self.last_item = None

    def analyze_market(self, market, item):
        self.last_market = market
        self.last_item = item
        return {
            "signal": "LONG",
            "quality_score": 78.5,
            "strategy": "FANDOGH_MULTI_FACTOR",
            "signal_candle_time": item["candles"][-1]["time"],
            "risk": {"entry": 100.5},
            "market_context": {"atr": 12.5},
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
    def test_only_completed_auxiliary_timeframes_reach_production_ai(self):
        last_1h_open = 1_700_000_000_000
        cutoff = last_1h_open + 3_600_000
        ai = FakeUltimateAI()
        provider = ProductionSignalProvider(
            market="BTC/USD",
            timeframe_candles={
                "15m": frame([
                    cutoff - 30 * 60_000,
                    cutoff - 15 * 60_000,
                    cutoff,
                ]),
                "4h": frame([
                    cutoff - 4 * 3_600_000,
                    cutoff - 3 * 3_600_000,
                ]),
                "5m": frame([
                    cutoff - 5 * 60_000,
                    cutoff,
                ]),
                "1d": frame([cutoff - 86_400_000, cutoff]),
            },
            tick_size=0.1,
            trading_rules={"symbol": "BTCUSDT", "status": "TRADING"},
            data_source="TEST_FIXTURE",
            ai=ai,
        )

        history = frame([
            last_1h_open - 2 * 3_600_000,
            last_1h_open - 3_600_000,
            last_1h_open,
        ])
        result = provider(history)

        self.assertEqual(result["signal"], "LONG")
        self.assertEqual(result["atr"], 12.5)
        self.assertEqual(result["quality_score"], 78.5)
        self.assertEqual(ai.last_market, "BTC/USD")
        self.assertEqual(len(ai.last_item["timeframes"]["15m"]), 2)
        self.assertEqual(len(ai.last_item["timeframes"]["5m"]), 1)
        self.assertEqual(len(ai.last_item["timeframes"]["4h"]), 1)
        self.assertEqual(len(ai.last_item["timeframes"]["1d"]), 1)
        self.assertEqual(
            ai.last_item["timeframes"]["1h"][-1]["time"],
            last_1h_open,
        )
        self.assertEqual(ai.last_item["data_source"], "TEST_FIXTURE")
        self.assertEqual(ai.last_item["age_minutes"], 0.0)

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

    def test_invalid_signal_is_returned_as_wait(self):
        class WaitingAI(FakeUltimateAI):
            def analyze_market(self, market, item):
                return None

        last_open = 1_700_000_000_000
        provider = ProductionSignalProvider(
            market="XAU/USD",
            timeframe_candles={},
            tick_size=0.01,
            trading_rules={"symbol": "XAU-SWAP-USDT"},
            data_source="TEST",
            ai=WaitingAI(),
        )
        result = provider(frame([
            last_open - 2 * 3_600_000,
            last_open - 3_600_000,
            last_open,
        ]))
        self.assertEqual(result, {"signal": "WAIT"})


if __name__ == "__main__":
    unittest.main()
