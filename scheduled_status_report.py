"""Send a concise live-only PAPER position monitor to Telegram.

Closed-trade history and cumulative performance are intentionally excluded.
Individual lifecycle events are delivered by the five-minute trading cycle.
"""
import logging
from datetime import datetime, timezone

from run_cycle import monitoring_report
from ultimate_ai import UltimateAI, fetch_market_data


def build_live_status_report(bot, market_results, now=None):
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    now = now.astimezone(timezone.utc)
    return (
        "💎 فندق آلتیمیت AI | پایش زنده معاملات\n"
        f"🕒 زمان گزارش: {now.strftime('%Y-%m-%d %H:%M:%S UTC')}\n"
        "🧪 حالت: PAPER ONLY\n"
        "━━━━━━━━━━━━━━━━━━\n"
        + monitoring_report(bot, market_results)
    )


def main():
    logging.basicConfig(level=logging.INFO)
    bot = UltimateAI()
    try:
        try:
            market_results = fetch_market_data()
            if not isinstance(market_results, dict):
                market_results = {}
        except Exception as error:
            logging.exception("Market snapshot failed during live reporting")
            market_results = {
                market: {
                    "status": "ERROR",
                    "error": f"خطا در دریافت داده ({type(error).__name__})",
                }
                for market in bot.MARKETS
            }

        report = build_live_status_report(bot, market_results)
        if not bot.telegram.send_message(report):
            raise RuntimeError("Telegram rejected the live PAPER status report")
        logging.info("Live PAPER position report delivered.")
    finally:
        bot.telegram.close()


if __name__ == "__main__":
    main()
