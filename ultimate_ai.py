
import logging
from datetime import datetime, timezone

from market_data import fetch_market_data
from indicators import TechnicalIndicators
from strategy_engine import StrategyEngine
from signal_engine import SignalEngine
from signal_validator import SignalValidator
from telegram_bot import TelegramBot

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("FANDOGH_ULTIMATE_AI")


class UltimateAI:

    def __init__(self):
        self.telegram = TelegramBot()
        self.strategy_engine = StrategyEngine()
        self.signal_engine = SignalEngine()
        self.validator = SignalValidator()

        self.markets = ["BTC/USD", "XAU/USD"]

    @staticmethod
    def format_number(value, decimals=4):
        try:
            return f"{float(value):,.{decimals}f}"
        except (TypeError, ValueError, OverflowError):
            return "Unavailable"

    def analyze_market(self, market, candles, age_minutes):

        values = TechnicalIndicators.calculate(candles)

        strategy = self.strategy_engine.analyze(
            values,
            candles
        )

        valid_data = self.validator.validate(
            market,
            values,
            strategy
        )

        if not valid_data:
            return (
                "💎 FANDOGH ULTIMATE AI PRO\n\n"
                f"Market: {market}\n"
                "Validation: FAILED\n"
                "Educational report withheld."
            )

        analysis = self.signal_engine.analyze(
            values,
            strategy
        )

        direction = analysis.get("signal", "WAIT")

        report = [
            "💎 FANDOGH ULTIMATE AI PRO",
            "",
            f"📊 Market: {market}",
            f"💰 Price: {self.format_number(values['price'])}",
            "",
            "📈 TREND ANALYSIS",
            f"EMA20: {self.format_number(values['ema20'])}",
            f"EMA50: {self.format_number(values['ema50'])}",
            f"EMA100: {self.format_number(values['ema100'])}",
            f"EMA200: {self.format_number(values['ema200'])}",
            f"ADX14: {self.format_number(values['adx'], 2)}",
            "",
            "⚡ MOMENTUM ANALYSIS",
            f"RSI14: {self.format_number(values['rsi'], 2)}",
            f"MACD Histogram: {self.format_number(values['macd_hist'], 5)}",
            f"Stochastic K: {self.format_number(values['stoch_k'], 2)}",
            f"Stochastic D: {self.format_number(values['stoch_d'], 2)}",
            f"CCI20: {self.format_number(values['cci'], 2)}",
            f"ROC10: {self.format_number(values['roc'], 2)}%",
            "",
            "📊 VOLATILITY & VOLUME",
            f"ATR14: {self.format_number(values['atr'])}",
            f"VWAP: {self.format_number(values['vwap'])}",
            f"OBV: {self.format_number(values['obv'], 2)}",
            f"BB Upper: {self.format_number(values['bb_upper'])}",
            f"BB Middle: {self.format_number(values['bb_middle'])}",
            f"BB Lower: {self.format_number(values['bb_lower'])}",
            "",
            "🧠 STRATEGY ENGINE",
            f"Strategy classification: {strategy['signal']}",
            f"Analysis status: {analysis.get('status', 'Unavailable')}",
            f"Educational classification: {direction}",
            f"Long score: {strategy['long_score']}",
            f"Short score: {strategy['short_score']}",
            f"Long votes: {strategy['long_votes']}",
            f"Short votes: {strategy['short_votes']}",
            "",
            "🔍 STRATEGY DETAILS"
        ]

        for item in strategy.get("strategies", []):

            report.append(
                f"{item['name']}: {item['direction']} "
                f"(score: {item['score']})"
            )

            for reason in item.get("reasons", []):
                report.append(f"  • {reason}")

        report.extend([
            "",
            "✅ Data validation: PASSED",
            f"🕒 Data age: {self.format_number(age_minutes, 1)} minutes",
            f"⏰ UTC: {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M')}",
            "",
            "📚 EDUCATIONAL PAPER ANALYSIS ONLY",
            "No real orders or trading instructions."
        ])

        if direction == "WAIT":
            report.extend([
                "",
                "⏸ Insufficient confirmation.",
                "No educational directional classification."
            ])

        return "\n".join(report)

    def run(self):

        self.telegram.send_status(
            "FANDOGH ULTIMATE AI PRO\n"
            "Educational analysis started.\n"
            "PAPER ONLY."
        )

        markets = fetch_market_data()

        for market in self.markets:

            item = markets.get(market)

            if not item or item.get("status") != "OK":

                self.telegram.send_message(
                    f"⚠️ {market}\n"
                    "Market data unavailable."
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
                    "%s analysis failed",
                    market
                )

                self.telegram.send_message(
                    f"⚠️ {market}\n"
                    "Analysis failed. Check GitHub Actions logs."
                )

        self.telegram.send_status(
            "FANDOGH ULTIMATE AI PRO\n"
            "Analysis cycle completed.\n"
            "PAPER ONLY."
        )


if __name__ == "__main__":
    bot = UltimateAI()
    bot.run()
