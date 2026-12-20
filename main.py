
import logging
import time

from market_data import fetch_market_data
from indicators import TechnicalIndicators
from signal_engine import SignalEngine
from telegram_bot import TelegramBot

PROJECT = "FANDOGH ULTIMATE AI"
INTERVAL_SECONDS = 300

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(message)s"
)


def market_name(market):
    return {
        "BTC/USD": "بیت‌کوین",
        "XAU/USD": "طلا"
    }.get(market, market)


def main():

    bot = TelegramBot()
    engine = SignalEngine()

    bot.send_status(
        "ربات فعال شد.\n"
        "حالت: تحلیل آموزشی\n"
        "بازه بررسی: هر ۵ دقیقه"
    )

    while True:

        try:
            markets = fetch_market_data()

            for market, item in markets.items():

                if item.get("status") != "OK":
                    logging.warning(
                        "%s: %s",
                        market,
                        item.get("error")
                    )
                    continue

                try:
                    indicators = TechnicalIndicators.calculate(
                        item["candles"]
                    )

                    report = engine.generate_signal(
                        market=market,
                        indicators=indicators,
                        candles=item["candles"]
                    )

                    message = engine.format_telegram(report)

                    bot.send_message(message)

                    logging.info(
                        "%s analysis sent",
                        market
                    )

                except Exception:
                    logging.exception(
                        "%s analysis error",
                        market
                    )

        except Exception:
            logging.exception("Main cycle error")

        time.sleep(INTERVAL_SECONDS)


if __name__ == "__main__":
    main()
