import json
import os
import tempfile
import unittest
from unittest.mock import Mock

import pandas as pd

from plus_shadow_cycle import run_plus_shadow_cycle, _validate_costs


class PlusShadowCycleTests(unittest.TestCase):
    def test_runs_verified_snapshot_as_read_only_shadow(self):
        candles = pd.DataFrame({
            "open": [100.0] * 260,
            "high": [101.0] * 260,
            "low": [99.0] * 260,
            "close": [100.0] * 260,
            "volume": [10.0] * 260,
            "time": list(range(260)),
        })
        context = {
            "status": "OK",
            "data_source": "TOOBIT_PERPETUAL",
            "source_symbol": "BTC-SWAP-USDT",
            "instrument_type": "USDT_PERPETUAL",
        }
        fetcher = Mock(return_value={
            "market": "BTC/USD",
            "timeframe": "15m",
            "candles": candles,
            "market_context": context,
            "mode": "PAPER_RESEARCH_ONLY",
            "decision_effect": "NONE",
        })
        replay = {"trades": [], "mode": "PAPER_RESEARCH_ONLY", "decision_effect": "NONE"}
        with tempfile.TemporaryDirectory() as directory:
            output = os.path.join(directory, "plus.json")
            with unittest.mock.patch("plus_shadow_cycle.shadow_sweep_fvg", return_value=replay):
                result = run_plus_shadow_cycle(
                    fee_rate=0.0005,
                    slippage_bps=2,
                    markets=("BTC/USD",),
                    snapshot_fetcher=fetcher,
                    output_path=output,
                )
            with open(output, encoding="utf-8") as handle:
                saved = json.load(handle)

        self.assertEqual(result["mode"], "PAPER_RESEARCH_ONLY")
        self.assertEqual(result["decision_effect"], "NONE")
        self.assertEqual(result["orders_submitted"], 0)
        self.assertEqual(result["telegram_messages_sent"], 0)
        self.assertFalse(result["production_signals_changed"])
        self.assertEqual(saved["markets"]["BTC/USD"]["status"], "OK")
        self.assertEqual(set(saved["markets"]["BTC/USD"]["filters"]), {"LONG", "SHORT"})
        fetcher.assert_called_once_with("BTC/USD", interval="15m")

    def test_rejects_unverified_snapshot_and_records_error(self):
        fetcher = Mock(return_value={
            "market": "BTC/USD",
            "timeframe": "15m",
            "mode": "PAPER_RESEARCH_ONLY",
            "decision_effect": "NONE",
            "candles": pd.DataFrame(),
            "market_context": {"data_source": "SPOT"},
        })
        with tempfile.TemporaryDirectory() as directory:
            result = run_plus_shadow_cycle(
                fee_rate=0.0005, slippage_bps=2, markets=("BTC/USD",),
                snapshot_fetcher=fetcher,
                output_path=os.path.join(directory, "plus.json"),
            )
        self.assertEqual(result["markets"]["BTC/USD"]["status"], "ERROR")
        self.assertIn("Toobit perpetual", result["markets"]["BTC/USD"]["error"])

    def test_rejects_invalid_cost_assumptions_and_markets(self):
        for fee, slip in ((-1, 0), (0.05, 0), (0.001, -1), (0.001, 501), (float("nan"), 1)):
            with self.subTest(fee=fee, slip=slip):
                with self.assertRaises(ValueError):
                    _validate_costs(fee, slip)
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaises(ValueError):
                run_plus_shadow_cycle(
                    fee_rate=0.001, slippage_bps=1, markets=("BTC/USDT",),
                    snapshot_fetcher=Mock(),
                    output_path=os.path.join(directory, "plus.json"),
                )


if __name__ == "__main__":
    unittest.main()
