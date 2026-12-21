
import logging
from datetime import datetime, timezone

from market_data import fetch_market_data
from indicators import TechnicalIndicators
from strategy_engine import StrategyEngine
from signal_engine import SignalEngine
from signal_validator import SignalValidator
from market_intelligence import MarketIntelligence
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

    def analyze_market(self, market, candles, age_minutes):

        values = TechnicalIndicators.calculate(candles)

        strategy = self.strategy_engine.analyze(
            values, candles
        )

        valid_data = self.validator.validate(
            market, values, strategy
        )

        if not valid_data:
            return (
                "💎 FANDOGH ULTIMATE AI PRO\n\n"
                f"Market: {market}\n"
                "Validation: FAILED\n"
                "Educational report withheld."
            )

        analysis = self.signal_engine.analyze(
            values, strategy
        )

        structure = self.market_intelligence.analyze(candles)

        direction = analysis.get("signal", "WAIT")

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
            f"Educational classification: {direction}",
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
            f"Swing high: {self.format_number(structure.get('swing_high'))}",
            f"Swing low: {self.format_number(structure.get('swing_low'))}",
            f"Liquidity sweep: {structure.get('liquidity_sweep', 'NONE')}",
            f"Equal highs: {structure.get('equal_highs', False)}",
            f"Equal lows: {structure.get('equal_lows', False)}",
            f"Fair Value Gap: {structure.get('fvg', 'NONE')}",
            "",
            "Structure observations:"
        ])

        for reason in structure.get("reasons", []):
            report.append(f"• {reason}")

        report.extend([
            "",
            "✅ Data validation: PASSED",
            f"🕒 Data age: {self.format_number(age_minutes, 1)} minutes",
            f"⏰ UTC: {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M')}",
            "",
            "📚 EDUCATIONAL PAPER ANALYSIS ONLY",
            "No real orders. No live trading.",
            "Market indicators are not guarantees.",
            "Structure analysis is preliminary."
        ])

        if market == "XAU/USD":
            report.extend([
                "",
                "ℹ️ Gold volume may represent tick volume,",
                "not centralized exchange trading volume."
            ])

        if direction == "WAIT":
            report.extend([
                "",
                "⏸ Insufficient confirmation.",
                "No directional classification."
            ])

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
            self.telegram.send_message(
                "⚠️ Market data collection failed."
            )
            return

        if not isinstance(markets, dict):
            self.telegram.send_message(
                "⚠️ Invalid market data response."
            )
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
                    item["age_minutes"]
                )

                self.telegram.send_message(report)

            except Exception:
                logger.exception(
                    "%s analysis failed", market
                )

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
