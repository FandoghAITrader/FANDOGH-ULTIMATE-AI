import json
import logging
import os
from datetime import datetime, timezone

from ultimate_ai import UltimateAI, fetch_market_data
from indicators import TechnicalIndicators


logger = logging.getLogger("FANDOGH_CYCLE")

STATE_FILE = "report_state.json"


def load_report_state():
    try:
        with open(STATE_FILE, "r", encoding="utf-8") as file:
            data = json.load(file)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def save_report_state(state):
    temporary = STATE_FILE + ".tmp"
    with open(temporary, "w", encoding="utf-8") as file:
        json.dump(state, file, ensure_ascii=False, indent=2)
    os.replace(temporary, STATE_FILE)


def number(value, digits=2):
    try:
        return f"{float(value):,.{digits}f}"
    except (TypeError, ValueError, OverflowError):
        return "نامشخص"


def market_summary(market, item, bot):
    if not isinstance(item, dict) or item.get("status") != "OK":
        return f"📊 {market}\nوضعیت: داده معتبر دریافت نشد."

    try:
        candles = bot.normalize_candles(item.get("candles"))
        indicators = TechnicalIndicators.calculate(candles)

        price = indicators.get("price")
        ema20 = indicators.get("ema20")
        ema50 = indicators.get("ema50")
        rsi = indicators.get("rsi")
        adx = indicators.get("adx")

        if ema20 is None or ema50 is None:
            trend = "نامشخص"
        elif ema20 > ema50:
            trend = "صعودی"
        elif ema20 < ema50:
            trend = "نزولی"
        else:
            trend = "خنثی"

        age = item.get("age_minutes", "نامشخص")

        return (
            f"📊 {market}\n"
            f"💰 قیمت آخرین کندل: {number(price, 4)}\n"
            f"📈 وضعیت EMA20/EMA50: {trend}\n"
            f"📉 RSI: {number(rsi)}\n"
            f"💪 قدرت روند ADX: {number(adx)}\n"
            f"🕒 تازگی داده: {number(age)} دقیقه"
        )
    except Exception as error:
        logger.exception("%s summary failed", market)
        return (
            f"📊 {market}\n"
            f"وضعیت: خطا در تهیه خلاصه تحلیلی ({type(error).__name__})"
        )


def build_report(bot, market_results):
    sections = [
        market_summary(market, market_results.get(market), bot)
        for market in bot.MARKETS
    ]

    stats = bot.performance.statistics()
    report = (
        "📋 گزارش دوره‌ای فندق آلتیمیت AI\n"
        "━━━━━━━━━━━━━━━━━━\n\n"
        + "\n\n".join(sections)
        + "\n\n━━━━━━━━━━━━━━━━━━\n"
        "📚 وضعیت معاملات آزمایشی\n"
        f"🟡 معاملات باز: {stats.get('open_signals', 0)}\n"
        f"📦 معاملات بسته‌شده: {stats.get('closed_signals', 0)}\n"
        f"🏆 نتایج مثبت ثبت‌شده: {stats.get('wins', 0)}\n"
        f"🔻 نتایج منفی ثبت‌شده: {stats.get('losses', 0)}\n"
        f"⚠️ موارد نیازمند بررسی: {stats.get('review_required', 0)}\n\n"
        "━━━━━━━━━━━━━━━━━━\n"
        "این گزارش تحلیلی است و شاخص‌ها تضمین‌کننده نتیجه آینده نیستند.\n"
        "حالت سیستم: PAPER ONLY"
    )
    return report


def report_due(state, now):
    bucket_minute = 0 if now.minute < 30 else 30
    bucket = now.replace(
        minute=bucket_minute,
        second=0,
        microsecond=0,
    ).isoformat()
    return bucket, state.get("last_report_bucket") != bucket


def run_cycle():
    bot = UltimateAI()

    try:
        bot.deliver_pending_notifications()

        try:
            market_results = fetch_market_data()
        except Exception:
            logger.exception("Market data collection failed")
            bot.telegram.send_status(
                "⚠️ چرخه تحلیل اجرا شد، اما دریافت داده بازار با خطا مواجه شد.\n"
                "در این چرخه سیگنال جدیدی صادر نشد."
            )
            return

        if not isinstance(market_results, dict):
            bot.telegram.send_status(
                "⚠️ پاسخ دریافت داده بازار معتبر نیست.\n"
                "در این چرخه سیگنال جدیدی صادر نشد."
            )
            return

        candidates = []
        market_status = []

        for market in bot.MARKETS:
            item = market_results.get(market)

            if not isinstance(item, dict) or item.get("status") != "OK":
                market_status.append(f"❌ {market}: داده معتبر در دسترس نیست.")
                continue

            try:
                candles = bot.normalize_candles(item.get("candles"))
                bot.evaluate_market_performance(market, candles)

                payload = bot.analyze_market(
                    market,
                    {**item, "candles": candles},
                )

                if payload is not None:
                    candidates.append(payload)
                    market_status.append(
                        f"✅ {market}: نامزد سیگنال تأییدشده."
                    )
                else:
                    market_status.append(
                        f"⏳ {market}: شرایط صدور سیگنال کامل نبود."
                    )

            except Exception as error:
                logger.exception("%s analysis cycle failed", market)
                market_status.append(
                    f"⚠️ {market}: خطا در تحلیل ({type(error).__name__})."
                )

        # فقط بهترین نامزد تأییدشده در هر چرخه ارسال می‌شود.
        if candidates:
            candidates.sort(
                key=lambda item: float(item.get("quality_score", 0)),
                reverse=True,
            )
            best = candidates[0]
            bot.register_and_send(best)
            logger.info(
                "Best approved candidate selected: %s %s score=%s",
                best.get("market"),
                best.get("signal"),
                best.get("quality_score"),
            )
        else:
            bot.telegram.send_status(
                "🔎 گزارش بررسی ۱۵ دقیقه‌ای فندق\n"
                "━━━━━━━━━━━━━━━━━━\n\n"
                "در این چرخه هیچ سیگنال واجد شرایطی تأیید نشد.\n"
                "برای جلوگیری از ارسال سیگنال ضعیف، فیلترها حفظ شدند.\n\n"
                + "\n".join(market_status)
                + "\n\nوضعیت: فقط تحلیل آزمایشی؛ بدون سفارش واقعی."
            )

        # گزارش تحلیلی در اولین اجرای هر بازه نیم‌ساعته ارسال می‌شود.
        state = load_report_state()
        now = datetime.now(timezone.utc)
        bucket, due = report_due(state, now)

        if due:
            report = build_report(bot, market_results)
            if bot.telegram.send_status(report):
                state["last_report_bucket"] = bucket
                save_report_state(state)
                logger.info("30-minute report sent.")
            else:
                logger.warning(
                    "30-minute report delivery failed; it will be retried."
                )

    finally:
        try:
            bot.performance.save()
        except Exception:
            logger.exception("Performance save failed")

        try:
            bot.telegram.close()
        except Exception:
            logger.exception("Telegram close failed")


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    run_cycle()
