
import logging
from datetime import datetime, timezone

from market_data import fetch_market_data
from indicators import TechnicalIndicators
from strategy_engine import StrategyEngine
from signal_engine import SignalEngine
from signal_validator import SignalValidator
from market_intelligence import MarketIntelligence
from liquidity_engine import LiquidityEngine
from order_block_engine import OrderBlockEngine
from multi_timeframe import MultiTimeframeAnalyzer
from performance_engine import PerformanceEngine
from decision_engine import DecisionEngine
from telegram_bot import TelegramBot


logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("FANDOGH_ULTIMATE_AI")


class UltimateAI:

    def __init__(self):
        self.telegram = TelegramBot()
        self.strategy_engine = StrategyEngine()
        self.signal_engine = SignalEngine()
        self.validator = SignalValidator()

        self.market_intelligence = MarketIntelligence()
        self.liquidity_engine = LiquidityEngine()
        self.order_block_engine = OrderBlockEngine()
        self.multi_timeframe = MultiTimeframeAnalyzer()

        self.decision_engine = DecisionEngine()
        self.performance = PerformanceEngine()

        self.markets = ["BTC/USD", "XAU/USD"]

    @staticmethod
    def format_number(value, decimals=4):
        try:
            number = float(value)
            if number != number or abs(number) == float("inf"):
                return "Unavailable"
            return f"{number:,.{decimals}f}"
        except (TypeError, ValueError, OverflowError):
            return "Unavailable"

    @staticmethod
    def safe_analyze(engine, candles, name):
        try:
            result = engine.analyze(candles)
            if not isinstance(result, dict):
                raise ValueError("Invalid analysis result")
            return result
        except Exception:
            logger.exception("%s analysis failed", name)
            return {
                "status": "ERROR",
                "reasons": ["Analysis unavailable"]
            }

    def format_blocks(self, blocks):
        if not isinstance(blocks, list) or not blocks:
            return ["No confirmed candidate zones available."]

        lines = []
        for index, block in enumerate(blocks[-3:], 1):
            if not isinstance(block, dict):
                continue

            lines.append(
                f"{index}. Low: {self.format_number(block.get('low'))} | "
                f"High: {self.format_number(block.get('high'))} | "
                f"Status: {block.get('status', 'UNKNOWN')}"
            )

        return lines or ["No valid candidate zones available."]

    def analyze_market(
        self,
        market,
        candles,
        age_minutes,
        timeframe_data=None
    ):
        values = TechnicalIndicators.calculate(candles)

        if not isinstance(values, dict):
            raise ValueError("Indicator calculation returned invalid data")

        strategy = self.strategy_engine.analyze(values, candles)

        if not isinstance(strategy, dict):
            raise ValueError("Strategy engine returned invalid data")

        valid_data = self.validator.validate(
            market, values, strategy
        )

        if not valid_data:
            return (
                "💎 FANDOGH ULTIMATE AI PRO\n\n"
                f"Market: {market}\n"
                "Validation: FAILED\n"
                "Educational report withheld.\n"
                "PAPER ONLY."
            )

        analysis = self.signal_engine.analyze(values, strategy)

        structure = self.safe_analyze(
            self.market_intelligence, candles, "Market Intelligence"
        )

        liquidity = self.safe_analyze(
            self.liquidity_engine, candles, "Liquidity Engine"
        )

        order_blocks = self.safe_analyze(
            self.order_block_engine, candles, "Order Block Engine"
        )

        if not isinstance(timeframe_data, dict):
            timeframe_data = {}

        try:
            mtf = self.multi_timeframe.analyze(timeframe_data)
            if not isinstance(mtf, dict):
                raise ValueError("Invalid multi-timeframe result")
        except Exception:
            logger.exception("Multi-timeframe analysis failed")
            mtf = {
                "status": "ERROR",
                "alignment": "UNAVAILABLE",
                "overall_trend": "UNAVAILABLE",
                "timeframes": {},
                "bullish_timeframes": 0,
                "bearish_timeframes": 0,
                "neutral_timeframes": 0
            }

        decision_indicators = {
            "price": values.get("price"),
            "adx": values.get("adx"),
            "ema20": values.get("ema20"),
            "ema50": values.get("ema50"),
            "ema200": values.get("ema200"),
            "rsi": values.get("rsi"),
            "macd_histogram": values.get("macd_hist")
        }

        decision_structure = dict(structure)
        decision_structure["market_trend"] = structure.get(
            "trend", "UNKNOWN"
        )

        try:
            decision = self.decision_engine.analyze(
                indicators=decision_indicators,
                strategy=strategy,
                market_structure=decision_structure,
                liquidity=liquidity,
                order_blocks=order_blocks,
                multi_timeframe=mtf
            )

            if not isinstance(decision, dict):
                raise ValueError("Invalid decision result")

        except Exception:
            logger.exception("Decision engine failed")
            decision = {
                "decision": "WAIT",
                "direction": "NONE",
                "long_score": 0,
                "short_score": 0,
                "confidence": 0,
                "reasons": ["Decision engine unavailable"],
                "status": "ERROR"
            }

        final_direction = decision.get("direction", "NONE")

        if final_direction not in ("LONG", "SHORT"):
            final_direction = "NONE"

        def metric(key, decimals=4):
            return self.format_number(values.get(key), decimals)

        report = [
            "💎 FANDOGH ULTIMATE AI PRO",
            "",
            f"📊 Market: {market}",
            f"💰 Price: {metric('price')}",
            "",
            "📈 TREND ANALYSIS",
            f"EMA20: {metric('ema20')}",
            f"EMA50: {metric('ema50')}",
            f"EMA100: {metric('ema100')}",
            f"EMA200: {metric('ema200')}",
            f"ADX14: {metric('adx', 2)}",
            f"+DI: {metric('plus_di', 2)}",
            f"-DI: {metric('minus_di', 2)}",
            "",
            "⚡ MOMENTUM ANALYSIS",
            f"RSI14: {metric('rsi', 2)}",
            f"MACD Histogram: {metric('macd_hist', 5)}",
            f"Stochastic K: {metric('stoch_k', 2)}",
            f"Stochastic D: {metric('stoch_d', 2)}",
            f"CCI20: {metric('cci', 2)}",
            f"ROC10: {metric('roc', 2)}%",
            "",
            "📊 VOLATILITY & VOLUME",
            f"ATR14: {metric('atr')}",
            f"VWAP: {metric('vwap')}",
            f"OBV: {metric('obv', 2)}",
            f"BB Upper: {metric('bb_upper')}",
            f"BB Middle: {metric('bb_middle')}",
            f"BB Lower: {metric('bb_lower')}",
            "",
            "🧠 STRATEGY ENGINE",
            f"Strategy result: {strategy.get('signal', 'WAIT')}",
            f"Analysis status: {analysis.get('status', 'Unavailable')}",
            f"Educational classification: {analysis.get('signal', 'WAIT')}",
            f"Long score: {strategy.get('long_score', 0)}",
            f"Short score: {strategy.get('short_score', 0)}",
            f"Long votes: {strategy.get('long_votes', 0)}",
            f"Short votes: {strategy.get('short_votes', 0)}",
            "",
            "🔍 STRATEGY DETAILS"
        ]

        for item in strategy.get("strategies", []):
            if not isinstance(item, dict):
                continue

            report.append(
                f"{item.get('name', 'Strategy')}: "
                f"{item.get('direction', 'N/A')} "
                f"(score: {item.get('score', 0)})"
            )

            for reason in item.get("reasons", []):
                report.append(f"  • {reason}")

        report.extend([
            "",
            "🏛 MARKET STRUCTURE INTELLIGENCE",
            f"Status: {structure.get('status', 'Unavailable')}",
            f"Market trend: {structure.get('trend', 'UNKNOWN')}",
            f"Structure: {structure.get('structure', 'UNKNOWN')}",
            f"Structure event: {structure.get('structure_event', 'NONE')}",
            f"Swing high: {self.format_number(structure.get('swing_high'))}",
            f"Swing low: {self.format_number(structure.get('swing_low'))}",
            f"Liquidity sweep: {structure.get('liquidity_sweep', 'NONE')}",
            f"Equal highs: {structure.get('equal_highs', False)}",
            f"Equal lows: {structure.get('equal_lows', False)}",
            f"Fair Value Gap: {structure.get('fvg', 'NONE')}",
            f"FVG size: {self.format_number(structure.get('fvg_size'))}",
            "",
            "Structure observations:"
        ])

        for reason in structure.get("reasons", []):
            report.append(f"• {reason}")

        report.extend([
            "",
            "💧 LIQUIDITY ENGINE",
            f"Status: {liquidity.get('status', 'Unavailable')}",
            f"Buy-side liquidity: {liquidity.get('buy_side_liquidity', [])}",
            f"Sell-side liquidity: {liquidity.get('sell_side_liquidity', [])}",
            f"Equal highs: {liquidity.get('equal_highs', False)}",
            f"Equal lows: {liquidity.get('equal_lows', False)}",
            f"Buy-side sweep: {liquidity.get('buy_side_sweep', False)}",
            f"Sell-side sweep: {liquidity.get('sell_side_sweep', False)}",
            f"Volume expansion: {liquidity.get('volume_expansion', False)}",
            "",
            "Liquidity observations:"
        ])

        for reason in liquidity.get("reasons", []):
            report.append(f"• {reason}")

        report.extend([
            "",
            "📦 ORDER BLOCK ENGINE",
            f"Status: {order_blocks.get('status', 'Unavailable')}",
            "Bullish order blocks:"
        ])

        report.extend(
            self.format_blocks(order_blocks.get("bullish_order_blocks", []))
        )

        report.append("Bearish order blocks:")

        report.extend(
            self.format_blocks(order_blocks.get("bearish_order_blocks", []))
        )

        demand = order_blocks.get("nearest_demand")
        supply = order_blocks.get("nearest_supply")

        report.extend([
            "",
            "Nearest demand: " + (
                f"{self.format_number(demand.get('low'))} - "
                f"{self.format_number(demand.get('high'))}"
                if isinstance(demand, dict) else "Unavailable"
            ),
            "Nearest supply: " + (
                f"{self.format_number(supply.get('low'))} - "
                f"{self.format_number(supply.get('high'))}"
                if isinstance(supply, dict) else "Unavailable"
            ),
            "",
            "Order block observations:"
        ])

        for reason in order_blocks.get("reasons", []):
            report.append(f"• {reason}")

        report.extend([
            "",
            "🕒 MULTI-TIMEFRAME ANALYSIS",
            f"Overall trend: {mtf.get('overall_trend', 'UNAVAILABLE')}",
            f"Alignment: {mtf.get('alignment', 'UNAVAILABLE')}",
            f"Bullish timeframes: {mtf.get('bullish_timeframes', 0)}",
            f"Bearish timeframes: {mtf.get('bearish_timeframes', 0)}",
            f"Neutral timeframes: {mtf.get('neutral_timeframes', 0)}"
        ])

        for timeframe, result in mtf.get("timeframes", {}).items():
            if isinstance(result, dict):
                report.append(
                    f"{timeframe}: {result.get('trend', 'UNKNOWN')}"
                )

        if not timeframe_data:
            report.append("⚠️ Independent timeframe data unavailable.")

        report.extend([
            "",
            "🤖 AI DECISION ENGINE",
            f"Decision: {decision.get('decision', 'WAIT')}",
            f"Analytical direction: {final_direction}",
            f"Long score: {decision.get('long_score', 0)}",
            f"Short score: {decision.get('short_score', 0)}",
            f"Score difference: {decision.get('score_difference', 0)}",
            f"Confidence score: {decision.get('confidence', 0)}%",
            "",
            "Decision reasons:"
        ])

        for reason in decision.get("reasons", []):
            report.append(f"• {reason}")

        try:
            stats = self.performance.statistics()
            total_signals = stats.get("total_signals", 0)
        except Exception:
            logger.exception("Performance statistics failed")
            total_signals = "Unavailable"

        report.extend([
            "",
            "📚 PAPER PERFORMANCE",
            f"Recorded signals: {total_signals}",
            "",
            f"✅ Data validation: {'PASSED' if valid_data else 'FAILED'}",
            f"🕒 Data age: {self.format_number(age_minutes, 1)} minutes",
            f"⏰ UTC: {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M')}",
            "",
            "📚 EDUCATIONAL PAPER ANALYSIS ONLY",
            "No real orders. No live trading.",
            "Confidence is not a probability of success.",
            "Market indicators are not guarantees.",
            "Structure analysis is preliminary.",
            "Order blocks and liquidity are candidate observations."
        ])

        if market == "XAU/USD":
            report.extend([
                "",
                "ℹ️ Gold volume may represent tick volume,",
                "not centralized exchange trading volume."
            ])

        if final_direction == "NONE":
            report.extend([
                "",
                "⏸ No confirmed directional bias.",
                "Waiting for stronger agreement."
            ])

        else:
            try:
                signal_id = self.performance.register_signal({
                    "market": market,
                    "signal": final_direction,
                    "strategy": "AI_DECISION_ENGINE",
                    "entry": values.get("price"),
                    "timeframe": "5m"
                })

                report.extend([
                    "",
                    f"📝 Paper analysis recorded: #{signal_id}",
                    f"Direction: {final_direction}",
                    f"Reference price: {metric('price')}",
                    "No real order was placed."
                ])

            except Exception:
                logger.exception("Paper performance registration failed")
                report.append("⚠️ Paper performance registration failed.")

        return "\n".join(report)

    def run(self):
        try:
            self.telegram.send_status(
                "FANDOGH ULTIMATE AI PRO\n"
                "Educational analysis started.\n"
                "PAPER ONLY."
            )
        except Exception:
            logger.exception("Telegram start status failed")

        try:
            markets = fetch_market_data()
        except Exception:
            logger.exception("Market data collection failed")
            self.telegram.send_message("⚠️ Market data collection failed.")
            return

        if not isinstance(markets, dict):
            self.telegram.send_message("⚠️ Invalid market data response.")
            return

        for market in self.markets:
            item = markets.get(market)

            if not isinstance(item, dict) or item.get("status") != "OK":
                self.telegram.send_message(
                    f"⚠️ {market}\nMarket data unavailable."
                )
                continue

            try:
                report = self.analyze_market(
                    market,
                    item["candles"],
                    item["age_minutes"],
                    item.get("timeframes", {})
                )
                self.telegram.send_message(report)

            except Exception:
                logger.exception("%s analysis failed", market)
                self.telegram.send_message(
                    f"⚠️ {market}\n"
                    "Analysis failed. Check GitHub Actions logs."
                )

        try:
            self.telegram.send_status(
                "FANDOGH ULTIMATE AI PRO\n"
                "Analysis cycle completed.\n"
                "PAPER ONLY."
            )
        except Exception:
            logger.exception("Telegram completion status failed")


if __name__ == "__main__":
    bot = UltimateAI()
    bot.run()
