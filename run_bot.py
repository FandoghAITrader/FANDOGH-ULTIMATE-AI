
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

CYCLE_SECONDS = 300


def run():

    logging.info("FANDOGH ULTIMATE AI started")

    bot = TelegramBot()
    indicator_engine = TechnicalIndicators()
    signal_engine = SignalEngine()
    validator = SignalValidator()

    bot.send_status(
        "Paper analysis system started.\n"
        "Mode: PAPER ONLY\n"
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

                indicators = indicator_engine.calculate(
                    candles
                )

                report = signal_engine.generate_signal(
                    market,
                    indicators,
                    candles
                )

                if report.get("signal") not in (
                    "LONG", "SHORT"
                ):
                    logging.info("%s: WAIT", market)
                    continue

                validation = validator.validate(report)

                if not isinstance(validation, dict):
                    logging.error(
                        "%s: invalid validator response",
                        market
                    )
                    continue

                if validation.get("valid") is True:

                    logging.info(
                        "%s paper signal generated",
                        market
                    )

                    bot.send_signal(report)

                else:
                    logging.warning(
                        "%s signal rejected: %s",
                        market,
                        validation.get("errors", [])
                    )

        except Exception:
            logging.exception("Analysis cycle failed")

        logging.info(
            "Next analysis in %s seconds",
            CYCLE_SECONDS
        )

        time.sleep(CYCLE_SECONDS)


if __name__ == "__main__":
    run()
