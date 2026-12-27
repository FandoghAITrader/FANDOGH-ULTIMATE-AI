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
            return False
        if (
            risk.get("mode") != "PAPER_ONLY"
            or risk.get("educational_only") is not True
            or risk.get("direction") != direction
        ):
            logger.error("Only validated PAPER_ONLY signals are allowed")
            return False

        targets = risk.get("take_profits")
        if not isinstance(targets, (list, tuple)) or len(targets) != 3:
            return False
        try:
            values = [float(risk.get("entry")), float(risk.get("stop_loss"))]
            values.extend(float(value) for value in targets)
            if not all(math.isfinite(value) and value > 0 for value in values):
                return False
        except (TypeError, ValueError, OverflowError):
            return False

        entry, stop_loss, *target_values = values
        if direction == "LONG":
            if not stop_loss < entry < target_values[0] < target_values[1] < target_values[2]:
                return False
        elif not stop_loss > entry > target_values[0] > target_values[1] > target_values[2] > 0:
            return False

        market = str(signal.get("market", "UNKNOWN")).upper()
        context = signal.get("market_context", {})
        if not isinstance(context, dict):
            context = {}
        source = str(context.get("data_source") or "").upper()
        if market in ("BTC/USD", "BTC/USDT"):
            symbol = "BTC-SWAP-USDT" if ("PERPETUAL" in source or "SWAP" in source) else "BTC/USDT"
        elif market in ("XAU/USD", "XAUUSD"):
            symbol = "XAU-SWAP-USDT" if ("PERPETUAL" in source or "SWAP" in source) else "XAU/USD"
        else:
            symbol = market

        timeframe = str(signal.get("timeframe") or context.get("timeframe") or "").strip().upper()
        if timeframe not in ("1H", "4H", "15M"):
            return False

        message = (
            f"{symbol} | {timeframe} | {direction}\n"
            f"ورود: {self._format_number(entry)}\n"
            f"حد ضرر: {self._format_number(stop_loss)}\n"
            f"TP1: {self._format_number(target_values[0])}\n"
            f"TP2: {self._format_number(target_values[1])}\n"
            f"TP3: {self._format_number(target_values[2])}"
        )
        return self.send_message(message)

    def send_status(self, message):
        if not isinstance(message, str) or not message.strip():
            return False

        # Historical performance dumps are forbidden on the recurring live-status
        # channel. Monthly summaries use send_message from their dedicated workflow.
        forbidden_markers = (
            "📈 مجموع عملکرد ناخالص",
            "📉 میانگین عملکرد ناخالص",
            "🧾 جزئیات آخرین معاملات بسته‌شده",
            "📚 خلاصه عملکرد معاملات آزمایشی",
            "📋 گزارش جامع دوره‌ای",
        )
        if any(marker in message for marker in forbidden_markers):
            logger.error(
                "Blocked historical performance content from live Telegram status channel."
            )
            return False

        return self.send_message(
            "💎 فندق آلتیمیت AI پرو\n\n"
            f"{message}"
        )

    def close(self):
        self.session.close()
