
import logging
import time

from market_data import fetch_market_data
from indicators import TechnicalIndicators
from signal_engine import SignalEngine
from signal_validator import SignalValidator
from telegram_bot import TelegramBot

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(message)s"
)


def run():
    logging.info("FANDOGH ULTIMATE AI started")

    bot = TelegramBot()
    indicator_engine = TechnicalIndicators()
    signal_engine = SignalEngine()
    validator = SignalValidator()

    bot.send_status(
        "FANDOGH ULTIMATE AI\n"
        "Paper analysis system started.\n"
        "No real trades."
    )

    while True:
        try:
            market_results = fetch_market_data()

            for market, result in market_results.items():

                if result.get("status") != "OK":
                    logging.warning(
                        "%s unavailable: %s",
                        market,
                        result.get("error")
                    )
                    continue

                candles = result["candles"]
                indicators = indicator_engine.calculate(candles)

                report = signal_engine.generate_signal(
                    market,
                    indicators,
                    candles
                )

                if report.get("signal") in ("LONG", "SHORT"):
                    if validator.validate(report):
                        logging.info(
                            "%s paper signal generated",
                            market
                        )
                        bot.send_signal(report)
                    else:
                        logging.warning(
                            "%s signal rejected",
                            market
                        )
                else:
                    logging.info("%s: WAIT", market)

        except Exception:
            logging.exception("Analysis cycle failed")

        time.sleep(300)


if __name__ == "__main__":
    run()
