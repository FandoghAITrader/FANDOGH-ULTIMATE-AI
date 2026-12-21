
import logging
import time

from ultimate_ai import UltimateAI

PROJECT = "FANDOGH ULTIMATE AI"
INTERVAL_SECONDS = 300

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(message)s"
)


def main():

    logging.info("%s started", PROJECT)

    bot = UltimateAI()

    while True:

        try:
            bot.run()

            logging.info(
                "Market analysis completed"
            )

        except Exception:
            logging.exception(
                "Market analysis failed"
            )

        time.sleep(INTERVAL_SECONDS)


if __name__ == "__main__":
    main()
