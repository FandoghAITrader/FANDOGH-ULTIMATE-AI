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


def timestamp_text(value):
    """Format epoch seconds/milliseconds or ISO timestamp as UTC."""
    if value is None:
        return "ثبت نشده"

    try:
        timestamp = float(value)
        if abs(timestamp) >= 100_000_000_000:
            timestamp /= 1000
        return datetime.fromtimestamp(
            timestamp, tz=timezone.utc
        ).strftime("%Y-%m-%d %H:%M:%S UTC")
    except (TypeError, ValueError, OverflowError, OSError):
        pass

    try:
        parsed = datetime.fromisoformat(
            str(value).replace("Z", "+00:00")
        )
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed.astimezone(timezone.utc).strftime(
            "%Y-%m-%d %H:%M:%S UTC"
        )
    except (TypeError, ValueError, OverflowError):
        return "نامشخص"


def latest_market_price(item, bot):
    if not isinstance(item, dict) or item.get("status") != "OK":
        return None, None

    try:
        candles = bot.normalize_candles(item.get("candles"))
        if candles.empty:
            return None, None

        price = float(candles["close"].iloc[-1])
        candle_time = candles["time"].iloc[-1]
        return price, candle_time
    except Exception:
        return None, None


def distance_percent(current, level):
    try:
        current = float(current)
        level = float(level)
        if current <= 0:
            return None
        return abs(level - current) / current * 100
    except (TypeError, ValueError, OverflowError):
        return None


def market_summary(market, item, bot):
    if not isinstance(item, dict) or item.get("status") != "OK":
        error = item.get("error", "داده معتبر دریافت نشد") if isinstance(item, dict) else "داده معتبر دریافت نشد"
        return f"📊 {market}\nوضعیت: {error}"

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
        candle_time = candles["time"].iloc[-1] if "time" in candles.columns else None
        source = item.get("data_source", "نامشخص")
        symbol = item.get("source_symbol", "نامشخص")

        source_note = ""
        if market == "XAU/USD" and source == "TOOBIT_PERPETUAL":
            source_note = "\n⚠️ منبع: قرارداد دائمی XAU در Toobit؛ نه قیمت نقدی مستقل طلا."

        return (
            f"📊 {market}\n"
            f"💰 قیمت آخرین کندل بسته‌شده: {number(price, 4)}\n"
            f"📈 وضعیت EMA20/EMA50: {trend}\n"
            f"📉 RSI: {number(rsi)}\n"
            f"💪 قدرت روند ADX: {number(adx)}\n"
            f"🕯 زمان آخرین کندل ۱۵ دقیقه: {timestamp_text(candle_time)}\n"
            f"🕒 تازگی داده: {number(age)} دقیقه\n"
            f"🔌 منبع داده: {source} ({symbol})"
            f"{source_note}"
        )
    except Exception as error:
        logger.exception("%s summary failed", market)
        return (
            f"📊 {market}\n"
            f"وضعیت: خطا در تهیه خلاصه تحلیلی ({type(error).__name__})"
        )


def monitoring_report(bot, market_results):
    """Build a transparent status panel for all unresolved paper signals."""
    records = getattr(bot.performance, "records", [])
    unresolved = [
        record for record in records
        if isinstance(record, dict)
        and record.get("status") in ("OPEN", "REVIEW_REQUIRED")
    ]

    if not unresolved:
        return (
            "🧭 پایش معاملات آزمایشی\n"
            "در حال حاضر هیچ معامله باز یا نیازمند بررسی وجود ندارد."
        )

    sections = ["🧭 پایش هوشمند معاملات آزمایشی", "━━━━━━━━━━━━━━━━━━"]

    for record in unresolved:
        signal_id = record.get("id", "نامشخص")
        market = record.get("market", "نامشخص")
        direction = record.get("direction", "نامشخص")
        status = record.get("status")
        entry = record.get("entry")
        stop = record.get("stop_loss")
        targets = record.get("take_profits", [])
        highest = int(record.get("highest_target_hit", 0) or 0)

        item = market_results.get(market, {})
        current, current_candle = latest_market_price(item, bot)

        if status == "REVIEW_REQUIRED":
            sections.append(
                f"\n⚠️ سیگنال شماره #{signal_id} — نیازمند بررسی\n"
                f"📊 بازار: {market} | جهت: {direction}\n"
                f"🕯 کندل مبهم: {timestamp_text(record.get('ambiguous_candle_time'))}\n"
                "علت: حد سود و حد ضرر در یک کندل لمس شده‌اند؛ ترتیب برخورد از داده OHLC قابل تشخیص نیست.\n"
                f"آخرین کندل ارزیابی‌شده: {timestamp_text(record.get('last_evaluated_candle_time'))}"
            )
            continue

        next_target_index = min(max(highest, 0), 2)
        next_target = targets[next_target_index] if isinstance(targets, list) and len(targets) > next_target_index else None
        next_target_name = f"TP{next_target_index + 1}"

        if current is None:
            current_text = "قیمت تازه در دسترس نیست"
            target_distance_text = "نامشخص"
            stop_distance_text = "نامشخص"
            current_candle_text = "نامشخص"
        else:
            current_text = number(current, 4)
            target_distance = distance_percent(current, next_target)
            stop_distance = distance_percent(current, stop)
            target_distance_text = (
                f"{number(target_distance)}٪ تا {next_target_name}"
                if target_distance is not None else "نامشخص"
            )
            stop_distance_text = (
                f"{number(stop_distance)}٪ تا حد ضرر"
                if stop_distance is not None else "نامشخص"
            )
            current_candle_text = timestamp_text(current_candle)

        if highest > 0:
            progress_text = f"آخرین هدف لمس‌شده: TP{highest}"
        else:
            progress_text = "هنوز هدفی ثبت نشده"

        evaluation_status = record.get("evaluation_status", "PENDING")
        reason_map = {
            "PENDING": "هنوز کندل جدیدی برای ارزیابی پس از ثبت سیگنال نرسیده است.",
            "TP1_TOUCHED": "هدف اول لمس شده و معامله همچنان باز است.",
            "TP2_TOUCHED": "هدف دوم لمس شده و معامله همچنان باز است.",
            "TP3_TOUCHED": "هدف سوم لمس شده است؛ وضعیت بسته‌شدن باید در سابقه ثبت شود.",
        }
        reason = reason_map.get(
            evaluation_status,
            f"وضعیت ارزیابی: {evaluation_status}"
        )

        sections.append(
            f"\n🟡 سیگنال شماره #{signal_id} — باز\n"
            f"📊 بازار: {market} | جهت: {direction}\n"
            f"🎯 ورود: {number(entry, 4)}\n"
            f"💰 آخرین قیمت کندل بسته‌شده: {current_text}\n"
            f"🛑 حد ضرر: {number(stop, 4)} | {stop_distance_text}\n"
            f"🎯 هدف بعدی: {next_target_name} = {number(next_target, 4)} | {target_distance_text}\n"
            f"📌 پیشرفت: {progress_text}\n"
            f"🕯 آخرین کندل بازار: {current_candle_text}\n"
            f"🧮 آخرین کندل ارزیابی‌شده: {timestamp_text(record.get('last_evaluated_candle_time'))}\n"
            f"📝 وضعیت: {reason}"
        )

    sections.append(
        "\n━━━━━━━━━━━━━━━━━━\n"
        "فاصله‌ها درصدی و بر اساس آخرین کندل بسته‌شده هستند؛ قیمت لحظه‌ای نیستند."
    )
    return "\n".join(sections)


def build_report(bot, market_results):
    sections = [
        market_summary(market, market_results.get(market), bot)
        for market in bot.MARKETS
    ]

    stats = bot.performance.statistics()
    report = (
        "📋 گزارش دوره‌ای فندق آلتیمیت AI\n"
        f"🕒 زمان تولید: {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M:%S UTC')}\n"
        "━━━━━━━━━━━━━━━━━━\n\n"
        + "\n\n".join(sections)
        + "\n\n━━━━━━━━━━━━━━━━━━\n"
        "📚 خلاصه عملکرد معاملات آزمایشی\n"
        f"🟡 معاملات باز: {stats.get('open_signals', 0)}\n"
        f"📦 معاملات بسته‌شده: {stats.get('closed_signals', 0)}\n"
        f"🏆 نتایج مثبت ثبت‌شده: {stats.get('wins', 0)}\n"
        f"🔻 نتایج منفی ثبت‌شده: {stats.get('losses', 0)}\n"
        f"⚠️ موارد نیازمند بررسی: {stats.get('review_required', 0)}\n\n"
        + monitoring_report(bot, market_results)
        + "\n\n━━━━━━━━━━━━━━━━━━\n"
        "امتیازهای تحلیلی و داده‌های گذشته تضمین‌کننده نتیجه آینده نیستند.\n"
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
        except Exception as error:
            logger.exception("Market data collection failed")
            market_results = {
                market: {
                    "status": "ERROR",
                    "error": f"خطا در دریافت داده ({type(error).__name__})",
                }
                for market in bot.MARKETS
            }

        if not isinstance(market_results, dict):
            market_results = {
                market: {
                    "status": "ERROR",
                    "error": "پاسخ دریافت داده بازار معتبر نیست",
                }
                for market in bot.MARKETS
            }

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

        # Only the highest-scoring approved candidate is sent per cycle.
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
                "فیلترهای کنترل کیفیت برای جلوگیری از سیگنال ضعیف حفظ شدند.\n\n"
                + "\n".join(market_status)
                + "\n\nوضعیت: فقط تحلیل آزمایشی؛ بدون سفارش واقعی."
            )

        # The scheduled 30-minute report is still attempted even after data errors.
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
