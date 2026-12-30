import unittest
import os
from unittest.mock import Mock, patch

import pandas as pd

from ultimate_ai import UltimateAI
from risk_engine import RiskEngine
from telegram_bot import TelegramBot


class ComponentPipelineIntegrationTests(unittest.TestCase):

    def setUp(self):
        self._cost_env = patch.dict(os.environ, {
            "PAPER_BTC_FEE_RATE": "0.001",
            "PAPER_BTC_SLIPPAGE_BPS": "2",
            "PAPER_XAU_FEE_RATE": "0.001",
            "PAPER_XAU_SLIPPAGE_BPS": "2",
        })
        self._cost_env.start()
        self.addCleanup(self._cost_env.stop)
        self.bot = UltimateAI.__new__(UltimateAI)

        self.bot.strategy_engine = Mock()
        self.bot.signal_engine = Mock()
        self.bot.validator = Mock()

        self.bot.market_intelligence = Mock()
        self.bot.liquidity_engine = Mock()
        self.bot.order_block_engine = Mock()

        self.bot.multi_timeframe = Mock()
        self.bot.decision_engine = Mock()
        self.bot.risk_engine = RiskEngine()
        self.bot.performance = Mock()
        self.bot.performance.records_snapshot.return_value = []

        self.bot.existing_active_signal = Mock(return_value=False)
        self.bot.is_in_cooldown = Mock(return_value=False)

        self.indicators = {
            "price": 100.0,
            "ema20": 99.0,
            "ema50": 98.0,
            "ema100": 97.0,
            "ema200": 95.0,
            "rsi": 58.0,
            "macd": 1.0,
            "macd_signal": 0.5,
            "macd_hist": 0.5,
            "bb_upper": 103.0,
            "bb_middle": 100.0,
            "bb_lower": 97.0,
            "atr": 1.0,
            "stoch_k": 65.0,
            "stoch_d": 60.0,
            "vwap": 99.0,
            "adx": 25.0,
            "plus_di": 30.0,
            "minus_di": 15.0,
        }

        self.strategy = {
            "signal": "LONG",
            "long_score": 6,
            "short_score": 0,
            "long_votes": 3,
            "short_votes": 0,
            "strategies": [],
        }

        self.structure = {
            "status": "OK",
            "trend": "BULLISH",
        }

        self.liquidity = {"status": "OK"}
        self.order_blocks = {"status": "OK"}

        self.timeframes = {
            "status": "OK",
            "valid_timeframes": 4,
            "directional_valid_timeframes": 2,
            "timeframes": {
                "5m": {
                    "trend": "BULLISH",
                    "price": 100.2,
                    "price_position": "ABOVE_EMA20",
                    "is_pullback": False,
                },
                "15m": {
                    "trend": "BULLISH",
                    "price": 100.2,
                    "price_position": "ABOVE_EMA20",
                    "is_pullback": False,
                },
                "1h": {"trend": "BULLISH"},
                "4h": {"trend": "BULLISH"},
            },
        }

        self.candles = pd.DataFrame({
            "open": [99.5] * 250,
            "high": [101.0] * 250,
            "low": [99.0] * 250,
            "close": [100.0] * 250,
            "volume": [10.0] * 250,
        })

        self.item = {
            "candles": self.candles,
            "age_minutes": 1.0,
            "timeframes": {
                "15m": {},
                "1h": {},
                "4h": {},
            },
            "data_source": "TOOBIT_PERPETUAL",
            "source_symbol": "BTC-SWAP-USDT",
            "best_bid": 100.1,
            "best_ask": 100.2,
            "book_age_seconds": 1.0,
            "tick_size": 0.1,
            "trading_rules": {
                "market": "BTC/USD",
                "symbol": "BTC-SWAP-USDT",
                "instrument_type": "USDT_PERPETUAL",
                "tick_size": "0.1",
                "min_qty": "0.0001",
                "max_qty": "10",
                "step_size": "0.0001",
                "underlying_step_size": "0.0001",
                "quantity_unit": "CONTRACTS",
                "lot_size_unit": "BASE_ASSET",
                "contract_multiplier": "0.001",
                "min_trade_precision": "0.1",
                "quantity_precision": 1,
                "min_notional": "0",
            },
        }

        self.bot.strategy_engine.analyze.return_value = self.strategy
        self.bot.validator.validate_with_reasons.return_value = (True, [])
        self.bot.signal_engine.analyze.return_value = {"signal": "LONG"}
        self.bot.market_intelligence.analyze.return_value = self.structure
        self.bot.liquidity_engine.analyze.return_value = self.liquidity
        self.bot.order_block_engine.analyze.return_value = self.order_blocks
        self.bot.multi_timeframe.analyze.return_value = self.timeframes

        self.bot.decision_engine.analyze.return_value = {
            "direction": "LONG",
            "analytical_direction": "LONG",
            "status": "PAPER_SIGNAL_CANDIDATE",
            "confidence": 85.0,
            "reasons": [],
        }

    @patch("ultimate_ai.TechnicalIndicators.calculate")
    def test_exit_cost_context_uses_current_timeframe_atr(self, calculate):
        calculate.return_value = {"atr": 2.5}
        self.bot.performance = Mock()
        self.bot.deliver_pending_notifications = Mock()
        context = {
            "data_source": "TOOBIT_PERPETUAL",
            "contract_symbol": "BTC-SWAP-USDT",
            "instrument_type": "USDT_PERPETUAL",
        }

        self.bot.evaluate_market_performance(
            "BTC/USD", self.candles, timeframe="1h",
            instrument_context=context,
        )

        kwargs = self.bot.performance.evaluate_open_signals.call_args.kwargs
        self.assertEqual(kwargs["instrument_context"]["atr"], 2.5)
        self.assertNotIn("atr", context)

    @patch("ultimate_ai.TechnicalIndicators.calculate")
    def test_complete_component_pipeline(self, calculate):
        calculate.return_value = self.indicators

        result = self.bot.analyze_market("BTC/USD", self.item)

        self.assertIsInstance(result, dict)
        self.assertEqual(result["market"], "BTC/USD")
        self.assertEqual(result["signal"], "LONG")
        self.assertEqual(result["strategy"], "FANDOGH_MULTI_FACTOR")

        self.assertEqual(result["risk"]["mode"], "PAPER_ONLY")
        self.assertEqual(result["risk"]["direction"], "LONG")
        self.assertEqual(result["risk"]["entry"], 100.2)
        self.assertEqual(len(result["risk"]["take_profits"]), 3)

        calculate.assert_called_once()

        self.bot.strategy_engine.analyze.assert_called_once()
        self.bot.validator.validate_with_reasons.assert_called_once()
        self.bot.signal_engine.analyze.assert_called_once()
        self.bot.market_intelligence.analyze.assert_called_once()
        self.bot.liquidity_engine.analyze.assert_called_once()
        self.bot.order_block_engine.analyze.assert_called_once()
        self.bot.multi_timeframe.analyze.assert_called_once()
        self.bot.decision_engine.analyze.assert_called_once()

    @patch("ultimate_ai.TechnicalIndicators.calculate")
    def test_signal_is_blocked_when_only_one_higher_timeframe_is_valid(
        self, calculate
    ):
        calculate.return_value = self.indicators

        partial_timeframes = dict(self.timeframes)
        partial_timeframes["directional_valid_timeframes"] = 1
        self.bot.multi_timeframe.analyze.return_value = partial_timeframes

        result = self.bot.analyze_market("BTC/USD", self.item)

        self.assertIsNone(result)
        self.bot.decision_engine.analyze.assert_not_called()

    @patch("ultimate_ai.TechnicalIndicators.calculate")
    def test_validation_failure_stops_pipeline(self, calculate):
        calculate.return_value = self.indicators

        self.bot.validator.validate_with_reasons.return_value = (
            False,
            ["Simulated validation failure"],
        )

        result = self.bot.analyze_market("BTC/USD", self.item)

        self.assertIsNone(result)
        self.bot.signal_engine.analyze.assert_not_called()
        self.bot.decision_engine.analyze.assert_not_called()

    @patch("ultimate_ai.TechnicalIndicators.calculate")
    def test_mixed_higher_timeframes_reach_weighted_decision_engine(self, calculate):
        calculate.return_value = self.indicators

        conflicting = dict(self.timeframes)
        conflicting["timeframes"] = dict(self.timeframes["timeframes"])
        conflicting["timeframes"]["4h"] = {
            "trend": "BEARISH",
        }

        self.bot.multi_timeframe.analyze.return_value = conflicting

        result = self.bot.analyze_market("BTC/USD", self.item)

        self.assertIsInstance(result, dict)
        self.assertEqual(result["signal"], "LONG")
        self.bot.decision_engine.analyze.assert_called_once()

    @patch("ultimate_ai.TechnicalIndicators.calculate")
    def test_direction_mismatch_stops_pipeline(self, calculate):
        calculate.return_value = self.indicators

        self.bot.decision_engine.analyze.return_value = {
            "direction": "SHORT",
            "analytical_direction": "SHORT",
            "status": "PAPER_SIGNAL_CANDIDATE",
            "confidence": 90.0,
            "reasons": [],
        }

        result = self.bot.analyze_market("BTC/USD", self.item)

        self.assertIsNone(result)

    @patch("ultimate_ai.TechnicalIndicators.calculate")
    def test_full_pipeline_output_is_accepted_by_telegram_formatter(
        self, calculate
    ):
        calculate.return_value = self.indicators

        payload = self.bot.analyze_market("BTC/USD", self.item)

        self.assertIsInstance(payload, dict)

        telegram = TelegramBot.__new__(TelegramBot)
        telegram.send_message = Mock(return_value=True)

        delivered = telegram.send_signal(payload)

        self.assertTrue(delivered)
        telegram.send_message.assert_called_once()

        message = telegram.send_message.call_args.args[0]

        self.assertIn("BTC-SWAP-USDT | 15M | LONG", message)
        self.assertIn("امتیاز کیفیت: ۸۵/۱۰۰", message)
        self.assertIn("ورود:", message)
        self.assertIn("حد ضرر:", message)
        self.assertIn("TP1:", message)
        self.assertIn("TP2:", message)
        self.assertIn("TP3:", message)
        self.assertEqual(len(message.splitlines()), 20)

        self.assertEqual(payload["risk"]["mode"], "PAPER_ONLY")
        self.assertEqual(len(payload["risk"]["take_profits"]), 3)

    @patch("ultimate_ai.TechnicalIndicators.calculate")
    def test_telegram_formatter_rejects_invalid_risk_levels(
        self, calculate
    ):
        calculate.return_value = self.indicators

        payload = self.bot.analyze_market("BTC/USD", self.item)

        telegram = TelegramBot.__new__(TelegramBot)
        telegram.send_message = Mock(return_value=True)

        payload["risk"]["stop_loss"] = 101.0

        delivered = telegram.send_signal(payload)

        self.assertFalse(delivered)
        telegram.send_message.assert_not_called()


if __name__ == "__main__":
    unittest.main(verbosity=2)
