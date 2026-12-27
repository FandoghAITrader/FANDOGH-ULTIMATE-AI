"""Build and send a concise monthly PAPER performance summary.

Only trades closed inside the previous UTC calendar month are included.
Open positions are excluded. Net PnL is shown only when every selected
closed trade has a valid R measurement, explicit cost model, and position size.
"""
import json
import logging
from datetime import datetime, timezone

from paper_metrics import PaperMetrics
from telegram_bot import TelegramBot


def previous_month_window(now=None):
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    now = now.astimezone(timezone.utc)
    month_start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    if month_start.month == 1:
        previous_start = month_start.replace(year=month_start.year - 1, month=12)
    else:
        previous_start = month_start.replace(month=month_start.month - 1)
    return previous_start, month_start


def _closed_at(record):
    return PaperMetrics.timestamp_seconds(record.get("closed_at"))


def monthly_records(records, start, end):
    start_ts = start.timestamp()
    end_ts = end.timestamp()
    return [
        record for record in records
        if isinstance(record, dict)
        and record.get("status") == "CLOSED"
        and (timestamp := _closed_at(record)) is not None
        and start_ts <= timestamp < end_ts
    ]


def build_monthly_report(records, now=None):
    start, end = previous_month_window(now)
    selected = monthly_records(records, start, end)
    wins = sum(str(r.get("result", "")).upper() == "WIN" for r in selected)
    losses = sum(str(r.get("result", "")).upper() == "LOSS" for r in selected)
    mixed = sum(str(r.get("result", "")).upper() == "MIXED" for r in selected)
    breakeven = sum(str(r.get("result", "")).upper() == "BREAKEVEN" for r in selected)

    measured = []
    for record in selected:
        value = PaperMetrics.trade_r_multiple(record)
        if value is not None:
            measured.append((record, value))

    gross_r = sum(value for _, value in measured) if measured else None
    net_values = [
        PaperMetrics.trade_net_metrics(record)
        for record, _ in measured
    ]
    # Never present a partial net result as the month's overall net result.
    # Every closed trade in the reporting window must have valid R data and
    # complete explicit cost/position inputs before a net total is published.
    net_complete = (
        bool(selected)
        and len(measured) == len(selected)
        and len(net_values) == len(selected)
        and all(value is not None for value in net_values)
    )
    net_r = sum(value["net_r"] for value in net_values) if net_complete else None

    month_label = start.strftime("%Y-%m")
    gross_text = f"{gross_r:+.2f}R" if gross_r is not None else "قابل محاسبه نیست"
    net_text = f"{net_r:+.2f}R" if net_r is not None else "محاسبه نشده؛ مدل هزینه/حجم کامل نیست"

    return "\n".join([
        f"📊 خلاصه عملکرد ماهانه فندق | {month_label}",
        "━━━━━━━━━━━━━━━━━━",
        f"🏁 معاملات بسته‌شده: {len(selected)}",
        f"🏆 برد: {wins} | 🔻 باخت: {losses}",
        f"⚖️ مختلط: {mixed} | سربه‌سر: {breakeven}",
        f"📈 عملکرد ناخالص: {gross_text}",
        f"💹 عملکرد خالص: {net_text}",
        f"🧮 معاملات دارای R معتبر: {len(measured)} از {len(selected)}",
        "━━━━━━━━━━━━━━━━━━",
        "فقط معاملات بسته‌شده در ماه قبل (UTC) محاسبه شده‌اند؛ معاملات باز حذف شده‌اند.",
        "حالت سیستم: PAPER ONLY — نتیجه تاریخی تضمین عملکرد آینده نیست.",
    ])


def main():
    logging.basicConfig(level=logging.INFO)
    try:
        with open("performance.json", "r", encoding="utf-8") as file:
            records = json.load(file)
    except FileNotFoundError as error:
        raise RuntimeError("Restored PAPER performance state is missing") from error
    if not isinstance(records, list):
        raise RuntimeError("PAPER performance state has an invalid structure")

    message = build_monthly_report(records)
    bot = TelegramBot()
    try:
        if not bot.send_message(message):
            raise RuntimeError("Telegram rejected the monthly PAPER report")
        logging.info("Monthly PAPER summary delivered.")
    finally:
        bot.close()


if __name__ == "__main__":
    main()
