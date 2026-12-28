import unittest

import numpy as np
import pandas as pd

from cross_market_stress_engine import CrossMarketStressEngine


class CrossMarketStressEngineTests(unittest.TestCase):
    def setUp(self):
        self.engine = CrossMarketStressEngine()

    @staticmethod
    def payload(market, spike=0.0, offset=0):
        times = 1_700_000_100_000 + np.arange(61, dtype=np.int64) * 900_000
        times[-1] += offset
        close = np.full(61, 100.0)
        open_price = close.copy()
        high = close + 0.1
        low = close - 0.1
        if spike:
            high[-1] = 100.0 + spike / 2
            low[-1] = 100.0 - spike / 2
        return {
            "status": "OK",
            "data_source": "TOOBIT_PERPETUAL",
            "source_symbol": (
                "BTC-SWAP-USDT" if market == "BTC/USD" else "XAU-SWAP-USDT"
            ),
            "candles": pd.DataFrame({
                "time": times,
                "open": open_price,
                "high": high,
                "low": low,
                "close": close,
            }),
        }

    def test_quiet_synchronized_markets_are_normal(self):
        result = self.engine.analyze({
            "BTC/USD": self.payload("BTC/USD"),
            "XAU/USD": self.payload("XAU/USD"),
        })
        self.assertEqual(result["status"], "NORMAL")
        self.assertEqual(result["metrics"]["aligned_candles"], 61)

    def test_synchronized_expansion_reduces_risk(self):
        result = self.engine.analyze({
            "BTC/USD": self.payload("BTC/USD", spike=1.0),
            "XAU/USD": self.payload("XAU/USD", spike=1.0),
        })
        self.assertEqual(result["status"], "WATCH")
        self.assertEqual(result["risk_multiplier"], 0.5)
        self.assertIn(
            "SYNCHRONIZED_BTC_XAU_VOLATILITY_EXPANSION",
            result["reasons"],
        )

    def test_synchronized_extreme_expansion_halts_new_entries(self):
        result = self.engine.analyze({
            "BTC/USD": self.payload("BTC/USD", spike=2.0),
            "XAU/USD": self.payload("XAU/USD", spike=2.0),
        })
        self.assertEqual(result["status"], "HALT")
        self.assertEqual(result["risk_multiplier"], 0.0)

    def test_synchronized_opening_gaps_are_detected_as_systemic_stress(self):
        btc = self.payload("BTC/USD")
        xau = self.payload("XAU/USD")
        for payload in (btc, xau):
            last = payload["candles"].index[-1]
            payload["candles"].loc[last, ["open", "high", "low", "close"]] = [
                102.0, 102.1, 101.9, 102.0
            ]
        result = self.engine.analyze({"BTC/USD": btc, "XAU/USD": xau})
        self.assertEqual(result["status"], "HALT")
        self.assertEqual(result["risk_multiplier"], 0.0)

    def test_single_market_spike_does_not_claim_systemic_stress(self):
        result = self.engine.analyze({
            "BTC/USD": self.payload("BTC/USD", spike=2.0),
            "XAU/USD": self.payload("XAU/USD"),
        })
        self.assertEqual(result["status"], "NORMAL")
        self.assertIn(
            "NO_SYNCHRONIZED_CROSS_MARKET_STRESS",
            result["reasons"],
        )

    def test_unsynchronized_latest_candles_are_unknown(self):
        btc = self.payload("BTC/USD")
        xau = self.payload("XAU/USD")
        extra = btc["candles"].iloc[[-1]].copy()
        extra["time"] += 900_000
        btc["candles"] = pd.concat(
            [btc["candles"], extra], ignore_index=True
        )
        result = self.engine.analyze({
            "BTC/USD": btc,
            "XAU/USD": xau,
        })
        self.assertEqual(result["status"], "UNKNOWN")
        self.assertIn(
            "LATEST_CLOSED_CANDLE_TIMESTAMPS_NOT_SYNCHRONIZED",
            result["reasons"][0],
        )

    def test_spot_or_unverified_contract_is_rejected(self):
        btc = self.payload("BTC/USD")
        btc["data_source"] = "TOOBIT_SPOT"
        result = self.engine.analyze({
            "BTC/USD": btc,
            "XAU/USD": self.payload("XAU/USD"),
        })
        self.assertEqual(result["status"], "UNKNOWN")
        self.assertIn("unverified futures source", result["reasons"][0])

    def test_insufficient_aligned_history_is_unknown(self):
        btc = self.payload("BTC/USD")
        xau = self.payload("XAU/USD")
        btc["candles"] = btc["candles"].tail(20)
        xau["candles"] = xau["candles"].tail(20)
        result = self.engine.analyze({"BTC/USD": btc, "XAU/USD": xau})
        self.assertEqual(result["status"], "UNKNOWN")
        self.assertEqual(result["metrics"]["aligned_candles"], 20)

    def test_missing_market_data_is_unknown_not_normal(self):
        result = self.engine.analyze({"BTC/USD": self.payload("BTC/USD")})
        self.assertEqual(result["status"], "UNKNOWN")
        self.assertEqual(result["risk_multiplier"], 0.75)

    def test_off_grid_timestamp_is_unknown(self):
        btc = self.payload("BTC/USD")
        btc["candles"].loc[btc["candles"].index[-1], "time"] += 1
        result = self.engine.analyze({
            "BTC/USD": btc,
            "XAU/USD": self.payload("XAU/USD"),
        })
        self.assertEqual(result["status"], "UNKNOWN")
        self.assertIn("off the 15m UTC grid", result["reasons"][0])

    def test_open_outside_high_low_is_unknown(self):
        btc = self.payload("BTC/USD")
        btc["candles"].loc[btc["candles"].index[-1], "open"] = 101.0
        result = self.engine.analyze({
            "BTC/USD": btc,
            "XAU/USD": self.payload("XAU/USD"),
        })
        self.assertEqual(result["status"], "UNKNOWN")
        self.assertIn("invalid candle structure", result["reasons"][0])

    def test_close_outside_high_low_is_unknown(self):
        btc = self.payload("BTC/USD")
        btc["candles"].loc[btc["candles"].index[-1], "close"] = 101.0
        result = self.engine.analyze({
            "BTC/USD": btc,
            "XAU/USD": self.payload("XAU/USD"),
        })
        self.assertEqual(result["status"], "UNKNOWN")
        self.assertIn("invalid candle structure", result["reasons"][0])

    def test_irregular_recent_candle_cadence_is_unknown(self):
        btc = self.payload("BTC/USD")
        btc["candles"].loc[btc["candles"].index[-1], "time"] += 900_000
        result = self.engine.analyze({
            "BTC/USD": btc,
            "XAU/USD": self.payload("XAU/USD"),
        })
        self.assertEqual(result["status"], "UNKNOWN")
        self.assertEqual(result["risk_multiplier"], 0.75)
        self.assertIn("irregular 15m candle", result["reasons"][0])


if __name__ == "__main__":
    unittest.main(verbosity=2)
