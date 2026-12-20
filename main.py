
import logging
import time
import json
import os

from market_data import fetch_market_data
from indicators import TechnicalIndicators
from signal_engine import SignalEngine
from signal_validator import SignalValidator
from telegram_bot import TelegramBot
from performance_engine import PerformanceEngine

PROJECT = "FANDOGH ULTIMATE AI"
INTERVAL_SECONDS = 300
ACCOUNT_BALANCE = 1000
SENT_FILE = "sent_signals.json"

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(message)s"
)


def load_sent():
    try:
        with open(SENT_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    except (OSError, json.JSONDecodeError):
        return {}


def save_sent(data):
    temp = SENT_FILE + ".tmp"
    with open(temp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    os.replace(temp, SENT_FILE)


def format_persian(report):

    market = (
        "بیت‌کوین" if report["market"] == "BTC/USD"
        else "طلا"
    )

    signal = (
        "🟢 خرید (LONG)" if report["signal"] == "LONG"
        else "🔴 فروش (SHORT)"
    )

    targets = report["take_profits"][:3]

    return (
        "💎 FANDOGH ULTIMATE AI\n"
        "━━━━━━━━━━━━━━\n"
        f"بازار: {market}\n"
        f"نوع سیگنال: {signal}\n\n"
        f"قیمت ورود: {report['entry']}\n"
        f"حد ضرر: {report['stop_loss']}\n\n"
        f"حد سود ۱: {targets[0]}\n"
        f"حد سود ۲: {targets[1]}\n"
        f"حد سود ۳: {targets[2]}\n\n"
        f"ریسک محاسباتی: {report['risk_percent']}٪\n"
        "وضعیت: آزمایشی (PAPER ONLY)\n"
        "━━━━━━━━━━━━━━"
    )


def run_cycle(bot, engine, performance, sent):

    markets = fetch_market_data()

    for market, item in markets.items():

        if item.get("status") != "OK":
            logging.warning(
                "%s unavailable: %s",
                market,
                item.get("error")
            )
            continue

        candles = item["candles"]

        try:
            indicators = TechnicalIndicators.calculate(
                candles
            )

            report = engine.generate_signal(
                market=market,
                indicators=indicators,
                candles=candles,
                account_balance=ACCOUNT_BALANCE
            )

            if report["signal"] == "WAIT":
                logging.info("%s: WAIT", market)
                continue

            validation = SignalValidator.validate(report)

            if not validation["valid"]:
                logging.error(
                    "%s invalid: %s",
                    market,
                    validation["errors"]
                )
                continue

            key = (
                f"{market}_{report['signal']}_"
                f"{candles['time'].iloc[-1]}"
            )

            if sent.get(market) == key:
                logging.info("%s duplicate skipped", market)
                continue

            bot.send_message(format_persian(report))

            performance.register_signal(report)

            sent[market] = key
            save_sent(sent)

            logging.info("%s signal sent", market)

        except Exception:
            logging.exception("%s analysis failed", market)


def main():

    bot = TelegramBot()
    engine = SignalEngine()
    performance = PerformanceEngine()
    sent = load_sent()

    bot.send_status(
        "ربات با موفقیت راه‌اندازی شد.\n"
        "حالت: آزمایشی\n"
        "بازه تحلیل: هر ۵ دقیقه"
    )

    while True:
        try:
            run_cycle(
                bot,
                engine,
                performance,
                sent
            )
        except Exception:
            logging.exception("Analysis cycle failed")

        time.sleep(INTERVAL_SECONDS)


if __name__ == "__main__":
    main()
