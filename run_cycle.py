import json
import logging
import os
import tempfile
from datetime import datetime, timezone

from ultimate_ai import UltimateAI, fetch_market_data
from market_data import INTERVALS, TIMEFRAME_MAX_AGE_MINUTES
from indicators import TechnicalIndicators
from opportunity_engine import OpportunityEngine
from paper_report import PaperPerformanceReporter


logger = logging.getLogger("FANDOGH_CYCLE")

STATE_FILE = "report_state.json"


def load_report_state():
    if not os.path.exists(STATE_FILE):
        return {}

    try:
        with open(STATE_FILE, "r", encoding="utf-8") as file:
            data = json.load(file)
    except (OSError, ValueError) as error:
        raise RuntimeError(
            "Report state is unreadable; refusing to reset it."
        ) from error

    if not isinstance(data, dict):
        raise RuntimeError(
            "Report state has an invalid structure; refusing to reset it."
        )

    return data


def save_report_state(state):
    if not isinstance(state, dict):
        raise ValueError("Report state must be a dictionary")

    state_path = os.path.abspath(STATE_FILE)
    state_directory = os.path.dirname(state_path)
    os.makedirs(state_directory, exist_ok=True)
    temporary_path = None

    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=state_directory,
            prefix=os.path.basename(state_path) + ".",
            suffix=".tmp",
            delete=False,
        ) as file:
            temporary_path = file.name
            json.dump(state, file, ensure_ascii=False, indent=2)
            file.flush()
            os.fsync(file.fileno())

        os.replace(temporary_path, state_path)

    finally:
        if temporary_path and os.path.exists(temporary_path):
            os.unlink(temporary_path)


def number(value, digits=2):
    try:
        return f"{float(value):,.{digits}f}"
    except (TypeError, ValueError, OverflowError):
        return "نامشخص"


def timestamp_text(value):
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


def timestamp_sort_key(value):
    """
    Convert supported timestamp formats to Unix seconds.
    Invalid timestamps are sorted last.
    """
    if value is None:
        return float("-inf")

    if isinstance(value, datetime):
        parsed = value
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)

        try:
            return parsed.timestamp()
        except (ValueError, OverflowError, OSError):
            return float("-inf")

    try:
        numeric = float(value)

        if abs(numeric) >= 100_000_000_000:
            numeric /= 1000

        return numeric

    except (TypeError, ValueError, OverflowError):
        pass

    try:
        parsed = datetime.fromisoformat(
            str(value).replace("Z", "+00:00")
        )

        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)

        return parsed.timestamp()

    except (TypeError, ValueError, OverflowError, OSError):
        return float("-inf")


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


def opportunity_summary(market, candles):
    """Analyze market direction without creating a trading signal."""
    try:
        engine = OpportunityEngine()
        result = engine.evaluate(market, candles)

        bias_labels = {
            "BULLISH": "📈 تمایل صعودی",
            "BEARISH": "📉 تمایل نزولی",
            "NEUTRAL": "⚖️ خنثی / بدون جهت مشخص",
        }

        bias = bias_labels.get(
            result.get("bias"), "نامشخص"
        )

        reasons = result.get("reasons", [])

        if reasons:
            reason_text = "\n".join(
                f"• {reason}" for reason in reasons[:5]
            )
        else:
            reason_text = "دلیل کافی برای تعیین جهت وجود ندارد."

        return (
            f"\n\n🧠 ارزیابی فرصت بازار\n"
            f"جهت غالب: {bias}\n"
            f"امتیاز صعودی: {number(result.get('long_score'))}/100\n"
            f"امتیاز نزولی: {number(result.get('short_score'))}/100\n"
            f"قدرت روند: {result.get('trend_strength', 'نامشخص')}\n"
            f"وضعیت: {result.get('status', 'نامشخص')}\n"
            f"دلایل:\n{reason_text}"
        )

    except Exception as error:
        logger.exception(
            "%s opportunity evaluation failed", market
        )

        return (
            "\n\n🧠 ارزیابی فرصت بازار\n"
            f"وضعیت: تحلیل فرصت انجام نشد "
            f"({type(error).__name__})"
        )


def signal_timeframe_summary(market, item, bot):
    """Report 4h/1h context without creating or implying a trading signal."""
    timeframe_data = item.get("timeframes") if isinstance(item, dict) else None
    now_ms = int(datetime.now(timezone.utc).timestamp() * 1000)
    labels = {"4h": "۴ ساعته", "1h": "۱ ساعته"}
    lines = [
        "\\n🕯 پایش تایم‌فریم‌های اصلی سیگنال",
        "این بخش فقط وضعیت داده و شاخص‌ها را نشان می‌دهد؛ سیگنال معاملاتی نیست.",
    ]

    for timeframe in ("4h", "1h"):
        label = labels[timeframe]
        raw = timeframe_data.get(timeframe) if isinstance(timeframe_data, dict) else None
        if not isinstance(raw, (list, tuple)) or not raw:
            lines.append(f"• {label}: داده در دسترس نیست.")
            continue

        try:
            candles = bot.normalize_candles(raw)
            if candles is None or candles.empty or "time" not in candles.columns:
                raise ValueError("Invalid candle data")

            last_open = float(candles["time"].iloc[-1])
            if abs(last_open) < 100_000_000_000:
                last_open *= 1000
            close_time = last_open + INTERVALS[timeframe]
            age_minutes = max(0.0, (now_ms - close_time) / 60000.0)
            if age_minutes > TIMEFRAME_MAX_AGE_MINUTES[timeframe]:
                lines.append(
                    f"• {label}: داده قدیمی است "
                    f"(سن کندل بسته‌شده {number(age_minutes, 1)} دقیقه)."
                )
                continue

            indicators = TechnicalIndicators.calculate(candles)
            price = float(indicators["price"])
            ema20 = float(indicators["ema20"])
            ema50 = float(indicators["ema50"])
            rsi = float(indicators["rsi"])
            adx = float(indicators["adx"])
            if not all(math.isfinite(value) for value in (price, ema20, ema50, rsi, adx)):
                raise ValueError("Non-finite timeframe indicators")

            trend = "صعودی" if ema20 > ema50 else "نزولی" if ema20 < ema50 else "خنثی"
            position = "بالای EMA20" if price > ema20 else "پایین EMA20" if price < ema20 else "روی EMA20"
            lines.append(
                f"• {label}: روند {trend} | قیمت {position} | "
                f"RSI {number(rsi)} | ADX {number(adx)} | "
                f"سن داده {number(age_minutes, 1)} دقیقه"
            )
            lines.append(
                f"  آخرین کندل بسته‌شده: {timestamp_text(close_time / 1000.0)}"
            )

        except Exception as error:
            logger.warning(
                "%s %s timeframe report failed (%s)",
                market, timeframe, type(error).__name__,
            )
            lines.append(
                f"• {label}: محاسبه وضعیت ممکن نشد ({type(error).__name__})."
            )

    return "\\n".join(lines)


def market_instrument_label(market, source, symbol):
    """Describe the exact provider instrument instead of implying a different market."""
    source = str(source or "").upper()
    symbol = str(symbol or "").upper()
    if market == "BTC/USD" and source == "TOOBIT_SPOT" and symbol == "BTCUSDT":
        return "بازار نقدی بیت‌کوین (BTC/USDT)"
    if market == "BTC/USD" and source == "TOOBIT_PERPETUAL" and symbol == "BTC-SWAP-USDT":
        return "قرارداد دائمی بیت‌کوین (BTC-SWAP-USDT؛ تسویه با USDT)"
    if market == "XAU/USD" and source == "TOOBIT_PERPETUAL" and symbol == "XAU-SWAP-USDT":
        return "قرارداد دائمی طلا (XAU-SWAP-USDT؛ تسویه با USDT)"
    return str(market)


def market_summary(market, item, bot):
    if not isinstance(item, dict) or item.get("status") != "OK":
        error = (
            item.get("error", "داده معتبر دریافت نشد")
            if isinstance(item, dict)
            else "داده معتبر دریافت نشد"
        )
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
        candle_time = (
            candles["time"].iloc[-1]
            if "time" in candles.columns else None
        )

        source = item.get("data_source", "نامشخص")
        symbol = item.get("source_symbol", "نامشخص")
        display_label = market_instrument_label(market, source, symbol)

        live_text = ""

        if market == "XAU/USD":
            live_price = item.get("live_price")
            live_age = item.get("live_price_age_seconds")
            live_time = item.get("live_price_time")

            try:
                live_price = float(live_price)
                live_age = float(live_age)

                if live_price > 0 and 0 <= live_age <= 120:
                    live_text = (
                        f"\n⚡ قیمت زنده قرارداد طلا: "
                        f"{number(live_price, 4)}"
                        f"\n🕒 تازگی قیمت زنده: "
                        f"{number(live_age, 1)} ثانیه"
                        f"\n⏱ زمان تیکر: "
                        f"{timestamp_text(live_time)}"
                        f"\n🔌 منبع قیمت زنده: "
                        f"{item.get('live_price_source', 'نامشخص')}"
                    )
                else:
                    live_text = (
                        "\n⚠️ قیمت زنده طلا در دسترس نیست "
                        "یا اعتبار زمانی آن تأیید نشد."
                    )

            except (TypeError, ValueError, OverflowError):
                live_text = (
                    "\n⚠️ قیمت زنده طلا دریافت نشد؛ "
                    "از قیمت کندل به‌عنوان قیمت زنده استفاده نمی‌شود."
                )

        source_note = ""

        if market == "BTC/USD" and source == "TOOBIT_SPOT" and symbol == "BTCUSDT":
            source_note = (
                "\nℹ️ نماد واقعی منبع BTCUSDT است؛ "
                "قیمت بر حسب USDT گزارش می‌شود، نه USD."
            )
        elif market == "XAU/USD" and source == "TOOBIT_PERPETUAL":
            source_note = (
                "\n⚠️ منبع: قرارداد دائمی XAU در Toobit با تسویه USDT؛ "
                "این داده قیمت نقدی مستقل XAU/USD نیست."
            )

        technical_text = (
            f"📊 {display_label}\n"
            f"💰 قیمت آخرین کندل بسته‌شده: {number(price, 4)}\n"
            f"📈 وضعیت EMA20/EMA50: {trend}\n"
            f"📉 RSI: {number(rsi)}\n"
            f"💪 قدرت روند ADX: {number(adx)}\n"
            f"🕯 زمان آخرین کندل بسته‌شده ۱۵ دقیقه‌ای: "
            f"{timestamp_text(candle_time)}\n"
            f"🕒 تازگی داده کندل: {number(age)} دقیقه\n"
            f"🔌 منبع داده تحلیل: {source} ({symbol})"
            f"{live_text}"
            f"{source_note}"
        )

        opportunity_text = opportunity_summary(market, candles)

        signal_timeframes_text = signal_timeframe_summary(market, item, bot)
        return technical_text + opportunity_text + signal_timeframes_text

    except Exception as error:
        logger.exception("%s summary failed", market)
        return (
            f"📊 {market}\n"
            f"وضعیت: خطا در تهیه خلاصه تحلیلی "
            f"({type(error).__name__})"
        )


def monitoring_report(bot, market_results):
    """Build a transparent status panel for unresolved paper signals."""
    records = getattr(bot.performance, "records", [])

    if not isinstance(records, (list, tuple)):
        records = []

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

    sections = [
        "🧭 پایش هوشمند معاملات آزمایشی",
        "━━━━━━━━━━━━━━━━━━"
    ]

    for record in unresolved:
        signal_id = record.get("id", "نامشخص")
        market = record.get("market", "نامشخص")
        direction = record.get("direction", "نامشخص")
        status = record.get("status")
        entry = record.get("entry")
        stop = record.get("stop_loss")
        targets = record.get("take_profits", [])

        highest = int(
            record.get("highest_target_hit", 0) or 0
        )

        item = market_results.get(market, {})
        current, current_candle = latest_market_price(item, bot)

        if status == "REVIEW_REQUIRED":
            sections.append(
                f"\n⚠️ سیگنال شماره #{signal_id} — نیازمند بررسی\n"
                f"📊 بازار: {market} | جهت: {direction}\n"
                f"🕯 کندل مبهم: "
                f"{timestamp_text(record.get('ambiguous_candle_time'))}\n"
                "علت: حد سود و حد ضرر در یک کندل لمس شده‌اند؛ "
                "ترتیب برخورد از داده OHLC قابل تشخیص نیست.\n"
                f"آخرین کندل ارزیابی‌شده: "
                f"{timestamp_text(record.get('last_evaluated_candle_time'))}"
            )
            continue

        next_target_index = min(max(highest, 0), 2)

        next_target = (
            targets[next_target_index]
            if isinstance(targets, (list, tuple))
            and len(targets) > next_target_index
            else None
        )

        next_target_name = f"TP{next_target_index + 1}"

        if current is None:
            current_text = "قیمت تازه در دسترس نیست"
            target_distance_text = "نامشخص"
            stop_distance_text = "نامشخص"
            current_candle_text = "نامشخص"

        else:
            current_text = number(current, 4)

            target_distance = distance_percent(
                current, next_target
            )

            stop_distance = distance_percent(
                current, stop
            )

            target_distance_text = (
                f"{number(target_distance)}٪ تا {next_target_name}"
                if target_distance is not None
                else "نامشخص"
            )

            stop_distance_text = (
                f"{number(stop_distance)}٪ تا حد ضرر"
                if stop_distance is not None
                else "نامشخص"
            )

            current_candle_text = timestamp_text(current_candle)

        if highest > 0:
            progress_text = f"آخرین هدف لمس‌شده: TP{highest}"
        else:
            progress_text = "هنوز هدفی ثبت نشده"

        evaluation_status = record.get(
            "evaluation_status", "PENDING"
        )

        reason_map = {
            "PENDING": (
                "هنوز کندل جدیدی برای ارزیابی پس از ثبت سیگنال نرسیده است."
            ),
            "TP1_TOUCHED": (
                "هدف اول لمس شده و معامله همچنان باز است."
            ),
            "TP2_TOUCHED": (
                "هدف دوم لمس شده و معامله همچنان باز است."
            ),
            "TP3_TOUCHED": (
                "هدف سوم لمس شده است؛ وضعیت بسته‌شدن باید در سابقه ثبت شود."
            ),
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
            f"🎯 هدف بعدی: {next_target_name} = "
            f"{number(next_target, 4)} | {target_distance_text}\n"
            f"📌 پیشرفت: {progress_text}\n"
            f"🕯 آخرین کندل بازار: {current_candle_text}\n"
            f"🧮 آخرین کندل ارزیابی‌شده: "
            f"{timestamp_text(record.get('last_evaluated_candle_time'))}\n"
            f"📝 وضعیت: {reason}"
        )

    sections.append(
        "\n━━━━━━━━━━━━━━━━━━\n"
        "فاصله‌ها درصدی و بر اساس آخرین کندل بسته‌شده هستند؛ "
        "قیمت لحظه‌ای نیستند."
    )

    return "\n".join(sections)


def closed_history_report(bot, limit=5):
    """Show the latest closed paper trades with their recorded facts."""
    records = getattr(bot.performance, "records", [])

    if not isinstance(records, (list, tuple)):
        records = []

    closed = [
        record for record in records
        if isinstance(record, dict)
        and record.get("status") == "CLOSED"
    ]

    closed.sort(
        key=lambda record: timestamp_sort_key(
            record.get("closed_at")
        ),
        reverse=True,
    )

    try:
        limit = max(0, int(limit))
    except (TypeError, ValueError, OverflowError):
        limit = 5

    closed = closed[:limit]

    if not closed:
        return (
            "🧾 جزئیات آخرین معاملات بسته‌شده\n"
            "هنوز سابقه معامله بسته‌شده‌ای برای نمایش وجود ندارد."
        )

    result_labels = {
        "WIN": "مثبت (TP3)",
        "LOSS": "منفی (حد ضرر پیش از ثبت هدف)",
        "MIXED": "مختلط (پس از لمس هدف، حد ضرر)",
        "BREAKEVEN": "سربه‌سر",
    }

    sections = [
        "🧾 جزئیات آخرین معاملات بسته‌شده",
        "━━━━━━━━━━━━━━━━━━",
    ]

    for record in closed:
        targets = record.get("take_profits", [])

        if not isinstance(targets, (list, tuple)):
            targets = []

        target_values = [
            number(targets[index], 4)
            if len(targets) > index
            else "نامشخص"
            for index in range(3)
        ]

        result = str(
            record.get("result") or "نامشخص"
        ).upper()

        reason = record.get(
            "evaluation_status", "نامشخص"
        )

        sections.append(
            f"\n🔢 معامله #{record.get('id', 'نامشخص')} | "
            f"{record.get('market', 'نامشخص')} | "
            f"{record.get('direction', 'نامشخص')}\n"
            f"📥 ورود: {number(record.get('entry'), 4)}\n"
            f"🛑 حد ضرر: {number(record.get('stop_loss'), 4)}\n"
            f"🎯 TP1: {target_values[0]} | "
            f"TP2: {target_values[1]} | "
            f"TP3: {target_values[2]}\n"
            f"📤 قیمت خروج ثبت‌شده: "
            f"{number(record.get('exit_price'), 4)}\n"
            f"📌 نتیجه: {result_labels.get(result, result)}\n"
            f"🧩 علت/وضعیت ثبت‌شده: {reason}\n"
            f"🕒 زمان ایجاد: "
            f"{timestamp_text(record.get('created_at'))}\n"
            f"🏁 زمان بسته‌شدن: "
            f"{timestamp_text(record.get('closed_at'))}"
        )

    sections.append(
        "\nتوجه: این اطلاعات از سوابق ذخیره‌شده PAPER خوانده شده‌اند؛ "
        "قیمت خروج و نتیجه، مقادیر ثبت‌شده سامانه هستند."
    )

    return "\n".join(sections)


def build_report(bot, market_results):
    sections = [
        market_summary(
            market,
            market_results.get(market),
            bot
        )
        for market in bot.MARKETS
    ]

    stats = bot.performance.statistics()

    report = (
        "📋 گزارش جامع دوره‌ای دو ساعته فندق آلتیمیت AI\n"
        "🕯 سیگنال‌دهی مستقل: ۴ ساعته و ۱ ساعته | تأیید ورود: ۱ ساعته برای سیگنال ۴ساعته و ۱۵دقیقه‌ای برای سیگنال ۱ساعته\n"
        f"🕒 زمان تولید: "
        f"{datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M:%S UTC')}\n"
        "━━━━━━━━━━━━━━━━━━\n\n"
        + "\n\n".join(sections)
        + "\n\n━━━━━━━━━━━━━━━━━━\n"
        "📚 خلاصه عملکرد معاملات آزمایشی\n"
        f"🟡 معاملات باز: {stats.get('open_signals', 0)}\n"
        f"📦 معاملات بسته‌شده: {stats.get('closed_signals', 0)}\n"
        f"🏆 نتایج مثبت ثبت‌شده: {stats.get('wins', 0)}\n"
        f"🔻 نتایج منفی ثبت‌شده: {stats.get('losses', 0)}\n"
        f"⚠️ موارد نیازمند بررسی: {stats.get('review_required', 0)}\n\n"
        + "\n\n━━━━━━━━━━━━━━━━━━\n"
        + PaperPerformanceReporter.build_report(
            getattr(bot.performance, "records", [])
        )
        + "\n\n━━━━━━━━━━━━━━━━━━\n"
        + monitoring_report(bot, market_results)
        + "\n\n━━━━━━━━━━━━━━━━━━\n"
        "امتیازهای تحلیلی احتمال موفقیت نیستند و "
        "نتایج گذشته تضمین‌کننده آینده نیستند.\n"
        "حالت سیستم: PAPER ONLY"
    )

    return report


def report_due(state, now):
    if not isinstance(state, dict):
        raise ValueError("Report state must be a dictionary")
    if not isinstance(now, datetime):
        raise TypeError("Report time must be a datetime")

    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    else:
        now = now.astimezone(timezone.utc)

    bucket_hour = now.hour - (now.hour % 2)
    bucket = now.replace(
        hour=bucket_hour,
        minute=0,
        second=0,
        microsecond=0,
    ).isoformat()

    return bucket, state.get("last_report_bucket") != bucket


def send_periodic_report(bot, market_results, now=None, state=None):
    """Send at most one acknowledged two-hour report per UTC bucket."""
    if state is None:
        state = load_report_state()
    current_time = now or datetime.now(timezone.utc)
    bucket, due = report_due(state, current_time)

    if not due:
        return False

    message = build_report(bot, market_results)
    delivered = bot.telegram.send_status(message)

    if not delivered:
        logger.warning(
            "Two-hour Telegram report delivery failed; it will be retried."
        )
        return False

    if current_time.tzinfo is None:
        current_time = current_time.replace(tzinfo=timezone.utc)
    else:
        current_time = current_time.astimezone(timezone.utc)

    state["last_report_bucket"] = bucket
    state["last_report_sent_at"] = current_time.isoformat()
    save_report_state(state)

    logger.info("Two-hour Telegram report delivered for bucket %s", bucket)
    return True


def register_approved_candidates(bot, candidates):
    """
    Register every independently approved market signal.

    A valid BTC signal must not suppress a valid XAU signal (or vice versa).
    Duplicate protection remains inside UltimateAI.register_and_send and
    PerformanceEngine, where it is scoped to the individual market.
    """
    registered = []

    for candidate in candidates:
        if not isinstance(candidate, dict):
            logger.warning("Skipping malformed paper signal candidate")
            continue

        market = candidate.get("market")
        direction = candidate.get("signal")
        score = candidate.get("quality_score")

        if market not in bot.MARKETS or direction not in ("LONG", "SHORT"):
            logger.warning(
                "Skipping invalid candidate: market=%s direction=%s",
                market,
                direction,
            )
            continue

        signal_id = bot.register_and_send(candidate)

        if signal_id is not None:
            registered.append(signal_id)
            logger.info(
                "Approved paper candidate registered: %s %s score=%s id=%s",
                market,
                direction,
                score,
                signal_id,
            )

    return registered


def run_cycle():
    bot = UltimateAI()
    performance_saved_before_report = False

    try:
        bot.deliver_pending_notifications()

        try:
            market_results = fetch_market_data()

        except Exception as error:
            logger.exception("Market data collection failed")

            market_results = {
                market: {
                    "status": "ERROR",
                    "error": (
                        f"خطا در دریافت داده "
                        f"({type(error).__name__})"
                    ),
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

        now_ms = int(datetime.now(timezone.utc).timestamp() * 1000)

        for market in bot.MARKETS:
            item = market_results.get(market)

            if not isinstance(item, dict) or item.get("status") != "OK":
                market_status.append(
                    f"❌ {market}: داده معتبر در دسترس نیست."
                )
                continue

            try:
                # Continue evaluating legacy 15m PAPER positions separately.
                main_candles = bot.normalize_candles(item.get("candles"))
                bot.evaluate_market_performance(
                    market, main_candles, timeframe="15m"
                )

                timeframe_data = item.get("timeframes")
                if not isinstance(timeframe_data, dict):
                    market_status.append(
                        f"⚠️ {market}: داده تایم‌فریم‌های سیگنال موجود نیست."
                    )
                    continue

                for signal_timeframe in ("4h", "1h"):
                    raw_candles = timeframe_data.get(signal_timeframe)
                    if not isinstance(raw_candles, (list, tuple)) or not raw_candles:
                        market_status.append(
                            f"⏳ {market} {signal_timeframe}: کندل کافی دریافت نشد."
                        )
                        continue

                    try:
                        candles = bot.normalize_candles(raw_candles)
                        if hasattr(candles, "columns") and "time" in candles.columns:
                            last_open = candles["time"].iloc[-1]
                        elif isinstance(candles, (list, tuple)) and candles:
                            last_open = candles[-1].get("time")
                        else:
                            raise ValueError("Signal timeframe candles have no timestamps")

                        last_open = float(last_open)
                        if last_open < 100_000_000_000:
                            last_open *= 1000
                        last_close_time = int(last_open) + INTERVALS[signal_timeframe]
                        age_minutes = max(
                            0.0, (now_ms - last_close_time) / 60000.0
                        )
                        max_age = TIMEFRAME_MAX_AGE_MINUTES[signal_timeframe]
                        if age_minutes > max_age:
                            market_status.append(
                                f"⏳ {market} {signal_timeframe}: داده بسته‌شده قدیمی است."
                            )
                            continue

                        bot.evaluate_market_performance(
                            market, candles, timeframe=signal_timeframe
                        )

                        signal_item = {
                            **item,
                            "candles": candles,
                            "age_minutes": age_minutes,
                            "signal_timeframe": signal_timeframe,
                        }
                        payload = bot.analyze_market(
                            market,
                            signal_item,
                            timeframe=signal_timeframe,
                        )

                        if payload is not None:
                            candidates.append(payload)
                            market_status.append(
                                f"✅ {market} {signal_timeframe}: نامزد سیگنال تأییدشده."
                            )
                        else:
                            market_status.append(
                                f"⏳ {market} {signal_timeframe}: شرایط صدور سیگنال کامل نبود."
                            )

                    except Exception as error:
                        logger.exception(
                            "%s %s analysis cycle failed",
                            market, signal_timeframe,
                        )
                        market_status.append(
                            f"⚠️ {market} {signal_timeframe}: خطا در تحلیل "
                            f"({type(error).__name__})."
                        )

            except Exception as error:
                logger.exception("%s market cycle failed", market)
                market_status.append(
                    f"⚠️ {market}: خطا در آماده‌سازی داده "
                    f"({type(error).__name__})."
                )

        # Each market is independent: deliver every approved candidate.
        if candidates:
            registered_ids = register_approved_candidates(
                bot,
                candidates,
            )

            if not registered_ids:
                logger.info(
                    "No new paper signals registered; all candidates "
                    "were rejected as duplicates or invalid."
                )

        else:
            # Do not send a low-value "no signal" Telegram message every
            # five-minute cycle. Detailed market status is included in the
            # scheduled two-hour report.
            logger.info(
                "No approved paper signal this cycle: %s",
                " | ".join(market_status),
            )

        # A two-hour status report is sent independently of signal
        # availability. Failed delivery does not advance the persisted bucket,
        # so the next five-minute cycle can retry it.
        try:
            report_state = load_report_state()
            report_time = datetime.now(timezone.utc)
            _, report_is_due = report_due(report_state, report_time)

            if report_is_due:
                # Persist the trade snapshot before reporting its statistics.
                # If this fails, skip the report rather than announce unsaved data.
                bot.performance.save()
                performance_saved_before_report = True
                send_periodic_report(
                    bot,
                    market_results,
                    now=report_time,
                    state=report_state,
                )
        except Exception:
            logger.exception("Two-hour Telegram report failed")

    finally:
        if not performance_saved_before_report:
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
