import unittest
from unittest.mock import Mock, patch

from ultimate_ai import UltimateAI
from risk_engine import RiskEngine
from telegram_bot import TelegramBot


class SystemIntegrationTests(unittest.TestCase):

    def setUp(self):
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
        self.bot.performance.records = []
        self.bot.performance.records_snapshot.return_value = []

        self.bot.existing_active_signal = Mock(return_value=False)
        self.bot.is_in_cooldown = Mock(return_value=False)

        self.bot.strategy_engine.analyze.return_value = {
            "signal": "LONG",
            "long_score": 12,
            "short_score": 3,
            "long_votes": 4,
            "short_votes": 1,
        }

        self.bot.validator.validate_with_reasons.return_value = (
            True,
            [],
        )

        self.bot.signal_engine.analyze.return_value = {
            "signal": "LONG",
            "status": "EDUCATIONAL_ANALYSIS_ONLY",
        }

        self.bot.market_intelligence.analyze.return_value = {
            "status": "OK",
            "trend": "BULLISH",
            "structure": "BULLISH",
        }

        self.bot.liquidity_engine.analyze.return_value = {
            "status": "OK",
            "liquidity_sweep": "NONE",
        }

        self.bot.order_block_engine.analyze.return_value = {
            "status": "OK",
            "nearest_demand": None,
            "nearest_supply": None,
        }

        self.bot.multi_timeframe.analyze.return_value = {
            "status": "OK",
            "valid_timeframes": 4,
            "directional_valid_timeframes": 2,
            "timeframes": {
                "15m": {
                    "trend": "BULLISH",
                },
                "5m": {
                    "trend": "BULLISH",
                    "price_position": "ABOVE_EMA20",
                    "is_pullback": False,
                    "price": 100.0,
                },
                "1h": {
                    "trend": "BULLISH",
                    "price_position": "ABOVE_EMA20",
                    "is_pullback": False,
                    "price": 100.0,
                },
                "4h": {
                    "trend": "BULLISH",
                    "price_position": "ABOVE_EMA20",
                    "is_pullback": False,
                    "price": 100.0,
                },
            },
        }

        self.bot.decision_engine.analyze.return_value = {
            "direction": "LONG",
            "analytical_direction": "LONG",
            "status": "PAPER_SIGNAL_CANDIDATE",
            "confidence": 85.0,
        }

    @staticmethod
    def candles():
        return [
            {
                "time": 1_700_000_000_000 + index * 900_000,
                "open": 100.0,
                "high": 101.0,
                "low": 99.0,
                "close": 100.0,
                "volume": 10.0,
            }
            for index in range(260)
        ]

    @staticmethod
    def indicators():
        return {
            "price": 100.0,
            "adx": 30.0,
            "ema20": 99.0,
            "ema50": 98.0,
            "ema100": 97.0,
            "ema200": 96.0,
            "rsi": 55.0,
            "macd_hist": 0.5,
            "atr": 2.0,
            "plus_di": 30.0,
            "minus_di": 15.0,
        }

    def market_item(self):
        return {
            "status": "OK",
            "candles": self.candles(),
            "age_minutes": 1.0,
            "data_source": "TOOBIT_PERPETUAL",
            "source_symbol": "BTC-SWAP-USDT",
            "tick_size": 0.01,
            "trading_rules": {
                "market": "BTC/USD",
                "symbol": "BTC-SWAP-USDT",
                "instrument_type": "USDT_PERPETUAL",
                "tick_size": "0.01",
                "min_qty": "0.0001",
                "max_qty": "10",
                "step_size": "0.0001",
                "quantity_unit": "CONTRACTS",
                "lot_size_unit": "BASE_ASSET",
                "underlying_step_size": "0.0001",
                "contract_multiplier": "0.001",
                "min_trade_precision": "0.1",
                "min_notional": "0",
                "quantity_precision": 1,
            },
            "timeframes": {
                "15m": self.candles(),
                "5m": self.candles(),
                "1h": self.candles(),
                "4h": self.candles(),
            },
        }

    @patch("ultimate_ai.resolve_entry_price", return_value=100.0)
    @patch(
        "ultimate_ai.TechnicalIndicators.calculate",
        return_value=indicators(),
    )
    def test_complete_analysis_to_telegram_message(
        self,
        calculate_indicators,
        resolve_entry,
    ):
        payload = self.bot.analyze_market(
            "BTC/USD",
            self.market_item(),
            timeframe="4h",
        )

        self.assertIsInstance(payload, dict)
        self.assertEqual(payload["market"], "BTC/USD")
        self.assertEqual(payload["signal"], "LONG")
        self.assertEqual(payload["strategy"], "FANDOGH_MULTI_FACTOR")
        self.assertEqual(payload["quality_score"], 85.0)
        self.assertEqual(payload["timeframe"], "4h")

        risk = payload["risk"]

        self.assertEqual(risk["direction"], "LONG")
        self.assertEqual(risk["entry"], 100.0)
        self.assertLess(risk["stop_loss"], risk["entry"])
        self.assertEqual(len(risk["take_profits"]), 3)
        self.assertTrue(
            all(
                target > risk["entry"]
                for target in risk["take_profits"]
            )
        )
        self.assertEqual(risk["mode"], "PAPER_ONLY")

        telegram = TelegramBot.__new__(TelegramBot)

        with patch.object(
            telegram,
            "send_message",
            return_value=True,
        ) as send_message:

            delivered = telegram.send_signal({
                "market": payload["market"],
                "signal": payload["signal"],
                "risk": payload["risk"],
                "quality_score": payload["quality_score"],
                "market_context": payload["market_context"],
                "reasons": payload["reasons"],
                "timeframe": payload["timeframe"],
            })

        self.assertTrue(delivered)
        send_message.assert_called_once()

        message = send_message.call_args.args[0]
        lines = message.splitlines()

        # Signal includes verified futures identity, trade levels, and live contract context.
        self.assertEqual(len(lines), 17)
        self.assertEqual(lines[0], "BTC-SWAP-USDT | 4H | LONG")
        self.assertTrue(lines[1].startswith("امتیاز کیفیت: "))
        self.assertTrue(lines[2].startswith("ورود: "))
        self.assertTrue(lines[3].startswith("حد ضرر: "))
        self.assertTrue(lines[4].startswith("TP1: "))
        self.assertTrue(lines[5].startswith("TP2: "))
        self.assertTrue(lines[6].startswith("TP3: "))
        self.assertTrue(lines[7].startswith("قیمت مارک: "))
        self.assertTrue(lines[8].startswith("فاصله آخرین قیمت تا مارک: "))
        self.assertTrue(lines[9].startswith("بهترین Bid / Ask: "))
        self.assertTrue(lines[10].startswith("اسپرد دفتر سفارش: "))
        self.assertTrue(lines[11].startswith("عدم‌تعادل عمق (۵ / ۲۰ سطح): "))
        self.assertTrue(lines[12].startswith("هزینه اسپرد ورود (تخمینی): "))
        self.assertTrue(lines[13].startswith("کارمزد ورود با نرخ تنظیم‌شده: "))
        self.assertTrue(lines[14].startswith("اثر عمق بازار: "))
        self.assertTrue(lines[15].startswith("فاندینگ فعلی (تخمینی): "))
        self.assertTrue(lines[16].startswith("تسویه بعدی: "))
        self.assertNotIn("بیت‌کوین", message)
        self.assertIn("امتیاز کیفیت", message)
        self.assertNotIn("تحلیل", message)
        self.assertNotIn("سفارش واقعی", message)

        calculate_indicators.assert_called_once()
        resolve_entry.assert_called_once()

    @patch(
        "ultimate_ai.TechnicalIndicators.calculate",
        return_value=indicators(),
    )
    def test_wait_signal_is_not_promoted_to_candidate(
        self,
        calculate_indicators,
    ):
        self.bot.signal_engine.analyze.return_value = {
            "signal": "WAIT",
            "status": "EDUCATIONAL_ANALYSIS_ONLY",
        }

        payload = self.bot.analyze_market(
            "BTC/USD",
            self.market_item(),
            timeframe="4h",
        )

        self.assertIsNone(payload)
        self.bot.multi_timeframe.analyze.assert_not_called()
        self.bot.decision_engine.analyze.assert_not_called()

    def test_stale_market_data_is_rejected(self):
        item = self.market_item()
        item["age_minutes"] = 25.0

        with self.assertRaisesRegex(
            ValueError,
            "Market data is stale",
        ):
            self.bot.analyze_market("BTC/USD", item)

        self.bot.strategy_engine.analyze.assert_not_called()

    def test_invalid_market_data_age_is_rejected(self):
        item = self.market_item()
        item["age_minutes"] = float("nan")

        with self.assertRaisesRegex(
            ValueError,
            "Invalid market data age",
        ):
            self.bot.analyze_market("BTC/USD", item)

        self.bot.strategy_engine.analyze.assert_not_called()


if __name__ == "__main__":
    unittest.main(verbosity=2)
