"""Send a read-only two-hour PAPER status report to Telegram.

This command restores no state and never analyzes or registers a trade signal.
The workflow supplies the already-restored paper records and current market
snapshot; this module only formats and delivers a status message.
"""
from collections import Counter
from datetime import datetime, timedelta, timezone


def _timestamp(value):
    if value is None:
        return None
    try:
        numeric = float(value)
        if abs(numeric) >= 100_000_000_000:
            numeric /= 1000
        return datetime.fromtimestamp(numeric, tz=timezone.utc)
    except (TypeError, ValueError, OverflowError, OSError):
        pass
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed.astimezone(timezone.utc)
    except (TypeError, ValueError, OverflowError):
        return None


def _recent(value, cutoff):
    parsed = _timestamp(value)
    return parsed is not None and cutoff <= parsed


def _count(records, predicate):
    return sum(1 for item in records if isinstance(item, dict) and predicate(item))


def build_two_hour_report(
    core_report,
    performance_records,
    opportunity_records,
    market_results,
    now=None,
):
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    now = now.astimezone(timezone.utc)
    cutoff = now - timedelta(hours=2)

    performance_records = (
        performance_records if isinstance(performance_records, list) else []
    )
    opportunity_records = (
        opportunity_records if isinstance(opportunity_records, list) else []
    )
    market_results = market_results if isinstance(market_results, dict) else {}

    open_count = _count(
        performance_records,
        lambda r: r.get("status") in ("OPEN", "REVIEW_REQUIRED"),
    )
    review_count = _count(
        performance_records,
        lambda r: r.get("status") == "REVIEW_REQUIRED",
    )
    closed_count = _count(
        performance_records,
        lambda r: r.get("status") == "CLOSED",
    )
    wins = _count(
        performance_records,
        lambda r: r.get("status") == "CLOSED" and r.get("result") == "WIN",
    )
    losses = _count(
        performance_records,
        lambda r: r.get("status") == "CLOSED" and r.get("result") == "LOSS",
    )
    recent_opened = _count(
        performance_records,
        lambda r: _recent(r.get("created_at"), cutoff),
    )
    recent_closed = _count(
        performance_records,
        lambda r: _recent(r.get("closed_at"), cutoff),
    )

    recent_event_statuses = Counter()
    recent_rejections = Counter()
    recent_event_count = 0
    recent_observations = 0
    for opportunity in opportunity_records:
        if not isinstance(opportunity, dict):
            continue
        events = opportunity.get("events", [])
        if not isinstance(events, list):
            continue
        for event in events:
            if not isinstance(event, dict):
                continue
            observed_at = event.get("last_seen") or event.get("time")
            if not _recent(observed_at, cutoff):
                continue
            status = str(event.get("status") or "UNKNOWN")[:80]
            recent_event_statuses[status] += 1
            recent_event_count += 1
            try:
                occurrences = int(event.get("occurrences", 1) or 1)
            except (TypeError, ValueError, OverflowError):
                occurrences = 1
            if isinstance(event.get("occurrences"), bool) or occurrences < 1:
                occurrences = 1
            recent_observations += occurrences
            reason = str(event.get("reason") or "").strip()
            if status.startswith("REJECTED_") and reason:
                recent_rejections[reason[:180]] += occurrences

    health_lines = []
    for market in ("BTC/USD", "XAU/USD"):
        item = market_results.get(market)
        if not isinstance(item, dict) or item.get("status") != "OK":
            reason = item.get("error", "داده معتبر دریافت نشد") if isinstance(item, dict) else "داده دریافت نشد"
            health_lines.append(f"❌ {market}: {str(reason)[:160]}")
            continue
        age = item.get("age_minutes")
        source = item.get("data_source", "نامشخص")
        symbol = item.get("source_symbol", "نامشخص")
        health_lines.append(
            f"✅ {market}: داده معتبر | تازگی: {age if age is not None else 'نامشخص'} دقیقه | منبع: {source} ({symbol})"
        )

    lines = [
        "💎 گزارش جامع دو ساعته فندق آلتیمیت AI",
        f"🕒 زمان گزارش: {now.strftime('%Y-%m-%d %H:%M:%S UTC')}",
        "🧪 حالت اجرا: PAPER ONLY — بدون سفارش واقعی",
        "━━━━━━━━━━━━━━━━━━",
        "📌 فعالیت دو ساعت اخیر",
        f"🆕 سیگنال‌های ثبت‌شده: {recent_opened}",
        f"🏁 معاملات بسته‌شده: {recent_closed}",
        f"🔎 رویدادهای فرصت بازار: {recent_event_count}",
        f"🔁 مشاهده‌های فشرده‌شده: {recent_observations}",
        "وضعیت رویدادها: " + (
            " | ".join(f"{key}: {value}" for key, value in sorted(recent_event_statuses.items()))
            if recent_event_statuses else "در این بازه رویداد ممیزی ثبت نشده است."
        ),
        "━━━━━━━━━━━━━━━━━━",
        "📚 وضعیت تجمعی معاملات آزمایشی",
        f"🟡 باز: {open_count} | ⚠️ نیازمند بررسی: {review_count}",
        f"📦 بسته‌شده: {closed_count} | 🏆 مثبت: {wins} | 🔻 منفی: {losses}",
        "━━━━━━━━━━━━━━━━━━",
        "🧠 مهم‌ترین دلایل رد فرصت‌ها در دو ساعت اخیر",
    ]
    if recent_rejections:
        lines.extend(
            f"• {reason} — {count}"
            for reason, count in recent_rejections.most_common(5)
        )
    else:
        lines.append("در این بازه دلیل رد جدیدی ثبت نشده است.")

    lines.extend([
        "━━━━━━━━━━━━━━━━━━",
        "🩺 سلامت دریافت داده بازار",
        *health_lines,
        "━━━━━━━━━━━━━━━━━━",
        core_report.replace(
            "📋 گزارش دوره‌ای ۳۰ دقیقه‌ای فندق آلتیمیت AI",
            "📊 تحلیل فنی و پایش معاملات",
        ),
        "━━━━━━━━━━━━━━━━━━",
        "🧾 جزئیات آخرین معاملات بسته‌شده",
    ])
    return "\\n".join(lines)


def main():
    import logging
    import os

    from run_cycle import (
        build_report,
        closed_history_report,
    )
    from ultimate_ai import UltimateAI, fetch_market_data

    logging.basicConfig(level=logging.INFO)
    bot = UltimateAI()
    try:
        try:
            market_results = fetch_market_data()
            if not isinstance(market_results, dict):
                market_results = {}
        except Exception as error:
            logging.exception("Market snapshot failed during scheduled reporting")
            market_results = {
                market: {
                    "status": "ERROR",
                    "error": f"خطا در دریافت داده ({type(error).__name__})",
                }
                for market in bot.MARKETS
            }
        core = build_report(bot, market_results)
        report = build_two_hour_report(
            core,
            getattr(bot.performance, "records", []),
            bot.opportunity_audit._read_records()
            if hasattr(bot.opportunity_audit, "_read_records")
            else _load_opportunities(),
            market_results,
        )
        report += "\\n" + closed_history_report(bot, limit=5)
        if not bot.telegram.send_message(report):
            raise RuntimeError("Telegram rejected the two-hour status report")
        logging.info("Two-hour PAPER status report delivered.")
    finally:
        bot.telegram.close()


def _load_opportunities():
    import json
    from pathlib import Path
    path = Path("opportunities.json")
    if not path.is_file():
        return []
    data = json.loads(path.read_text(encoding="utf-8"))
    return data if isinstance(data, list) else []


if __name__ == "__main__":
    main()
