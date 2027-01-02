import json
import logging
import math
import os
import sys
import tempfile
from datetime import datetime, timezone

from ultimate_ai import UltimateAI, fetch_market_data
from market_data import (
    INTERVALS,
    TIMEFRAME_MAX_AGE_MINUTES,
    fetch_historical_toobit,
)
from indicators import TechnicalIndicators
from opportunity_engine import OpportunityEngine
from paper_report import PaperPerformanceReporter
from signal_policy import DAILY_TIMEFRAME_MINIMUM_SCORES
from paper_funding_reconciler import reconcile_closed_futures
from instrument_review_diagnostics import audit_instrument_consistency


logger = logging.getLogger("FANDOGH_CYCLE")

STATE_FILE = "report_state.json"

LIFECYCLE_CANDLE_INTERVAL_MS = INTERVALS["1m"]
MAX_LIFECYCLE_BACKFILL_CANDLES = 10_000


def _lifecycle_timestamp_ms(value):
    """Parse a persisted PAPER lifecycle timestamp without guessing units."""
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        if not math.isfinite(float(value)) or float(value) <= 0:
            return None
        timestamp = int(value)
        return timestamp * 1000 if timestamp < 100_000_000_000 else timestamp
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        numeric = float(value)
    except (TypeError, ValueError, OverflowError):
        numeric = None
    if numeric is not None:
        if not math.isfinite(numeric) or numeric <= 0:
            return None
        timestamp = int(numeric)
        return timestamp * 1000 if timestamp < 100_000_000_000 else timestamp
    try:
        parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return None
    timestamp = int(parsed.timestamp() * 1000)
    return timestamp if timestamp > 0 else None


def recover_lifecycle_candle_history(
    market, candles, performance, fetcher=None
):
    """Return a fully verified 1m Futures history for every active PAPER position.

    If the live window omits any required candle, fetch the complete bounded
    interval from Toobit. A failed or partial backfill is discarded so the
    performance engine can quarantine the original gap without guessing.
    """
    if hasattr(candles, "to_dict"):
        current = candles.to_dict("records")
    elif isinstance(candles, (list, tuple)):
        current = list(candles)
    else:
        return []

    if not current:
        return current

    interval_ms = LIFECYCLE_CANDLE_INTERVAL_MS
    current_times = []
    for candle in current:
        if not isinstance(candle, dict):
            return current
        stamp = _lifecycle_timestamp_ms(
            candle.get("time", candle.get("timestamp"))
        )
        if stamp is None or stamp % interval_ms:
            return current
        current_times.append(stamp)

    current_times = sorted(set(current_times))
    if not current_times:
        return current

    snapshot_method = getattr(performance, "records_snapshot", None)
    try:
        records = (
            snapshot_method()
            if callable(snapshot_method)
            else getattr(performance, "records", [])
        )
    except Exception:
        logger.exception(
            "%s: unable to inspect open PAPER checkpoints; "
            "lifecycle backfill skipped",
            market,
        )
        return current

    if not isinstance(records, (list, tuple)):
        return current

    required_starts = []
    for record in records:
        if (
            not isinstance(record, dict)
            or record.get("market") != market
            or record.get("status") != "OPEN"
        ):
            continue

        checkpoint_ms = _lifecycle_timestamp_ms(
            record.get("last_evaluated_candle_time")
        )
        if checkpoint_ms is not None:
            expected_start = checkpoint_ms + interval_ms
        else:
            entry_ms = _lifecycle_timestamp_ms(record.get("entry_candle_time"))
            created_ms = _lifecycle_timestamp_ms(record.get("created_at"))
            entry_checkpoint_valid = (
                entry_ms is not None
                and entry_ms % interval_ms == 0
                and (
                    created_ms is None
                    or entry_ms <= created_ms < entry_ms + interval_ms
                )
            )
            if entry_checkpoint_valid:
                expected_start = entry_ms
            else:
                if created_ms is None:
                    continue
                # Include the candle containing entry so the engine can apply
                # its explicit entry-candle overlap policy.
                expected_start = (created_ms // interval_ms) * interval_ms

        if expected_start <= current_times[-1]:
            required_starts.append(expected_start)

    if not required_starts:
        return current

    end_time_ms = current_times[-1] + interval_ms
    max_recoverable_start = (
        end_time_ms - MAX_LIFECYCLE_BACKFILL_CANDLES * interval_ms
    )
    recoverable_starts = [
        stamp for stamp in required_starts
        if stamp >= max_recoverable_start
    ]
    if not recoverable_starts:
        logger.warning(
            "%s: every active PAPER checkpoint exceeds the bounded "
            "lifecycle backfill window; positions remain subject to gap review",
            market,
        )
        return current
    start_time_ms = min(recoverable_starts)
    if (
        start_time_ms <= 0
        or end_time_ms <= start_time_ms
        or start_time_ms % interval_ms
        or end_time_ms % interval_ms
    ):
        logger.warning(
            "%s: lifecycle backfill bounds are invalid or off-grid; "
            "leaving conservative gap handling to the performance engine",
            market,
        )
        return current

    expected_count = (end_time_ms - start_time_ms) // interval_ms
    if expected_count <= 0 or expected_count > MAX_LIFECYCLE_BACKFILL_CANDLES:
        logger.warning(
            "%s: lifecycle history requires %s candles, above bounded "
            "recovery limit %s; position remains subject to gap review",
            market, expected_count, MAX_LIFECYCLE_BACKFILL_CANDLES,
        )
        return current

    expected_times = list(range(start_time_ms, end_time_ms, interval_ms))
    current_relevant_times = [
        stamp for stamp in current_times
        if start_time_ms <= stamp < end_time_ms
    ]
    if current_relevant_times == expected_times:
        return current

    historical_fetcher = fetcher or fetch_historical_toobit
    max_pages = max(1, math.ceil(expected_count / 1000))
    try:
        historical = historical_fetcher(
            market,
            "1m",
            start_time_ms,
            end_time_ms,
            limit=1000,
            max_pages=max_pages,
        )
    except Exception:
        logger.exception(
            "%s: Toobit 1m lifecycle backfill failed; "
            "no partial history will be evaluated",
            market,
        )
        return current

    if hasattr(historical, "to_dict"):
        backfill = historical.to_dict("records")
    elif isinstance(historical, (list, tuple)):
        backfill = list(historical)
    else:
        logger.error(
            "%s: Toobit lifecycle backfill returned an invalid collection",
            market,
        )
        return current

    actual_times = []
    for candle in backfill:
        if not isinstance(candle, dict):
            return current
        stamp = _lifecycle_timestamp_ms(
            candle.get("time", candle.get("timestamp"))
        )
        if stamp is None:
            return current
        actual_times.append(stamp)

    if actual_times != expected_times:
        logger.error(
            "%s: Toobit lifecycle backfill is incomplete, duplicated, or "
            "unordered (expected %s candles, received %s); refusing recovery",
            market, len(expected_times), len(actual_times),
        )
        return current

    # Keep the older live-window candles as context. The normalizer and
    # indicator pipeline require at least 250 rows; these rows are strictly
    # before the recovered checkpoint and the lifecycle engine will skip them
    # for active records.
    prefix = []
    for candle in current:
        stamp = _lifecycle_timestamp_ms(
            candle.get("time", candle.get("timestamp"))
        )
        if stamp is not None and stamp < start_time_ms:
            prefix.append(candle)
    combined = prefix + backfill
    combined.sort(
        key=lambda candle: _lifecycle_timestamp_ms(
            candle.get("time", candle.get("timestamp"))
        )
    )
    logger.info(
        "%s: recovered and verified %s contiguous Toobit 1m Futures "
        "lifecycle candles; preserved %s pre-checkpoint context candles",
        market, len(backfill), len(prefix),
    )
    return combined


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

    pending = data.get("pending_telegram_status", [])
    if not isinstance(pending, list):
        raise RuntimeError(
            "Telegram status outbox has an invalid structure; refusing to reset it."
        )
    recovered = False
    for item in pending:
        if not isinstance(item, dict):
            raise RuntimeError("Telegram status outbox contains an invalid item.")
        if item.get("status") == "IN_FLIGHT":
            item["status"] = "DELIVERY_UNKNOWN"
            item["unknown_at"] = datetime.now(timezone.utc).isoformat()
            recovered = True
        elif item.get("status") not in ("PENDING", "DELIVERY_UNKNOWN", "SENT"):
            raise RuntimeError("Telegram status outbox contains an unsupported status.")
    if recovered:
        save_report_state(data)

    return data


def queue_deferred_status_notification(message, notification_id, kind, bucket=None):
    """Persist a non-signal Telegram status message for post-checkpoint delivery."""
    if not isinstance(message, str) or not message.strip():
        raise ValueError("Deferred Telegram message must be non-empty")
    if not isinstance(notification_id, str) or not notification_id.strip():
        raise ValueError("Deferred Telegram notification ID is required")
    if kind not in ("PERIODIC_REPORT", "WATCH_ONLY"):
        raise ValueError("Unsupported deferred Telegram notification kind")

    state = load_report_state()
    pending = state.setdefault("pending_telegram_status", [])
    if not isinstance(pending, list):
        raise RuntimeError("Telegram status outbox has an invalid structure")
    for item in pending:
        if isinstance(item, dict) and item.get("notification_id") == notification_id:
            return False

    pending.append({
        "notification_id": notification_id,
        "kind": kind,
        "bucket": bucket,
        "message": message,
        "status": "PENDING",
        "created_at": datetime.now(timezone.utc).isoformat(),
    })
    # Keep a bounded audit trail without deleting unresolved deliveries.
    if len(pending) > 1000:
        terminal = [
            item for item in pending
            if isinstance(item, dict)
            and item.get("status") in ("SENT", "DELIVERY_UNKNOWN")
        ]
        remove_count = min(len(pending) - 1000, len(terminal))
        remove_ids = {
            item.get("notification_id")
            for item in terminal[:remove_count]
        }
        pending[:] = [
            item for item in pending
            if item.get("notification_id") not in remove_ids
        ]
    save_report_state(state)
    return True


def claim_deferred_status_notifications(state):
    """Persist IN_FLIGHT before the durable state checkpoint and Telegram I/O."""
    if not isinstance(state, dict):
        raise ValueError("Report state must be a dictionary")
    pending = state.setdefault("pending_telegram_status", [])
    if not isinstance(pending, list):
        raise RuntimeError("Telegram status outbox has an invalid structure")
    claimed = 0
    now = datetime.now(timezone.utc).isoformat()
    for item in pending:
        if isinstance(item, dict) and item.get("status") == "PENDING":
            item["status"] = "IN_FLIGHT"
            item["attempted_at"] = now
            claimed += 1
    if claimed:
        save_report_state(state)
    return claimed


def deliver_claimed_status_notifications(telegram, state):
    """Deliver only status messages whose IN_FLIGHT claim was already published."""
    if not isinstance(state, dict):
        raise ValueError("Report state must be a dictionary")
    pending = state.get("pending_telegram_status", [])
    if not isinstance(pending, list):
        raise RuntimeError("Telegram status outbox has an invalid structure")
    result = {"sent": 0, "unknown": 0}
    now = datetime.now(timezone.utc).isoformat()
    for item in pending:
        if not isinstance(item, dict) or item.get("status") != "IN_FLIGHT":
            continue
        notification_id = item.get("notification_id")
        message = item.get("message")
        if not isinstance(notification_id, str) or not notification_id or not isinstance(message, str) or not message:
            item["status"] = "DELIVERY_UNKNOWN"
            item["unknown_at"] = now
            result["unknown"] += 1
            continue
        try:
            sent = bool(telegram.send_status(message))
        except Exception:
            logger.exception("Deferred Telegram status delivery outcome is ambiguous: %s", notification_id)
            sent = False
        if sent:
            item["status"] = "SENT"
            item["sent_at"] = now
            result["sent"] += 1
            if item.get("kind") == "PERIODIC_REPORT" and isinstance(item.get("bucket"), str):
                state["last_report_bucket"] = item["bucket"]
                state["last_report_sent_at"] = now
        else:
            item["status"] = "DELIVERY_UNKNOWN"
            item["unknown_at"] = now
            result["unknown"] += 1
    save_report_state(state)
    return result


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


EXPECTED_CYCLE_PERPETUAL_SYMBOLS = {
    "BTC/USD": "BTC-SWAP-USDT",
    "XAU/USD": "XAU-SWAP-USDT",
}


def perpetual_market_result_error(market, item):
    """Return a fail-closed error unless cycle data proves the exact approved contract."""
    if market is None and isinstance(item, dict):
        rules = item.get("trading_rules")
        market = item.get("market") or (
            rules.get("market") if isinstance(rules, dict) else None
        )
    expected_symbol = EXPECTED_CYCLE_PERPETUAL_SYMBOLS.get(market)
    if expected_symbol is None:
        return f"Unsupported PAPER market: {market}"
    if not isinstance(item, dict) or item.get("status") != "OK":
        return "Market data is not marked OK"

    rules = item.get("trading_rules")
    if not isinstance(rules, dict):
        return "Verified Toobit perpetual trading rules are missing"

    multiplier = rules.get("contract_multiplier")
    try:
        multiplier = float(multiplier)
    except (TypeError, ValueError, OverflowError):
        return "Contract multiplier is missing or invalid"

    if not math.isfinite(multiplier) or multiplier <= 0:
        return "Contract multiplier must be finite and positive"

    expected = {
        "data_source": "TOOBIT_PERPETUAL",
        "source_symbol": expected_symbol,
    }
    for field, value in expected.items():
        if item.get(field) != value:
            return f"Rejected {field}: expected {value}"

    required_rules = {
        "market": market,
        "symbol": expected_symbol,
        "instrument_type": "USDT_PERPETUAL",
        "quantity_unit": "CONTRACTS",
        "lot_size_unit": "BASE_ASSET",
    }
    for field, value in required_rules.items():
        if rules.get(field) != value:
            return f"Rejected trading rule {field}: expected {value}"

    return None


def latest_market_price(item, bot, now_ms=None, market=None):
    """Return a price only when its source candle is demonstrably fresh and closed."""
    if not isinstance(item, dict) or item.get("status") != "OK":
        return None, None
    if perpetual_market_result_error(market, item) is not None:
        return None, None

    try:
        interval = str(item.get("main_interval") or "15m").strip().lower()
        if interval not in INTERVALS or interval not in TIMEFRAME_MAX_AGE_MINUTES:
            return None, None

        candles = bot.normalize_candles(item.get("candles"))
        if candles is None or candles.empty or "time" not in candles.columns:
            return None, None

        price = float(candles["close"].iloc[-1])
        raw_candle_time = float(candles["time"].iloc[-1])
        if not math.isfinite(price) or price <= 0:
            return None, None
        if not math.isfinite(raw_candle_time) or raw_candle_time <= 0:
            return None, None

        candle_open_ms = int(raw_candle_time)
        if candle_open_ms < 100_000_000_000:
            candle_open_ms *= 1000

        current_ms = (
            int(datetime.now(timezone.utc).timestamp() * 1000)
            if now_ms is None else int(now_ms)
        )
        candle_close_ms = candle_open_ms + INTERVALS[interval]
        age_minutes = (current_ms - candle_close_ms) / 60000.0

        if age_minutes < -0.01:
            return None, None
        if age_minutes > TIMEFRAME_MAX_AGE_MINUTES[interval]:
            return None, None

        return price, candle_open_ms

    except (KeyError, TypeError, ValueError, OverflowError, OSError):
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


def market_instrument_label(market, source, symbol):
    """Never label the supported BTC/XAU markets as Spot."""
    source = str(source or "").upper()
    symbol = str(symbol or "").upper()
    if market == "BTC/USD":
        if source == "TOOBIT_PERPETUAL" and symbol == "BTC-SWAP-USDT":
            return "قرارداد دائمی بیت‌کوین (BTC-SWAP-USDT؛ تسویه با USDT)"
        return "ابزار فیوچرز بیت‌کوین نامعتبر یا در دسترس نیست"
    if market == "XAU/USD":
        if source == "TOOBIT_PERPETUAL" and symbol == "XAU-SWAP-USDT":
            return "قرارداد دائمی طلا (XAU-SWAP-USDT؛ تسویه با USDT)"
        return "ابزار فیوچرز طلا نامعتبر یا در دسترس نیست"
    return str(market)


def market_summary(market, item, bot):
    if not isinstance(item, dict) or item.get("status") != "OK":
        error = (
            item.get("error", "داده معتبر دریافت نشد")
            if isinstance(item, dict)
            else "داده معتبر دریافت نشد"
        )
        return f"📊 {market}\nوضعیت: {error}"
    contract_error = perpetual_market_result_error(market, item)
    if contract_error is not None:
        return f"📊 {market}\nوضعیت: داده فیوچرز تأیید نشد ({contract_error})"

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
            f"📊 {market}\n"
            f"🔧 نوع ابزار: {display_label}\n"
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

        return technical_text + opportunity_text

    except Exception as error:
        logger.exception("%s summary failed", market)
        return (
            f"📊 {market}\n"
            f"وضعیت: خطا در تهیه خلاصه تحلیلی "
            f"({type(error).__name__})"
        )


STALE_QUARANTINE_REPORT_AFTER = 24 * 60 * 60


def is_stale_quarantined_record(record, now=None):
    """Hide old quarantined entries from recurring live reports, never delete them."""
    if not isinstance(record, dict) or record.get("status") != "REVIEW_REQUIRED":
        return False
    evaluated_at = timestamp_sort_key(record.get("last_evaluated_candle_time"))
    if not math.isfinite(evaluated_at) or evaluated_at <= 0:
        return False
    current = now or datetime.now(timezone.utc)
    if current.tzinfo is None:
        current = current.replace(tzinfo=timezone.utc)
    age_seconds = current.timestamp() - evaluated_at
    return age_seconds > STALE_QUARANTINE_REPORT_AFTER


def monitoring_report(bot, market_results):
    """Build a transparent status panel for unresolved paper signals."""
    performance = getattr(bot, "performance", None)
    records = getattr(performance, "records", [])

    # Read-only contract audit: explain the exact metadata mismatch in the
    # monitoring report without changing trade status or reserved risk.
    current_instruments = {}
    for audit_market in ("BTC/USD", "XAU/USD"):
        audit_item = market_results.get(audit_market)
        if not isinstance(audit_item, dict) or audit_item.get("status") != "OK":
            current_instruments[audit_market] = None
            continue
        audit_rules = audit_item.get("trading_rules")
        if not isinstance(audit_rules, dict):
            audit_rules = {}
        current_instruments[audit_market] = {
            "data_source": audit_item.get("data_source"),
            "contract_symbol": audit_item.get("source_symbol"),
            "instrument_type": audit_rules.get("instrument_type"),
            "contract_multiplier": audit_rules.get("contract_multiplier"),
        }

    try:
        instrument_audit = audit_instrument_consistency(
            records if isinstance(records, (list, tuple)) else [],
            current_instruments,
        )
        instrument_findings = {
            str(finding.get("signal_id")): finding
            for finding in instrument_audit.get("findings", [])
            if isinstance(finding, dict)
        }
    except Exception:
        logger.exception("Read-only Telegram instrument audit failed")
        instrument_findings = {}

    reason_labels = {
        "CURRENT_CONTEXT_MISSING": "اطلاعات قرارداد فعلی دریافت نشده",
        "CURRENT_SOURCE_MISMATCH": "منبع فعلی داده، Toobit Perpetual نیست",
        "CURRENT_SYMBOL_MISMATCH": "نماد قرارداد فعلی با قرارداد مورد انتظار فرق دارد",
        "CURRENT_INSTRUMENT_TYPE_MISMATCH": "نوع قرارداد فعلی USDT Perpetual نیست",
        "CURRENT_CONTRACT_MULTIPLIER_INVALID": "ضریب قرارداد فعلی نامعتبر است",
        "ENTRY_SOURCE_MISSING": "منبع داده هنگام ثبت معامله ذخیره نشده",
        "ENTRY_SOURCE_MISMATCH": "منبع داده هنگام ورود، Toobit Perpetual نبوده",
        "ENTRY_SYMBOL_MISMATCH": "نماد قرارداد هنگام ورود متفاوت بوده",
        "ENTRY_SYMBOL_UNVERIFIABLE": "نماد قرارداد زمان ورود قابل تأیید نیست",
        "ENTRY_INSTRUMENT_TYPE_MISMATCH": "نوع قرارداد زمان ورود USDT Perpetual نبوده",
        "ENTRY_CONTEXT_INSTRUMENT_TYPE_MISMATCH": "نوع ابزار در زمینه داده زمان ورود USDT Perpetual نبوده",
        "ENTRY_POSITION_SYMBOL_MISMATCH": "نماد ثبت‌شده در اندازه‌گذاری با قرارداد مورد انتظار متفاوت است",
        "ENTRY_QUANTITY_UNIT_MISMATCH": "واحد حجم زمان ورود، قرارداد (CONTRACTS) نبوده",
        "ENTRY_SIZING_MODE_MISMATCH": "روش اندازه‌گذاری زمان ورود، قوانین صرافی نبوده",
        "ENTRY_CONTEXT_CONTRACT_MULTIPLIER_INVALID": "ضریب قرارداد در زمینه داده زمان ورود نامعتبر است",
        "ENTRY_CONTRACT_MULTIPLIER_INVALID": "ضریب قرارداد زمان ورود ثبت نشده یا نامعتبر است",
        "ENTRY_CONTEXT_POSITION_MULTIPLIER_MISMATCH": "ضرایب قرارداد ذخیره‌شده در داده و اندازه‌گذاری با هم فرق دارند",
        "CONTRACT_MULTIPLIER_CHANGED": "ضریب قرارداد از زمان ورود تغییر کرده",
        "QUARANTINED_RECORD_REQUIRES_MANUAL_REVIEW": "این سابقه حتی پس از تطبیق اطلاعات، نیازمند بررسی دستی است",
    }

    if not isinstance(records, (list, tuple)):
        records = []

    stale_quarantine = [
        record for record in records
        if is_stale_quarantined_record(record)
    ]
    stale_reserved_risk = sum(
        float(record.get("position_size", {}).get("risk_budget", 0) or 0)
        for record in stale_quarantine
        if isinstance(record.get("position_size"), dict)
        and isinstance(record.get("position_size", {}).get("risk_budget", 0), (int, float))
        and math.isfinite(float(record.get("position_size", {}).get("risk_budget", 0) or 0))
    )
    unresolved = [
        record for record in records
        if isinstance(record, dict)
        and record.get("status") in ("OPEN", "REVIEW_REQUIRED")
        and not is_stale_quarantined_record(record)
    ]

    if not unresolved and not stale_quarantine:
        return (
            "🧭 پایش معاملات آزمایشی\n"
            "در حال حاضر هیچ معامله باز یا نیازمند بررسی وجود ندارد."
        )

    sections = [
        "🧭 پایش هوشمند معاملات آزمایشی",
        "━━━━━━━━━━━━━━━━━━"
    ]
    if stale_quarantine:
        sections.append(
            f"🗃 سوابق قرنطینه قدیمی: {len(stale_quarantine)} مورد؛ "
            "جزئیات قدیمی از پیام زنده حذف شده‌اند. "
            f"ریسک PAPER همچنان محفوظ است: {number(stale_reserved_risk, 2)} دلار."
        )

    for record in unresolved:
        signal_id = record.get("id", "نامشخص")
        market = record.get("market", "نامشخص")
        direction = record.get("direction", "نامشخص")
        status = record.get("status")
        timeframe = str(record.get("timeframe") or "15m").strip().upper()
        entry = record.get("entry")
        stop = record.get("stop_loss")
        targets = record.get("take_profits", [])
        confidence = record.get("confidence")
        position_size = record.get("position_size")
        reserved_risk = (
            position_size.get("risk_budget")
            if isinstance(position_size, dict) else record.get("reserved_risk_amount")
        )
        target_levels = (
            " | ".join(
                f"TP{index + 1}: {number(value, 4)}"
                for index, value in enumerate(targets[:3])
            )
            if isinstance(targets, (list, tuple)) else "ثبت نشده"
        )

        highest = int(
            record.get("highest_target_hit", 0) or 0
        )

        item = market_results.get(market, {})
        current, current_candle = latest_market_price(item, bot, market=market)

        if status == "REVIEW_REQUIRED":
            evaluation_status = str(
                record.get("evaluation_status") or "REVIEW_REQUIRED"
            )
            review_reason = str(record.get("review_reason") or "").strip()

            if evaluation_status == "AMBIGUOUS_SAME_CANDLE":
                reason_text = (
                    "علت: حد سود و حد ضرر در یک کندل لمس شده‌اند؛ "
                    "ترتیب برخورد از داده OHLC قابل تشخیص نیست.\n"
                    f"🕯 کندل مبهم: "
                    f"{timestamp_text(record.get('ambiguous_candle_time'))}"
                )
            elif evaluation_status == "INSTRUMENT_SOURCE_MISMATCH":
                reason_text = (
                    "علت: اطلاعات منبع یا مشخصات قرارداد فیوچرز با قرارداد "
                    "معتبر Toobit تطبیق ندارد. این سابقه قرنطینه شده و "
                    "ریسک PAPER آن تا بررسی دستی آزاد نمی‌شود."
                )
            else:
                reason_text = (
                    f"علت: وضعیت نیازمند بررسی ({evaluation_status})."
                )

            if review_reason:
                reason_text += f"\nجزئیات: {review_reason}"

            audit_finding = instrument_findings.get(str(signal_id), {})
            audit_reasons = audit_finding.get("reasons", [])
            if isinstance(audit_reasons, (list, tuple)) and audit_reasons:
                readable_reasons = [
                    reason_labels.get(str(reason), str(reason))
                    for reason in audit_reasons
                ]
                reason_text += (
                    "\n🔎 جزئیات بررسی قرارداد: "
                    + "؛ ".join(readable_reasons)
                )

            historical = audit_finding.get(
                "historical_entry_metadata_details", {}
            )
            current_details = audit_finding.get(
                "current_contract_details", {}
            )
            if isinstance(historical, dict) and isinstance(current_details, dict):
                def audit_text(value):
                    return "ثبت نشده" if value is None or value == "" else str(value)

                def audit_multiplier(value):
                    return (
                        number(value, 8)
                        if value is not None and isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(float(value))
                        else "ثبت نشده"
                    )

                reason_text += (
                    "\n📚 مشخصات ذخیره‌شده زمان ورود: "
                    f"منبع={audit_text(historical.get('data_source'))} | "
                    f"نماد={audit_text(historical.get('contract_symbol'))} | "
                    f"نوع={audit_text(historical.get('instrument_type'))} | "
                    f"ضریب={audit_multiplier(historical.get('contract_multiplier'))}"
                    "\n📦 مشخصات اندازه‌گذاری: "
                    f"نماد={audit_text(historical.get('position_symbol'))} | "
                    f"نوع={audit_text(historical.get('position_instrument_type'))} | "
                    f"واحد={audit_text(historical.get('quantity_unit'))} | "
                    f"روش={audit_text(historical.get('sizing_mode'))} | "
                    f"ضریب={audit_multiplier(historical.get('position_contract_multiplier'))}"
                    "\n🔄 قرارداد فعلی: "
                    f"منبع={audit_text(current_details.get('data_source'))} | "
                    f"نماد={audit_text(current_details.get('contract_symbol'))} | "
                    f"نوع={audit_text(current_details.get('instrument_type'))} | "
                    f"ضریب={audit_multiplier(current_details.get('contract_multiplier'))}"
                )

            reserved_risk = (
                position_size.get("risk_budget")
                if isinstance(position_size, dict) else None
            )
            risk_text = (
                f"\n🔒 ریسک رزروشده: {number(reserved_risk, 2)} دلار PAPER"
                if reserved_risk is not None else ""
            )

            sections.append(
                f"\n⚠️ سیگنال شماره #{signal_id} — نیازمند بررسی\n"
                f"📊 بازار: {market} | جهت: {direction} | تایم‌فریم: {timeframe}\n"
                f"🎯 ورود: {number(entry, 4)} | 🛑 حد ضرر: {number(stop, 4)}\n"
                f"🎯 سطوح هدف: {target_levels}\n"
                f"{reason_text}{risk_text}\n"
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
            f"📊 بازار: {market} | جهت: {direction} | تایم‌فریم: {timeframe}\n"
            f"🎯 ورود: {number(entry, 4)}\n"
            f"💰 آخرین قیمت کندل بسته‌شده ۱۵دقیقه‌ای (مرجع بازار): {current_text}\n"
            f"🛑 حد ضرر: {number(stop, 4)} | {stop_distance_text}\n"
            f"🎯 همه اهداف: {target_levels}\n"
            f"🎯 هدف بعدی: {next_target_name} = "
            f"{number(next_target, 4)} | {target_distance_text}\n"
            f"📌 پیشرفت: {progress_text}\n"
            f"⭐ امتیاز کیفیت ثبت‌شده: {number(confidence, 1)} از ۱۰۰\n"
            f"💼 ریسک رزروشده: {number(reserved_risk, 2)} دلار PAPER\n"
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
    performance = getattr(bot, "performance", None)
    records = getattr(performance, "records", [])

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


def build_live_monitor_report(bot, market_results, now=None):
    """Build the recurring status message from unresolved PAPER positions only."""
    current_time = now or datetime.now(timezone.utc)
    if current_time.tzinfo is None:
        current_time = current_time.replace(tzinfo=timezone.utc)
    current_time = current_time.astimezone(timezone.utc)
    return (
        "💎 فندق آلتیمیت AI | پایش زنده معاملات\n"
        f"🕒 زمان گزارش: {current_time.strftime('%Y-%m-%d %H:%M:%S UTC')}\n"
        "🧪 حالت: PAPER ONLY\n"
        "━━━━━━━━━━━━━━━━━━\n"
        + monitoring_report(bot, market_results)
    )


def send_periodic_report(bot, market_results, now=None, state=None):
    """Send at most one acknowledged two-hour report per UTC bucket."""
    if state is None:
        state = load_report_state()
    current_time = now or datetime.now(timezone.utc)
    bucket, due = report_due(state, current_time)

    if not due:
        return False

    message = build_live_monitor_report(bot, market_results)
    if os.getenv("PAPER_DEFER_TELEGRAM_DELIVERY", "").strip() == "1":
        queue_deferred_status_notification(
            message,
            f"PERIODIC_REPORT:{bucket}",
            "PERIODIC_REPORT",
            bucket=bucket,
        )
        logger.info("Two-hour Telegram report queued for durable post-checkpoint delivery: %s", bucket)
        return True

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


def _created_utc_date(value):
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed.astimezone(timezone.utc).date()
    except (TypeError, ValueError, OverflowError):
        return None


def _audit_candidate_selection(bot, candidate, status, reason, rank=None, slot_key=None):
    """Persist timeframe-slot ranking outcomes without generating Telegram noise."""
    audit = getattr(bot, "opportunity_audit", None)
    record = getattr(audit, "record", None)
    if not callable(record):
        return

    context = {
        "quality_score": candidate.get("quality_score"),
        "rank": rank,
        "selection_status": status,
        "signal_candle_time": candidate.get("signal_candle_time"),
        "slot_key": slot_key,
    }
    market_context = candidate.get("market_context")
    if isinstance(market_context, dict):
        context["market_context"] = market_context

    try:
        record(
            candidate["market"],
            candidate["signal"],
            candidate.get("signal_candle_time"),
            status,
            reason,
            context=context,
            timeframe=candidate.get("timeframe"),
        )
    except Exception:
        logger.exception(
            "Candidate selection audit failed: market=%s timeframe=%s",
            candidate.get("market"),
            candidate.get("timeframe"),
        )


def _has_watch_only_slot_status(audit, timeframe, slot_key):
    """Treat both sent and durably queued WATCH ONLY alerts as deduplicated."""
    slot_check = getattr(audit, "has_timeframe_slot_status", None)
    if not callable(slot_check):
        return True
    try:
        return bool(
            slot_check(timeframe, slot_key, "WATCH_ONLY_SENT")
            or slot_check(timeframe, slot_key, "WATCH_ONLY_QUEUED")
        )
    except Exception:
        logger.exception("WATCH ONLY slot deduplication check failed; suppressing alert")
        return True


def _send_watch_only_candidate(bot, candidate, reason, slot_key=None):
    """Send or durably queue one validated non-trading opportunity alert."""
    if not isinstance(candidate, dict) or candidate.get("watch_only") is not True:
        return False
    risk = candidate.get("risk")
    if not isinstance(risk, dict):
        return False
    entry, stop_loss, targets = risk.get("entry"), risk.get("stop_loss"), risk.get("take_profits")
    score = candidate.get("quality_score")

    def valid_price(value):
        if isinstance(value, bool):
            return False
        try:
            number = float(value)
        except (TypeError, ValueError, OverflowError):
            return False
        return math.isfinite(number) and number > 0

    if (not valid_price(entry) or not valid_price(stop_loss)
            or not isinstance(targets, (list, tuple)) or len(targets) != 3
            or not all(valid_price(value) for value in targets) or isinstance(score, bool)):
        return False
    try:
        score_value = float(score)
    except (TypeError, ValueError, OverflowError):
        return False
    if not math.isfinite(score_value) or not 0 <= score_value <= 100:
        return False

    if slot_key is None:
        slot_key = _timeframe_slot_key(candidate.get("signal_candle_time"), candidate.get("timeframe"))
    if isinstance(slot_key, bool):
        return False
    try:
        slot_key = int(slot_key)
    except (TypeError, ValueError, OverflowError):
        return False
    identity = (
        str(candidate.get("market") or "").strip().upper(),
        str(candidate.get("timeframe") or "").strip().lower(),
        str(candidate.get("signal") or "").strip().upper(),
        str(slot_key),
    )
    if not all(identity):
        return False

    message = (
        "👀 WATCH ONLY — فرصت برتر بازار\n"
        "⛔ فقط اطلاع‌رسانی؛ هیچ معامله یا ریسک PAPER ثبت نمی‌شود.\n\n"
        f"📊 بازار: {candidate.get('market', 'نامشخص')}\n"
        f"⏱ تایم‌فریم: {candidate.get('timeframe', 'نامشخص')}\n"
        f"🧭 جهت: {candidate.get('signal', 'نامشخص')}\n"
        f"⭐ امتیاز کیفیت: {score_value:.1f}/100\n"
        f"🎯 ورود پیشنهادی: {float(entry):,.4f}\n"
        f"🛑 حد ضرر: {float(stop_loss):,.4f}\n"
        f"🥇 TP1: {float(targets[0]):,.4f}\n"
        f"🥈 TP2: {float(targets[1]):,.4f}\n"
        f"🥉 TP3: {float(targets[2]):,.4f}\n\n"
        f"علت: {reason}\n"
        "این سطوح صرفاً برای پایش‌اند؛ ورود خودکار یا رزرو بودجه انجام نشده است."
    )
    if os.getenv("PAPER_DEFER_TELEGRAM_DELIVERY", "").strip() == "1":
        import hashlib
        stable_identity = "\x1f".join(identity)
        notification_id = "WATCH_ONLY:" + hashlib.sha256(stable_identity.encode("utf-8")).hexdigest()
        try:
            # False means an identical notification is already durably queued.
            return bool(queue_deferred_status_notification(message, notification_id, "WATCH_ONLY"))
        except Exception:
            logger.exception("Could not queue WATCH ONLY Telegram notification")
            return False

    sender = getattr(getattr(bot, "telegram", None), "send_status", None)
    if not callable(sender):
        return False
    try:
        return bool(sender(message))
    except Exception:
        logger.exception("WATCH ONLY Telegram delivery failed")
        return False


def _timeframe_slot_key(value, timeframe):
    """Return the UTC-aligned slot containing a timestamp, or None if invalid."""
    seconds = timestamp_sort_key(value)
    if not math.isfinite(seconds):
        return None
    width = {"1h": 3600, "4h": 4 * 3600}.get(str(timeframe).lower())
    if width is None:
        return None
    return int(seconds // width)


def _same_candle_time(left, right):
    left_seconds = timestamp_sort_key(left)
    right_seconds = timestamp_sort_key(right)
    return (
        math.isfinite(left_seconds)
        and math.isfinite(right_seconds)
        and abs(left_seconds - right_seconds) < 0.001
    )


def filter_best_timeframe_candidates(candidates, timeframe):
    """
    Keep the complete candidate pool for one explicitly scheduled timeframe.
    The shared dispatcher ranks candidates and applies quality, slot, duplicate,
    and WATCH ONLY fallback rules; never pre-select or fabricate a signal here.
    """
    timeframe = str(timeframe or "").strip().lower()
    if timeframe not in ("1h", "4h"):
        raise ValueError("Best-signal timeframe must be 1h or 4h")
    return [
        candidate
        for candidate in (candidates or [])
        if isinstance(candidate, dict)
        and str(candidate.get("timeframe") or "").strip().lower() == timeframe
    ]


def filter_four_hour_candidates(candidates):
    """Backward-compatible 4h candidate filter."""
    return filter_best_timeframe_candidates(candidates, "4h")



def register_approved_candidates(bot, candidates, now=None):
    """Register at most the highest-quality candidate per global UTC timeframe slot."""
    registered = []
    current_time = now or datetime.now(timezone.utc)
    if current_time.tzinfo is None:
        current_time = current_time.replace(tzinfo=timezone.utc)
    else:
        current_time = current_time.astimezone(timezone.utc)

    timeframe_candidates = [
        candidate for candidate in candidates
        if isinstance(candidate, dict)
        and str(candidate.get("timeframe") or "").strip().lower() in ("1h", "4h")
    ]

    # Compatibility for older callers/tests that submit timeframe-less candidates.
    if not timeframe_candidates:
        for candidate in candidates:
            if not isinstance(candidate, dict):
                continue
            if candidate.get("market") not in bot.MARKETS or candidate.get("signal") not in ("LONG", "SHORT"):
                continue
            signal_id = bot.register_and_send(candidate)
            if signal_id is not None:
                registered.append(signal_id)
        return registered

    snapshot = getattr(bot.performance, "records_snapshot", None)
    try:
        records = snapshot() if callable(snapshot) else []
    except Exception:
        logger.exception("Cannot read PAPER history; timeframe-slot dispatch fails closed")
        return []
    if not isinstance(records, (list, tuple)):
        logger.error("PAPER history has an invalid shape; timeframe-slot dispatch fails closed")
        return []

    # The 4h and 1h streams each have one global opportunity slot. A single
    # market must not consume a separate daily quota or block the other stream.
    for timeframe in ("4h", "1h"):
        current_slot = _timeframe_slot_key(current_time, timeframe)
        if current_slot is None:
            logger.error("Cannot calculate UTC slot for timeframe=%s; dispatch fails closed", timeframe)
            continue

        minimum_score = DAILY_TIMEFRAME_MINIMUM_SCORES[timeframe]

        matching_records = [
            record for record in records
            if isinstance(record, dict)
            and str(record.get("timeframe") or "").strip().lower() == timeframe
        ]

        slot_blocker = None
        invalid_timestamp_record = None
        used_candles = []
        for record in matching_records:
            created_at = record.get("created_at")
            record_slot = _timeframe_slot_key(created_at, timeframe)
            if record_slot is None:
                invalid_timestamp_record = record
                break
            if record_slot == current_slot:
                slot_blocker = record
                break
            candle_time = record.get("signal_candle_time")
            if candle_time is not None:
                used_candles.append((record.get("market"), candle_time))

        pair_candidates = [
            candidate for candidate in timeframe_candidates
            if candidate.get("market") in bot.MARKETS
            and str(candidate.get("timeframe") or "").strip().lower() == timeframe
            and candidate.get("signal") in ("LONG", "SHORT")
        ]

        if invalid_timestamp_record is not None:
            reason = "Existing PAPER record has an invalid creation timestamp; timeframe slot fails closed"
            logger.error(
                "TIMEFRAME_SLOT_BLOCKER | timeframe=%s | record_id=%s | reason=%s",
                timeframe, invalid_timestamp_record.get("id"), reason,
            )
            for candidate in pair_candidates:
                _audit_candidate_selection(bot, candidate, "SKIPPED_INVALID_SLOT_STATE", reason)
            continue

        if slot_blocker is not None:
            reason = "A PAPER signal already occupies the global UTC timeframe slot"
            logger.info(
                "TIMEFRAME_SLOT_OCCUPIED | timeframe=%s | market=%s | record_id=%s | created_at=%s",
                timeframe, slot_blocker.get("market"), slot_blocker.get("id"),
                slot_blocker.get("created_at"),
            )
            for candidate in pair_candidates:
                _audit_candidate_selection(bot, candidate, "SKIPPED_TIMEFRAME_SLOT", reason)

            # A full global slot must block another PAPER registration, but it
            # must not hide the best otherwise-valid opportunity. Surface one
            # deduplicated WATCH ONLY alert without reserving risk or mutating
            # the active PAPER position.
            audit = getattr(bot, "opportunity_audit", None)
            already_sent = _has_watch_only_slot_status(audit, timeframe, current_slot)

            if not already_sent:
                ranked_watch = []
                for candidate in pair_candidates:
                    raw_score = candidate.get("quality_score")
                    if isinstance(raw_score, bool):
                        continue
                    try:
                        score = float(raw_score)
                    except (TypeError, ValueError, OverflowError):
                        continue
                    if not math.isfinite(score) or not minimum_score <= score <= 100.0:
                        continue
                    watch_candidate = dict(candidate)
                    watch_candidate["watch_only"] = True
                    ranked_watch.append((score, watch_candidate))

                ranked_watch.sort(key=lambda item: (
                    -item[0],
                    str(item[1].get("market", "")),
                    str(item[1].get("signal", "")),
                    str(item[1].get("signal_candle_time", "")),
                ))

                for rank, (score, watch_candidate) in enumerate(ranked_watch, start=1):
                    _audit_candidate_selection(
                        bot, watch_candidate, "RANKED_SLOT_BLOCKED_WATCH_ONLY",
                        "Global PAPER timeframe slot is already occupied; candidate is informational only",
                        rank, slot_key=current_slot,
                    )
                    if _send_watch_only_candidate(
                        bot,
                        watch_candidate,
                        f"سهمیه جهانی {timeframe} قبلاً توسط سیگنال PAPER دیگری اشغال شده است؛ "
                        "این فرصت فقط برای پایش گزارش می‌شود و معامله جدیدی ثبت نمی‌شود.",
                        slot_key=current_slot,
                    ):
                        _audit_candidate_selection(
                            bot, watch_candidate,
                            "WATCH_ONLY_QUEUED" if os.getenv("PAPER_DEFER_TELEGRAM_DELIVERY", "").strip() == "1" else "WATCH_ONLY_SENT",
                            "Best validated candidate surfaced while the global PAPER timeframe slot was occupied",
                            rank, slot_key=current_slot,
                        )
                        logger.info(
                            "Slot-blocked best candidate delivered WATCH ONLY: timeframe=%s market=%s score=%.1f slot=%s",
                            timeframe, watch_candidate["market"], score, current_slot,
                        )
                        break
                    _audit_candidate_selection(
                        bot, watch_candidate, "WATCH_ONLY_DELIVERY_FAILED",
                        "Candidate could not be validated or Telegram did not confirm delivery",
                        rank,
                    )
            continue

        eligible = []
        for candidate in pair_candidates:
            raw_score = candidate.get("quality_score")
            if isinstance(raw_score, bool):
                continue
            try:
                score = float(raw_score)
            except (TypeError, ValueError, OverflowError):
                continue
            if not math.isfinite(score) or not minimum_score <= score <= 100.0:
                _audit_candidate_selection(
                    bot, candidate, "REJECTED_SELECTOR_VALIDATION",
                    f"Quality score must be finite and between {minimum_score:.1f} and 100.0",
                )
                continue

            candle_time = candidate.get("signal_candle_time")
            if candle_time is not None and any(
                used_market == candidate.get("market")
                and _same_candle_time(used_time, candle_time)
                for used_market, used_time in used_candles
            ):
                _audit_candidate_selection(
                    bot, candidate, "SKIPPED_DUPLICATE_SIGNAL_CANDLE",
                    "This market/timeframe signal candle was already used by a prior PAPER signal",
                )
                continue
            eligible.append((score, candidate))

        eligible.sort(key=lambda item: (
            -item[0],
            str(item[1].get("market", "")),
            str(item[1].get("signal", "")),
            str(item[1].get("signal_candle_time", "")),
        ))

        for rank, (score, candidate) in enumerate(eligible, start=1):
            logger.info(
                "Timeframe candidate ranked: timeframe=%s rank=%s market=%s direction=%s score=%.1f minimum=%.1f",
                timeframe, rank, candidate["market"], candidate["signal"], score, minimum_score,
            )

        selected = False
        watch_only_ranked = []
        for rank, (score, candidate) in enumerate(eligible, start=1):
            if candidate.get("watch_only") is True:
                watch_only_ranked.append((
                    score, candidate, rank,
                    "سقف ریسک تجمیعی PAPER تکمیل شده است؛ این فرصت فقط برای پایش گزارش می‌شود و معامله‌ای ثبت نمی‌شود.",
                ))
                _audit_candidate_selection(
                    bot, candidate, "RANKED_WATCH_ONLY",
                    "Candidate passed signal quality gates but aggregate PAPER risk budget is unavailable",
                    rank,
                )
                continue

            # A same-market/timeframe OPEN or REVIEW_REQUIRED record is a
            # deterministic uniqueness blocker. Surface the otherwise-valid
            # candidate as informational WATCH ONLY instead of silently
            # dropping it; never call registration or reserve risk.
            active_duplicate = next((
                record for record in records
                if isinstance(record, dict)
                and str(record.get("market") or "").strip() == str(candidate.get("market") or "").strip()
                and str(record.get("timeframe") or "15m").strip().lower() == timeframe
                and record.get("status") in ("OPEN", "REVIEW_REQUIRED")
            ), None)
            if active_duplicate is not None:
                watch_candidate = dict(candidate)
                watch_candidate["watch_only"] = True
                duplicate_reason = (
                    "یک موقعیت PAPER فعال یا نیازمند بررسی برای همین بازار و تایم‌فریم وجود دارد "
                    f"(شناسه {active_duplicate.get('id', 'نامشخص')}، وضعیت {active_duplicate.get('status')}). "
                    "برای جلوگیری از معامله تکراری، این فرصت فقط جهت پایش گزارش می‌شود؛ "
                    "هیچ معامله یا ریسک جدیدی ثبت نمی‌شود."
                )
                watch_only_ranked.append((
                    score, watch_candidate, rank, duplicate_reason,
                ))
                _audit_candidate_selection(
                    bot, candidate, "RANKED_DUPLICATE_BLOCKED_WATCH_ONLY",
                    duplicate_reason, rank,
                )
                logger.info(
                    "Duplicate-blocked candidate ranked WATCH ONLY: timeframe=%s market=%s record_id=%s score=%.1f",
                    timeframe, candidate["market"], active_duplicate.get("id"), score,
                )
                continue

            try:
                signal_id = bot.register_and_send(candidate)
            except Exception:
                logger.exception(
                    "Timeframe candidate registration raised: timeframe=%s rank=%s market=%s",
                    timeframe, rank, candidate["market"],
                )
                _audit_candidate_selection(
                    bot, candidate, "REGISTRATION_FAILED",
                    "Registration raised an exception; trying the next-ranked candidate", rank,
                )
                continue

            if signal_id is None:
                rejection = getattr(
                    getattr(bot, "performance", None),
                    "last_registration_rejection",
                    None,
                )
                if isinstance(rejection, dict):
                    reason_code = str(rejection.get("reason_code") or "UNSPECIFIED")
                    reason = str(rejection.get("reason") or "Registration rejected")
                    details = rejection.get("details", {})
                else:
                    reason_code = "UNSPECIFIED"
                    reason = "Performance engine did not provide a rejection reason"
                    details = {}
                logger.info(
                    "Timeframe candidate registration rejected: timeframe=%s rank=%s market=%s score=%.1f code=%s reason=%s details=%s; trying next candidate",
                    timeframe, rank, candidate["market"], score,
                    reason_code, reason, details,
                )
                _audit_candidate_selection(
                    bot, candidate, "REGISTRATION_REJECTED",
                    f"{reason_code}: {reason}; details={details}; next-ranked candidate will be tried",
                    rank,
                )
                continue

            registered.append(signal_id)
            selected = True
            logger.info(
                "Best global PAPER candidate registered: timeframe=%s market=%s direction=%s score=%.1f id=%s slot=%s",
                timeframe, candidate["market"], candidate["signal"], score, signal_id, current_slot,
            )
            _audit_candidate_selection(
                bot, candidate, "SELECTED_TIMEFRAME_CANDIDATE",
                f"Highest-ranked candidate successfully registered for the global UTC {timeframe} slot",
                rank,
            )
            for lower_rank, (_, lower_candidate) in enumerate(eligible[rank:], start=rank + 1):
                _audit_candidate_selection(
                    bot, lower_candidate, "NOT_SELECTED_TIMEFRAME_RANK",
                    f"A higher-ranked candidate was successfully registered at rank {rank}",
                    lower_rank,
                )
            break

        if not selected and watch_only_ranked:
            _, watch_candidate, watch_rank, watch_reason = watch_only_ranked[0]
            audit = getattr(bot, "opportunity_audit", None)
            already_sent = _has_watch_only_slot_status(audit, timeframe, current_slot)

            if not already_sent:
                if _send_watch_only_candidate(
                    bot, watch_candidate, watch_reason, slot_key=current_slot
                ):
                    _audit_candidate_selection(
                        bot, watch_candidate,
                        "WATCH_ONLY_QUEUED" if os.getenv("PAPER_DEFER_TELEGRAM_DELIVERY", "").strip() == "1" else "WATCH_ONLY_SENT",
                        "Best validated candidate queued or sent as non-trading WATCH ONLY alert",
                        watch_rank, slot_key=current_slot,
                    )
                    logger.info(
                        "WATCH ONLY opportunity %s: timeframe=%s market=%s score=%.1f slot=%s",
                        "queued for durable delivery" if os.getenv("PAPER_DEFER_TELEGRAM_DELIVERY", "").strip() == "1" else "delivered",
                        timeframe, watch_candidate["market"],
                        float(watch_candidate["quality_score"]), current_slot,
                    )
                else:
                    _audit_candidate_selection(
                        bot, watch_candidate, "WATCH_ONLY_DELIVERY_FAILED",
                        "WATCH ONLY alert could not be validated or Telegram did not confirm delivery",
                        watch_rank,
                    )
            else:
                logger.info(
                    "WATCH ONLY already delivered for timeframe slot=%s timeframe=%s",
                    current_slot, timeframe,
                )

        if not selected and eligible:
            logger.warning(
                "No PAPER candidate registered: timeframe=%s eligible=%s watch_only=%s",
                timeframe, len(eligible), len(watch_only_ranked),
            )

    return registered

def log_portfolio_risk_snapshot(bot):
    """Log unresolved PAPER risk reservations on every analysis cycle."""
    budget_reader = getattr(bot, "portfolio_risk_budget", None)
    if not callable(budget_reader):
        logger.error(
            "PAPER PORTFOLIO RISK SNAPSHOT unavailable: "
            "portfolio risk reader is missing"
        )
        return None

    try:
        budget = budget_reader()
    except Exception:
        logger.exception(
            "PAPER PORTFOLIO RISK SNAPSHOT failed unexpectedly"
        )
        return None

    if budget is None:
        logger.warning(
            "PAPER PORTFOLIO RISK SNAPSHOT | "
            "new_entries_blocked=true | reason=NO_SAFE_BUDGET_OR_INVALID_STATE"
        )
        return None

    logger.info(
        "PAPER PORTFOLIO RISK AVAILABILITY | reserved=%.4f cap=%.4f available=%.4f",
        float(budget["active_reserved"]),
        float(budget["aggregate_cap"]),
        float(budget["available"]),
    )
    return budget



def reconcile_closed_paper_funding(bot):
    """Run read-only Toobit funding reconciliation for closed PAPER futures."""
    performance = getattr(bot, "performance", None)
    if performance is None:
        logger.warning("PAPER funding reconciliation skipped: performance store unavailable")
        return {"eligible": 0, "updated": 0, "failed": 0}

    try:
        result = reconcile_closed_futures(performance)
        logger.info(
            "PAPER funding reconciliation | eligible=%s updated=%s failed=%s",
            result.get("eligible", 0),
            result.get("updated", 0),
            result.get("failed", 0),
        )
        return result
    except Exception:
        # Funding diagnostics must never interrupt live PAPER market analysis.
        logger.exception("Closed PAPER futures funding reconciliation failed")
        return {"eligible": 0, "updated": 0, "failed": 1}

def save_performance_state_or_fail(performance, exception_active=False):
    """Never let an unsaved PAPER ledger produce a green workflow."""
    try:
        performance.save()
    except Exception as error:
        logger.exception("Performance save failed")
        if not exception_active:
            raise RuntimeError(
                "PAPER performance state could not be saved; refusing a successful cycle."
            ) from error


def build_cycle_health_summary(
    market_results, markets, analyzed_timeframes,
    risk_budget_available=None, funding_reconciliation=None,
):
    """Render a truthful per-market PAPER cycle health summary for GitHub Actions."""
    market_results = market_results if isinstance(market_results, dict) else {}
    available = [
        market for market in markets
        if isinstance(market_results.get(market), dict)
        and market_results[market].get("status") == "OK"
    ]
    unavailable = [market for market in markets if market not in available]
    expected_timeframes = len(markets) * 2
    if not available or analyzed_timeframes <= 0:
        status = "FAILED"
    elif (
        unavailable
        or analyzed_timeframes < expected_timeframes
        or risk_budget_available is False
        or (
            isinstance(funding_reconciliation, dict)
            and int(funding_reconciliation.get("failed", 0) or 0) > 0
        )
    ):
        status = "DEGRADED"
    else:
        status = "HEALTHY"

    lines = [
        "## FANDOGH PAPER cycle health",
        "",
        f"- Overall status: **{status}**",
        f"- Successfully analyzed market/timeframes: **{analyzed_timeframes}**",
        f"- Markets with valid source data: **{len(available)}/{len(markets)}**",
        f"- Portfolio risk budget: **{'AVAILABLE' if risk_budget_available is True else 'UNAVAILABLE / NOT VERIFIED' if risk_budget_available is False else 'NOT REPORTED'}**",
        f"- Funding reconciliation failures: **{int(funding_reconciliation.get('failed', 0) or 0) if isinstance(funding_reconciliation, dict) else 'NOT REPORTED'}**",
        "",
        "| Market | Data status | Detail |",
        "|---|---|---|",
    ]
    for market in markets:
        item = market_results.get(market)
        if isinstance(item, dict) and item.get("status") == "OK":
            detail = "Valid market data received"
            market_status = "OK"
        else:
            error = item.get("error") if isinstance(item, dict) else None
            detail = str(error or "Market data unavailable").replace("|", "/")
            market_status = "ERROR"
        lines.append(f"| {market} | {market_status} | {detail} |")
    return "\n".join(lines)


def append_github_step_summary(summary):
    """Append cycle health to the Actions summary when running on GitHub."""
    summary_path = os.getenv("GITHUB_STEP_SUMMARY")
    if not summary_path:
        return
    with open(summary_path, "a", encoding="utf-8") as summary_file:
        summary_file.write(summary + "\n")


def capture_forward_opportunity_audit(
    bot, market, timeframe, candles, item, trading_rules, now_ms
):
    """Run optional read-only opportunity replay without blocking PAPER analysis."""
    audit = getattr(bot, "opportunity_audit", None)
    capture = getattr(audit, "capture_forward_candles", None)
    if not callable(capture):
        return

    try:
        to_records = getattr(candles, "to_dict", None)
        if callable(to_records):
            candle_records = to_records("records")
        elif isinstance(candles, (list, tuple)):
            candle_records = list(candles)
        else:
            raise TypeError(
                "Opportunity audit candles must be a DataFrame or a list/tuple"
            )

        result = capture(
            market=market,
            timeframe=timeframe,
            candles=candle_records,
            data_source=item.get("data_source"),
            instrument_type=trading_rules.get("instrument_type"),
            max_candles=96,
            completed_before_ms=now_ms,
        )
    except Exception:
        logger.exception(
            "Optional opportunity audit failed; continuing PAPER analysis | "
            "market=%s timeframe=%s",
            market,
            timeframe,
        )
        return

    if not isinstance(result, dict):
        logger.warning(
            "Optional opportunity audit returned an invalid result; "
            "continuing PAPER analysis | market=%s timeframe=%s type=%s",
            market,
            timeframe,
            type(result).__name__,
        )
        return

    if result.get("captured") or result.get("completed"):
        logger.info(
            "REJECTED OPPORTUNITY REPLAY | market=%s timeframe=%s captured=%s completed=%s pending=%s",
            market,
            timeframe,
            result.get("captured", 0),
            result.get("completed", 0),
            result.get("pending", 0),
        )


def assess_global_crisis_context(bot):
    """Assess the crisis-news radar once per live cycle; never assume missing means normal."""
    monitor = getattr(bot, "global_crisis_monitor", None)
    assess = getattr(monitor, "assess", None)
    if not callable(assess):
        logger.error("Global crisis radar is unavailable in the live PAPER cycle")
        return {
            "status": "UNKNOWN",
            "risk_multiplier": 0.9,
            "events": [],
            "successful_sources": [],
            "failed_sources": ["MONITOR_UNAVAILABLE"],
            "mode": "PAPER_ONLY",
        }

    try:
        context = assess()
        if not isinstance(context, dict):
            raise ValueError("Global crisis radar returned a non-dictionary result")
        result = dict(context)
        multiplier = result.get("risk_multiplier")
        try:
            multiplier = float(multiplier)
        except (TypeError, ValueError, OverflowError):
            multiplier = float("nan")
        if not math.isfinite(multiplier) or not 0.0 <= multiplier <= 1.0:
            logger.error("Global crisis radar returned an invalid risk multiplier")
            result.update({
                "status": "DEGRADED",
                "risk_multiplier": 0.9,
                "failed_sources": list(result.get("failed_sources") or [])
                + ["INVALID_RISK_MULTIPLIER"],
            })
        result["mode"] = "PAPER_ONLY"
        return result
    except Exception:
        logger.exception("Global crisis news monitor failed in live PAPER cycle")
        return {
            "status": "UNKNOWN",
            "risk_multiplier": 0.9,
            "events": [],
            "successful_sources": [],
            "failed_sources": ["MONITOR_EXCEPTION"],
            "mode": "PAPER_ONLY",
        }


def assess_global_macro_context(bot):
    """Assess official macro-policy events with a conservative UNKNOWN fallback."""
    monitor = getattr(bot, "global_macro_monitor", None)
    assess = getattr(monitor, "assess", None)
    if not callable(assess):
        logger.error("Global macro radar is unavailable in the live PAPER cycle")
        return {
            "status": "UNKNOWN", "risk_multiplier": 0.75, "events": [],
            "successful_sources": [], "failed_sources": ["MONITOR_UNAVAILABLE"],
            "mode": "PAPER_ONLY",
        }
    try:
        context = assess()
        if not isinstance(context, dict):
            raise ValueError("Global macro radar returned a non-dictionary result")
        result = dict(context)
        try:
            multiplier = float(result.get("risk_multiplier"))
        except (TypeError, ValueError, OverflowError):
            multiplier = float("nan")
        if not math.isfinite(multiplier) or not 0.0 <= multiplier <= 1.0:
            result.update({
                "status": "DEGRADED", "risk_multiplier": 0.75,
                "failed_sources": list(result.get("failed_sources") or [])
                + ["INVALID_RISK_MULTIPLIER"],
            })
        result["mode"] = "PAPER_ONLY"
        return result
    except Exception:
        logger.exception("Global macro event monitor failed in live PAPER cycle")
        return {
            "status": "UNKNOWN", "risk_multiplier": 0.75, "events": [],
            "successful_sources": [], "failed_sources": ["MONITOR_EXCEPTION"],
            "mode": "PAPER_ONLY",
        }


def assess_cross_market_stress_context(bot, market_results):
    """Compare only the configured Toobit perpetual market payloads."""
    engine = getattr(bot, "cross_market_stress_engine", None)
    analyze = getattr(engine, "analyze", None)
    if not callable(analyze):
        logger.error("Cross-market stress engine is unavailable in the live PAPER cycle")
        return {
            "status": "UNKNOWN", "risk_multiplier": 0.75,
            "reasons": ["MONITOR_UNAVAILABLE"], "metrics": {},
            "mode": "PAPER_ONLY",
        }
    payloads = {
        market: market_results.get(market)
        for market in getattr(bot, "MARKETS", ("BTC/USD", "XAU/USD"))
    }
    try:
        context = analyze(payloads)
        if not isinstance(context, dict):
            raise ValueError("Cross-market stress engine returned a non-dictionary result")
        result = dict(context)
        try:
            multiplier = float(result.get("risk_multiplier"))
        except (TypeError, ValueError, OverflowError):
            multiplier = float("nan")
        if not math.isfinite(multiplier) or not 0.0 <= multiplier <= 1.0:
            reasons = result.get("reasons")
            reasons = list(reasons) if isinstance(reasons, (list, tuple)) else []
            if str(result.get("status") or "").upper() == "HALT":
                result.update({
                    "status": "HALT",
                    "risk_multiplier": 0.0,
                    "reasons": reasons + ["INVALID_RISK_MULTIPLIER_HALT_PRESERVED"],
                })
            else:
                result.update({
                    "status": "UNKNOWN", "risk_multiplier": 0.75,
                    "reasons": reasons + ["INVALID_RISK_MULTIPLIER"],
                })
        result["mode"] = "PAPER_ONLY"
        return result
    except Exception:
        logger.exception("Cross-market stress monitor failed in live PAPER cycle")
        return {
            "status": "UNKNOWN", "risk_multiplier": 0.75,
            "reasons": ["MONITOR_EXCEPTION"], "metrics": {},
            "mode": "PAPER_ONLY",
        }


def assess_and_attach_environment_contexts(bot, market_results):
    """Assess shared environment context once and attach it only to healthy markets."""
    global_crisis = assess_global_crisis_context(bot)
    global_macro = assess_global_macro_context(bot)
    cross_market = assess_cross_market_stress_context(bot, market_results)
    markets = getattr(bot, "MARKETS", ("BTC/USD", "XAU/USD"))
    for market in markets:
        item = market_results.get(market) if isinstance(market_results, dict) else None
        if isinstance(item, dict) and item.get("status") == "OK":
            item["global_crisis"] = global_crisis
            item["global_macro"] = global_macro
            item["cross_market_stress"] = cross_market
    return {
        "global_crisis": global_crisis,
        "global_macro": global_macro,
        "cross_market_stress": cross_market,
    }


def run_cycle():
    bot = UltimateAI()
    performance_saved_before_report = False

    try:
        # Read-only risk audit runs even when no signal candidate is produced.
        risk_budget = log_portfolio_risk_snapshot(bot)
        bot.deliver_pending_notifications()

        # Reconcile closed PAPER futures before this cycle's market scan.
        funding_reconciliation = reconcile_closed_paper_funding(bot)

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

        # The live run_cycle path is independent of UltimateAI.run(); assess
        # the crisis radar here and attach one shared result to every market.
        environment_contexts = assess_and_attach_environment_contexts(
            bot, market_results
        )
        global_crisis_context = environment_contexts["global_crisis"]
        global_macro_context = environment_contexts["global_macro"]
        cross_market_context = environment_contexts["cross_market_stress"]
        logger.info(
            "GLOBAL CRISIS RADAR | status=%s risk_multiplier=%s "
            "corroborated=%s single_source=%s successful=%s failed=%s",
            global_crisis_context.get("status"),
            global_crisis_context.get("risk_multiplier"),
            global_crisis_context.get("corroborated_event_count"),
            global_crisis_context.get("single_source_event_count"),
            global_crisis_context.get("successful_sources"),
            global_crisis_context.get("failed_sources"),
        )
        logger.info(
            "GLOBAL MACRO RADAR | status=%s risk_multiplier=%s high=%s medium=%s",
            global_macro_context.get("status"),
            global_macro_context.get("risk_multiplier"),
            global_macro_context.get("high_impact_count"),
            global_macro_context.get("medium_impact_count"),
        )
        logger.info(
            "CROSS-MARKET SYSTEMIC STRESS | status=%s risk_multiplier=%s reasons=%s",
            cross_market_context.get("status"),
            cross_market_context.get("risk_multiplier"),
            cross_market_context.get("reasons"),
        )

        # Revalidate feed identity at the cycle boundary. Never trust an upstream
        # status flag without exact Toobit USDT perpetual metadata.
        identity_rejected_markets = set()
        for market in bot.MARKETS:
            item = market_results.get(market)
            if isinstance(item, dict) and item.get("status") == "OK":
                contract_error = perpetual_market_result_error(market, item)
                if contract_error is not None:
                    identity_rejected_markets.add(market)
                    market_results[market] = {
                        "status": "ERROR",
                        "error": f"Perpetual contract validation failed: {contract_error}",
                    }

        candidates = []
        market_status = []
        analyzed_timeframes = 0

        now_ms = int(datetime.now(timezone.utc).timestamp() * 1000)

        for market in bot.MARKETS:
            item = market_results.get(market)

            if market in identity_rejected_markets:
                market_status.append(
                    f"❌ {market}: هویت قرارداد فیوچرز تأیید نشد؛ تحلیل و ارزیابی چرخه متوقف شد"
                )
                continue

            if not isinstance(item, dict) or item.get("status") != "OK":
                # Resolve already-quarantined ambiguous records conservatively
                # even when this cycle has no fresh market feed. Open positions
                # are otherwise left untouched until valid 1m candles arrive.
                for lifecycle_timeframe in ("15m", "1h", "4h"):
                    bot.evaluate_market_performance(
                        market, [], timeframe=lifecycle_timeframe,
                        interval_ms=INTERVALS["1m"],
                    )
                market_status.append(
                    f"❌ {market}: داده معتبر در دسترس نیست؛ ارزیابی خروج معاملات باز متوقف شد."
                )
                continue

            try:
                # Forward only verified Toobit perpetual metadata and the
                # independently timestamped top-of-book quote. Missing quote
                # fields remain unavailable; they never block lifecycle work.
                trading_rules = item.get("trading_rules")
                trading_rules = trading_rules if isinstance(trading_rules, dict) else {}
                instrument_context = None
                if (
                    item.get("data_source") == "TOOBIT_PERPETUAL"
                    and item.get("source_symbol") in ("BTC-SWAP-USDT", "XAU-SWAP-USDT")
                    and trading_rules.get("instrument_type") == "USDT_PERPETUAL"
                    and trading_rules.get("contract_multiplier") is not None
                ):
                    instrument_context = {
                        "data_source": item.get("data_source"),
                        "contract_symbol": item.get("source_symbol"),
                        "instrument_type": trading_rules.get("instrument_type"),
                        "contract_multiplier": trading_rules.get("contract_multiplier"),
                        "best_bid": item.get("best_bid"),
                        "best_ask": item.get("best_ask"),
                        "book_mid_price": item.get("book_mid_price"),
                        "book_time": item.get("book_time"),
                        "book_age_seconds": item.get("book_age_seconds"),
                        "book_source": item.get("book_source"),
                    }

                main_candles = bot.normalize_candles(item.get("candles"))

                timeframe_data = item.get("timeframes")
                if not isinstance(timeframe_data, dict):
                    for lifecycle_timeframe in ("15m", "1h", "4h"):
                        bot.evaluate_market_performance(
                            market, [], timeframe=lifecycle_timeframe,
                            interval_ms=INTERVALS["1m"],
                        )
                    market_status.append(
                        f"⚠️ {market}: داده تایم‌فریم‌ها موجود نیست؛ خروج معاملات باز تا دریافت کندل ۱ دقیقه‌ای متوقف شد."
                    )
                    continue

                # Evaluate every active PAPER horizon against the same fresh
                # 1m Toobit perpetual candles. This narrows the ambiguous
                # entry/exit window and prevents 1h/4h records from waiting for
                # their full candle to close before lifecycle evaluation.
                lifecycle_1m_available = False
                raw_lifecycle_candles = timeframe_data.get("1m")
                if isinstance(raw_lifecycle_candles, (list, tuple)) and raw_lifecycle_candles:
                    try:
                        # The market-data fetcher and historical backfill have
                        # already validated OHLCV. Do not apply the strategy
                        # normalizer's 250-row minimum to exit-only lifecycle data.
                        lifecycle_candles = recover_lifecycle_candle_history(
                            market, raw_lifecycle_candles, bot.performance
                        )
                        for lifecycle_timeframe in ("15m", "1h", "4h"):
                            bot.evaluate_market_performance(
                                market,
                                lifecycle_candles,
                                timeframe=lifecycle_timeframe,
                                instrument_context=instrument_context,
                                interval_ms=INTERVALS["1m"],
                                strict_initial_checkpoint=True,
                            )
                        lifecycle_1m_available = True
                    except Exception:
                        logger.exception(
                            "%s: one-minute PAPER lifecycle feed invalid; "
                            "open-position settlement is suspended until fresh 1m candles return",
                            market,
                        )

                if not lifecycle_1m_available:
                    # Do not settle OPEN records from 15m/1h/4h OHLC when
                    # the 1m lifecycle feed is unavailable. Only previously
                    # quarantined ambiguities may be resolved stop-first.
                    for lifecycle_timeframe in ("15m", "1h", "4h"):
                        bot.evaluate_market_performance(
                            market, [], timeframe=lifecycle_timeframe,
                            interval_ms=INTERVALS["1m"],
                        )
                    market_status.append(
                        f"⚠️ {market}: کندل ۱ دقیقه‌ای معتبر نیست؛ ارزیابی خروج معاملات باز موقتاً متوقف شد."
                    )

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

                        # Optional counterfactual replay must never block
                        # the primary PAPER signal-analysis path.
                        capture_forward_opportunity_audit(
                            bot,
                            market,
                            signal_timeframe,
                            candles,
                            item,
                            trading_rules,
                            now_ms,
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
                        analyzed_timeframes += 1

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

        cycle_summary = build_cycle_health_summary(
            market_results,
            bot.MARKETS,
            analyzed_timeframes,
            risk_budget_available=risk_budget is not None,
            funding_reconciliation=funding_reconciliation,
        )
        append_github_step_summary(cycle_summary)
        logger.info("%s", cycle_summary)
        if analyzed_timeframes <= 0:
            raise RuntimeError(
                "PAPER cycle produced no successful market/timeframe analysis; "
                "marking the workflow failed instead of reporting a false green run."
            )

        # Scheduled hourly and four-hour workflows each select only their
        # own timeframe. The shared dispatcher chooses the global winner.
        if os.getenv("FANDOGH_BEST_SIGNAL_ONLY", "").strip() == "1":
            best_timeframe = os.getenv(
                "FANDOGH_BEST_SIGNAL_TIMEFRAME", "4h"
            ).strip().lower()
            candidates = filter_best_timeframe_candidates(
                candidates, best_timeframe
            )
            if not candidates:
                logger.info(
                    "BEST_TIMEFRAME_SIGNAL | timeframe=%s | no eligible candidate; "
                    "no Telegram signal will be fabricated.",
                    best_timeframe,
                )
            else:
                logger.info(
                    "BEST_TIMEFRAME_SIGNAL | timeframe=%s | passing %d candidates "
                    "to the global quality/slot selector with WATCH ONLY fallback.",
                    best_timeframe, len(candidates),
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
            report_bucket, report_is_due = report_due(
                report_state, report_time
            )
            logger.info(
                "Two-hour Telegram report schedule: bucket=%s due=%s",
                report_bucket,
                report_is_due,
            )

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
            else:
                logger.info(
                    "Two-hour Telegram report skipped: current UTC bucket already delivered"
                )
        except Exception:
            logger.exception("Two-hour Telegram report failed")

    finally:
        if not performance_saved_before_report:
            save_performance_state_or_fail(
                bot.performance,
                exception_active=sys.exc_info()[0] is not None,
            )

        try:
            bot.telegram.close()
        except Exception:
            logger.exception("Telegram close failed")


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    run_cycle()
