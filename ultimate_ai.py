import logging
from datetime import datetime, timezone

from market_data import fetch_market_data
from indicators import TechnicalIndicators
from telegram_bot import TelegramBot

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("FANDOGH_ULTIMATE_AI")


class UltimateAI:

    def __init__(self):
        self.telegram = TelegramBot()
        self.markets = ["BTC/USD", "XAU/USD"]

    def classify_market(self, values):

        required = [
            "price", "ema20", "ema50", "ema100",
            "ema200", "rsi", "macd", "macd_signal",
            "bb_upper", "bb_lower"
        ]

        if not isinstance(values, dict):
            raise ValueError("Invalid indicator data")

        for key in required:
            if key not in values:
                raise ValueError(f"Missing indicator: {key}")

            if values[key] is None:
                raise ValueError(f"Empty indicator: {key}")

        price = float(values["price"])
        ema20 = float(values["ema20"])
        ema50 = float(values["ema50"])
        ema100 = float(values["ema100"])
        ema200 = float(values["ema200"])
        rsi = float(values["rsi"])
        macd = float(values["macd"])
        macd_signal = float(values["macd_signal"])

        import math

        numbers = [
            price, ema20, ema50, ema100, ema200,
            rsi, macd, macd_signal,
            float(values["bb_upper"]),
            float(values["bb_lower"])
        ]

        if not all(math.isfinite(x) for x in numbers):
            raise ValueError("Non-finite indicator data")

        if price <= 0 or not 0 <= rsi <= 100:
            raise ValueError("Invalid price or RSI")

        bullish = sum([
            price > ema20,
            ema20 > ema50,
            ema50 > ema100,
            ema100 > ema200,
            rsi > 55,
            macd > macd_signal
        ])

        bearish = sum([
            price < ema20,
            ema20 < ema50,
            ema50 < ema100,
            ema100 < ema200,
            rsi < 45,
            macd < macd_signal
        ])

        if bullish >= 5:
            trend = "صعودی"
            reason = "هم‌جهتی میانگین‌ها و مومنتوم مثبت"

        elif bearish >= 5:
            trend = "نزولی"
            reason = "هم‌جهتی میانگین‌ها و مومنتوم منفی"

        elif abs(bullish - bearish) <= 1:
            trend = "خنثی"
            reason = "جهت مشخصی در اندیکاتورها دیده نمی‌شود"

        else:
            trend = "در حال تغییر"
            reason = "نشانه‌های بازار هنوز هم‌جهت نیستند"

        strength = int(max(bullish, bearish) / 6 * 100)

        return {
            "trend": trend,
            "strength": strength,
            "reason": reason,
            "price": round(price, 4),
            "rsi": round(rsi, 2),
            "ema20": round(ema20, 4),
            "ema50": round(ema50, 4),
            "ema100": round(ema100, 4),
            "ema200": round(ema200, 4)
        }

    def analyze_market(self, market, candles, age_minutes):

        values = TechnicalIndicators.calculate(candles)
        result = self.classify_market(values)

        return f"""
💎 FANDOGH ULTIMATE AI

📊 Market: {market}

💰 Price: {result['price']}

📈 Trend: {result['trend']}

💪 Alignment Score: {result['strength']}/100

📉 RSI: {result['rsi']}

📊 EMA20: {result['ema20']}
📊 EMA50: {result['ema50']}
📊 EMA100: {result['ema100']}
📊 EMA200: {result['ema200']}

🧠 Analysis:
{result['reason']}

🕒 Data age: {age_minutes:.1f} minutes

⏰ UTC:
{datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M')}

⚙️ PAPER ANALYSIS ONLY
No real orders.
"""

    def run(self):

        self.telegram.send_status(
            "💎 FANDOGH ULTIMATE AI\n"
            "Market analysis started."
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
                    "Analysis failed. Data must be checked."
                )


if __name__ == "__main__":

    bot = UltimateAI()
    bot.run()
