import os
import math
import logging
import requests

logger = logging.getLogger("FANDOGH_TELEGRAM")

MAX_MESSAGE_LENGTH = 4000
TIMEOUT = 20

PERSIAN_DIGITS = str.maketrans("0123456789", "۰۱۲۳۴۵۶۷۸۹")


class TelegramBot:

    def __init__(self):
        self.token = os.getenv("BOT_TOKEN")
        self.chat_id = os.getenv("CHAT_ID")

        if not self.token:
            raise ValueError("BOT_TOKEN is missing")

        if not self.chat_id:
            raise ValueError("CHAT_ID is missing")

        self.api_url = f"https://api.telegram.org/bot{self.token}"
        self.session = requests.Session()

    def _split_message(self, message):
        message = str(message)
        chunks = []

        while len(message) > MAX_MESSAGE_LENGTH:
            split_at = message.rfind("\n", 0, MAX_MESSAGE_LENGTH)

            if split_at < 1:
                split_at = MAX_MESSAGE_LENGTH

            chunks.append(message[:split_at])
            message = message[split_at:].lstrip()

        if message:
            chunks.append(message)

        return chunks

    def send_message(self, message):
        if not isinstance(message, str) or not message.strip():
            return False

        chunks = self._split_message(message)
        for chunk in chunks:
            url = f"{self.api_url}/sendMessage"

            payload = {
                "chat_id": self.chat_id,
                "text": chunk,
                "disable_web_page_preview": True
            }

            try:
                response = self.session.post(
                    url,
                    json=payload,
                    timeout=TIMEOUT
                )

                response.raise_for_status()
                result = response.json()

                if not isinstance(result, dict) or result.get("ok") is not True:
                    logger.error("Telegram API returned an invalid or rejected response")
                    return False

            except (requests.RequestException, ValueError) as error:
                # Do not log exception text or traceback: requests errors may
                # include the Telegram API URL, which contains BOT_TOKEN.
                logger.error(
                    "Telegram message delivery failed (%s)",
                    type(error).__name__,
                )
                return False

        return True

    @staticmethod
    def _format_number(value):
        try:
            number = float(value)

            if not math.isfinite(number):
                return "نامعتبر"

            return f"{number:,.4f}".translate(PERSIAN_DIGITS)

        except (TypeError, ValueError, OverflowError):
            return "نامشخص"

    @staticmethod
    def _format_market(market):
        markets = {
            "BTC/USD": "بیت‌کوین",
            "BTC/USDT": "بیت‌کوین",
            "XAU/USD": "طلای جهانی",
            "XAUUSD": "طلای جهانی",
            "GC=F": "طلای جهانی",
        }

        return markets.get(str(market).upper(), str(market))

    @staticmethod
    def _format_source(market, source=None):
        market_key = str(market).upper()
        source_key = str(source or "").upper()

        if market_key in ("BTC/USD", "BTC/USDT"):
            if "PERPETUAL" in source_key or "SWAP" in source_key:
                return "Toobit Perpetual (قرارداد دائمی)"

            if "SPOT" in source_key or "TOOBIT" in source_key:
                return "Toobit Spot (بازار نقدی)"

            return source or "منبع ثبت‌نشده"

        if market_key in ("XAU/USD", "XAUUSD", "GC=F"):
            if "PERPETUAL" in source_key or "SWAP" in source_key:
                return "Toobit Perpetual (قرارداد دائمی)"

            if "SPOT" in source_key:
                return "Spot (بازار نقدی)"

            return source or "منبع ثبت‌نشده"

        return source or "منبع ثبت‌نشده"

    @staticmethod
    def _format_score(score):
        try:
            value = float(score)

            if not math.isfinite(value):
                return "نامشخص"

            return f"{value:.1f} از ۱۰۰".replace(
                ".", "٫"
            ).translate(PERSIAN_DIGITS)

        except (TypeError, ValueError, OverflowError):
            return "نامشخص"

    def send_signal(self, signal):

        if not isinstance(signal, dict):
            return False

        direction = signal.get("signal")

        if direction not in ("LONG", "SHORT"):
            return False

        risk = signal.get("risk")

        if not isinstance(risk, dict):
            logger.error("Missing risk calculation")
            return False

        # Explicit educational paper-only enforcement
        if (
            risk.get("mode") != "PAPER_ONLY"
            or risk.get("educational_only") is not True
        ):
            logger.error("Only explicitly educational paper signals are allowed")
            return False

        if risk.get("direction") != direction:
            logger.error("Signal and risk direction mismatch")
            return False

        entry = risk.get("entry")
        stop_loss = risk.get("stop_loss")
        targets = risk.get("take_profits")

        if not isinstance(targets, (list, tuple)):
            return False

        if len(targets) != 3:
            logger.error("Exactly three targets required")
            return False

        try:
            values = [
                float(entry),
                float(stop_loss),
                *[float(tp) for tp in targets]
            ]

            if not all(
                math.isfinite(value) and value > 0
                for value in values
            ):
                return False

        except (TypeError, ValueError, OverflowError):
            return False

        entry_value = float(entry)
        stop_value = float(stop_loss)
        target_values = [float(tp) for tp in targets]

        if direction == "LONG":

            if not stop_value < entry_value:
                return False

            if not (
                entry_value < target_values[0]
                < target_values[1]
                < target_values[2]
            ):
                logger.error("LONG targets must be strictly ascending")
                return False

            direction_text = "🟢 خرید (لانگ)"

        else:

            if not stop_value > entry_value:
                return False

            if not (
                entry_value > target_values[0]
                > target_values[1]
                > target_values[2]
            ):
                logger.error("SHORT targets must be strictly descending")
                return False

            direction_text = "🔴 فروش (شورت)"

        reasons = signal.get("reasons", [])

        if isinstance(reasons, (list, tuple)):
            reasons_text = "\n".join(
                f"• {str(reason)[:200]}"
                for reason in reasons[:10]
            )
        else:
            reasons_text = str(reasons)[:1000]

        if not reasons_text.strip():
            reasons_text = "دلیل تکمیلی برای تحلیل ثبت نشده است."

        market = signal.get("market", "نامشخص")
        market_name = self._format_market(market)

        market_context = signal.get("market_context", {})

        if not isinstance(market_context, dict):
            market_context = {}

        source = self._format_source(
            market,
            market_context.get("data_source")
        )

        quality = self._format_score(
            signal.get("quality_score")
        )

        # Show the evidence behind the decision, not just its final side.
        trend_labels = {
            "BULLISH": "صعودی",
            "BEARISH": "نزولی",
            "NEUTRAL": "خنثی",
            "INSUFFICIENT_DATA": "داده ناکافی",
            "ERROR": "خطای تحلیل",
        }
        signal_timeframe = str(
            market_context.get("timeframe", signal.get("timeframe", ""))
        ).strip().lower()
        timeframe_labels = {
            "4h": "۴ ساعته",
            "1h": "۱ ساعته",
            "15m": "۱۵ دقیقه‌ای",
        }
        signal_timeframe_label = timeframe_labels.get(
            signal_timeframe, "نامشخص"
        )
        entry_timeframe_label = timeframe_labels.get(
            str(market_context.get("entry_timeframe", "")).strip().lower(),
            "ورودی",
        )
        timeframe_lines = []

        for key, label in (
            ("four_hour_trend", "۴ ساعته"),
            ("one_hour_trend", "۱ ساعته"),
            ("entry_timeframe_trend", entry_timeframe_label),
        ):
            value = str(market_context.get(key, "")).strip().upper()
            if value in trend_labels:
                timeframe_lines.append(
                    f"• {label}: {trend_labels[value]}"
                )

        position = str(
            market_context.get("price_position", "")
        ).strip().upper()
        position_labels = {
            "ABOVE_EMA20": "بالای EMA20",
            "BELOW_EMA20": "پایین EMA20",
            "AT_EMA20": "روی EMA20",
        }
        if position in position_labels:
            timeframe_lines.append(
                f"• موقعیت قیمت: {position_labels[position]}"
            )

        long_votes = market_context.get("long_votes")
        short_votes = market_context.get("short_votes")
        if (
            isinstance(long_votes, int)
            and not isinstance(long_votes, bool)
            and isinstance(short_votes, int)
            and not isinstance(short_votes, bool)
            and long_votes >= 0
            and short_votes >= 0
        ):
            timeframe_lines.append(
                f"• آرای راهبردها: لانگ {long_votes} | شورت {short_votes}"
            )

        data_age = market_context.get("data_age_minutes")
        if (
            isinstance(data_age, (int, float))
            and not isinstance(data_age, bool)
            and math.isfinite(float(data_age))
            and data_age >= 0
        ):
            timeframe_lines.append(
                f"• سن داده اصلی: {self._format_number(data_age)} دقیقه"
            )

        context_block = ""
        if timeframe_lines:
            context_block = (
                "━━━━━━━━━━━━━━━━━━\n"
                "🧭 شواهد چندتایم‌فریمی\n"
                "━━━━━━━━━━━━━━━━━━\n"
                + "\n".join(timeframe_lines)
                + "\n\n"
            )

        position_size = risk.get("position_size", {})
        if isinstance(position_size, dict):
            quantity = position_size.get("quantity")
            quantity_unit = position_size.get("quantity_unit")
            unit_label = (
                "واحد دارایی پایه" if quantity_unit == "BASE_ASSET"
                else "قرارداد" if quantity_unit == "CONTRACTS"
                else "واحد"
            )
            if (
                isinstance(quantity, (int, float))
                and not isinstance(quantity, bool)
                and math.isfinite(float(quantity))
                and quantity > 0
            ):
                size_text = f"{self._format_number(quantity)} {unit_label}"
            else:
                size_text = "محاسبه نشده"
        else:
            size_text = "در رکوردهای قدیمی ثبت نشده"

        message = (
            "💎 فندق آلتیمیت AI پرو\n"
            "━━━━━━━━━━━━━━━━━━\n\n"
            f"📊 بازار: {market_name}\n"
            f"📡 منبع قیمت: {source}\n"
            f"📌 جهت تحلیل: {direction_text}\n"
            f"🕯 تایم‌فریم سیگنال: {signal_timeframe_label}\n"
            f"⭐ امتیاز کیفیت تحلیل: {quality}\n\n"
            f"{context_block}"
            "━━━━━━━━━━━━━━━━━━\n"
            "📍 سطوح معامله آزمایشی\n"
            "━━━━━━━━━━━━━━━━━━\n\n"
            f"🟢 نقطه ورود: {self._format_number(entry)}\n"
            f"🛑 حد ضرر: {self._format_number(stop_loss)}\n\n"
            f"🎯 حد سود اول: {self._format_number(targets[0])}\n"
            f"🎯 حد سود دوم: {self._format_number(targets[1])}\n"
            f"🎯 حد سود سوم: {self._format_number(targets[2])}\n"
            f"📦 حجم شبیه‌سازی‌شده: {size_text}\n\n"
            "━━━━━━━━━━━━━━━━━━\n"
            "🧠 دلایل تحلیل\n"
            "━━━━━━━━━━━━━━━━━━\n\n"
            f"{reasons_text}\n\n"
            "━━━━━━━━━━━━━━━━━━\n"
            "⚠️ فقط تحلیل و شبیه‌سازی آموزشی\n"
            "نوع اجرا: شبیه‌سازی آزمایشی\n"
            "هیچ سفارش واقعی در بازار ثبت نمی‌شود.\n"
            "امتیاز کیفیت، احتمال موفقیت نیست.\n"
            "این پیام توصیه قطعی معاملاتی نیست."
        )

        if (
            market == "BTC/USD"
            and direction == "SHORT"
            and "SPOT" in str(market_context.get("data_source", "")).upper()
        ):
            message = message.replace(
                "امتیاز کیفیت، احتمال موفقیت نیست.",
                "⚠️ بیت‌کوین از بازار نقدی دریافت شده؛ SHORT فقط شبیه‌سازی است و اجرای مستقیم آن در بازار نقدی عادی ممکن نیست.\n"
                "امتیاز کیفیت، احتمال موفقیت نیست.",
            )

        return self.send_message(message)

    def send_status(self, message):
        return self.send_message(
            "💎 فندق آلتیمیت AI پرو\n\n"
            f"{message}"
        )

    def close(self):
        self.session.close()
