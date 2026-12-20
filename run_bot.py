import logging
import os
import time

from market_data import fetch_market_data
from indicators import calculate_indicators
from signal_engine import SignalEngine
from signal_validator import validate_signal
from telegram_bot import send_message

logging.basicConfig(level=logging.INFO)

BOT_TOKEN = os.getenv("BOT_TOKEN")
CHAT_ID = os.getenv("CHAT_ID")

def run():
    if not BOT_TOKEN or not CHAT_ID:
        raise RuntimeError("Telegram secrets are missing")

    logging.info("FANDOGH ULTIMATE AI started")

    while True:
        try:
            markets = ["BTC/USD", "XAU/USD"]

            for market in markets:
                candles = fetch_market_data(market)

                if candles is None or candles.empty:
                    continue

                data = calculate_indicators(candles)
                signal = SignalEngine().analyze(market, data)

                if validate_signal(signal):
                    message = SignalEngine.format_telegram(signal)
                    send_message(BOT_TOKEN, CHAT_ID, message)

        except Exception:
            logging.exception("Analysis cycle failed")

        time.sleep(300)

if __name__ == "__main__":
    run()
