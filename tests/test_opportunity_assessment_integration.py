"""End-to-end contract test for the unified PAPER opportunity assessment."""
import unittest

import pandas as pd

from execution_cost_engine import ExecutionCostEngine
from liquidity_engine import LiquidityEngine
from opportunity_assessment import OpportunityAssessmentEngine
from regime_consensus_engine import RegimeConsensusEngine


class OpportunityAssessmentIntegrationTests(unittest.TestCase):
    def test_real_component_outputs_produce_complete_read_only_assessment(self):
        candles = pd.DataFrame({
            "high": [101.0] * 29 + [103.0],
            "low": [99.0] * 30,
            "close": [100.0] * 29 + [100.5],
            "volume": [10.0] * 29 + [20.0],
        })
        liquidity = LiquidityEngine().analyze(candles)
        regime = RegimeConsensusEngine().analyze({
            "4h": {"status": "OK", "regime": "TRENDING", "direction": "BEARISH"},
            "1h": {"status": "OK", "regime": "TRENDING", "direction": "BEARISH"},
        })

        now_ms = 2_000_000_000_000
        market_context = {
            "data_source": "TOOBIT_PERPETUAL",
            "instrument_type": "USDT_PERPETUAL",
            "contract_symbol": "BTC-SWAP-USDT",
            "contract_multiplier": 0.001,
            "best_bid": 64999.0,
            "best_ask": 65001.0,
            "book_mid_price": 65000.0,
            "book_time": now_ms - 2_000,
            "atr": 100.0,
        }
        position_size = {
            "quantity": 10.0,
            "quantity_unit": "CONTRACTS",
            "underlying_quantity": 0.01,
            "contract_multiplier": 0.001,
            "symbol": "BTC-SWAP-USDT",
            "instrument_type": "USDT_PERPETUAL",
        }
        execution_cost = ExecutionCostEngine.estimate_entry(
            market="BTC/USD",
            direction="SHORT",
            planned_entry=65000.0,
            position_size=position_size,
            market_context=market_context,
            now_ms=now_ms,
        )

        result = OpportunityAssessmentEngine().evaluate(
            direction="SHORT",
            liquidity=liquidity,
            regime_consensus=regime,
            execution_cost=execution_cost,
        )

        self.assertEqual(liquidity["liquidity_sweep"], "HIGH_SWEEP")
        self.assertEqual(liquidity["sweep_quality"], "STRONG_CONFIRMED")
        self.assertEqual(regime["timeframe_regimes"]["4h"]["direction"], "BEARISH")
        self.assertEqual(execution_cost["entry_quote_status"], "OK")
        self.assertEqual(result["status"], "COMPLETE")
        self.assertEqual(result["score"], 100.0)
        self.assertEqual(result["coverage"], 1.0)
        self.assertTrue(result["read_only"])
        self.assertFalse(result["signal_impact"])
        self.assertFalse(result["automatic_adaptation"])
        self.assertFalse(result["live_orders"])

    def test_stale_perpetual_order_book_keeps_assessment_partial(self):
        candles = pd.DataFrame({
            "high": [101.0] * 29 + [103.0],
            "low": [99.0] * 30,
            "close": [100.0] * 29 + [100.5],
            "volume": [10.0] * 29 + [20.0],
        })
        liquidity = LiquidityEngine().analyze(candles)
        regime = RegimeConsensusEngine().analyze({
            "4h": {"status": "OK", "regime": "TRENDING", "direction": "BEARISH"},
            "1h": {"status": "OK", "regime": "TRENDING", "direction": "BEARISH"},
        })

        now_ms = 2_000_000_000_000
        market_context = {
            "data_source": "TOOBIT_PERPETUAL",
            "instrument_type": "USDT_PERPETUAL",
            "contract_symbol": "BTC-SWAP-USDT",
            "contract_multiplier": 0.001,
            "best_bid": 64999.0,
            "best_ask": 65001.0,
            "book_mid_price": 65000.0,
            "book_time": now_ms - 121_000,
            "atr": 100.0,
        }
        position_size = {
            "quantity": 10.0,
            "quantity_unit": "CONTRACTS",
            "underlying_quantity": 0.01,
            "contract_multiplier": 0.001,
            "symbol": "BTC-SWAP-USDT",
            "instrument_type": "USDT_PERPETUAL",
        }
        execution_cost = ExecutionCostEngine.estimate_entry(
            market="BTC/USD",
            direction="SHORT",
            planned_entry=65000.0,
            position_size=position_size,
            market_context=market_context,
            now_ms=now_ms,
        )

        result = OpportunityAssessmentEngine().evaluate(
            direction="SHORT",
            liquidity=liquidity,
            regime_consensus=regime,
            execution_cost=execution_cost,
        )

        self.assertEqual(execution_cost["entry_quote_status"], "STALE_OR_FUTURE_BOOK")
        self.assertEqual(result["status"], "PARTIAL")
        self.assertIsNone(result["score"])
        self.assertEqual(result["coverage"], 0.6667)


if __name__ == "__main__":
    unittest.main(verbosity=2)
