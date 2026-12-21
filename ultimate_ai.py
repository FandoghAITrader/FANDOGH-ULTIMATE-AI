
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
                "💎 FANDOGH ULTIMATE AI\n\n"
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
            "💎 FANDOGH ULTIMATE AI",
            "",
            f"📊 Market: {market}",
            f"💰 Price: {values['price']:.4f}",
            f"📈 RSI: {values['rsi']:.2f}",
            f"📊 EMA20: {values['ema20']:.4f}",
            f"📊 EMA50: {values['ema50']:.4f}",
            f"📊 EMA100: {values['ema100']:.4f}",
            f"📊 EMA200: {values['ema200']:.4f}",
            "",
            f"🧠 Strategy result: {strategy['signal']}",
            f"🔎 Analysis status: {analysis.get('status')}",
            f"📌 Educational classification: {direction}",
            f"🟢 Long score: {strategy['long_score']}",
            f"🔴 Short score: {strategy['short_score']}",
            f"🟢 Long votes: {strategy['long_votes']}",
            f"🔴 Short votes: {strategy['short_votes']}",
            "",
            "✅ Data validation: PASSED",
            f"🕒 Data age: {age_minutes:.1f} minutes",
            f"⏰ UTC: {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M')}",
            "",
            "📚 EDUCATIONAL PAPER ANALYSIS ONLY",
            "No real orders or trading instructions."
        ]

        for item in strategy.get("strategies", []):
            report.append(
                f"{item['name']}: {item['direction']} "
                f"(score: {item['score']})"
            )

        if direction == "WAIT":
            report.extend([
                "",
                "⏸ Confirmation is insufficient."
            ])

        return "\n".join(report)

    def run(self):

        self.telegram.send_status(
            "Market analysis started.\n"
            "Educational paper mode only."
        )

        markets = fetch_market_data()

        for market in self.markets:

            item = markets.get(market)

            if not item or item.get("status") != "OK":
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
                    "%s analysis failed",
                    market
                )

                self.telegram.send_message(
                    f"⚠️ {market}\n"
                    "Analysis failed. Check logs and market data."
                )

        self.telegram.send_status(
            "Analysis cycle completed.\n"
            "PAPER ONLY."
        )


if __name__ == "__main__":
    bot = UltimateAI()
    bot.run()
