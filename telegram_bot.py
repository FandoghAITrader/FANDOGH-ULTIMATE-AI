
import os
import logging
import requests

logger = logging.getLogger("FANDOGH_TELEGRAM")

MAX_MESSAGE_LENGTH = 4000
TIMEOUT = 20


class TelegramBot:

    def __init__(self):

        self.token = os.getenv("BOT_TOKEN")
        self.chat_id = os.getenv("CHAT_ID")

        if not self.token:
            raise ValueError("BOT_TOKEN is missing")

        if not self.chat_id:
            raise ValueError("CHAT_ID is missing")

        self.api_url = (
            f"https://api.telegram.org/bot{self.token}"
        )

        self.session = requests.Session()

    def _split_message(self, message):

        message = str(message)
        chunks = []

        while len(message) > MAX_MESSAGE_LENGTH:

            split_at = message.rfind(
                "\n", 0, MAX_MESSAGE_LENGTH
            )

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
        all_sent = True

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

                if not result.get("ok"):
                    logger.error(
                        "Telegram API rejected message"
                    )
                    all_sent = False

            except (
                requests.RequestException,
                ValueError
            ):

                logger.exception(
                    "Telegram message delivery failed"
                )

                all_sent = False

        return all_sent

    @staticmethod
    def _format_number(value):

        try:
            return f"{float(value):,.4f}"
        except (TypeError, ValueError, OverflowError):
            return "N/A"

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

        values = [entry, stop_loss, *targets]

        for value in values:

            try:
                number = float(value)

                if not __import__("math").isfinite(number) or number <= 0:
                    return False

            except (TypeError, ValueError, OverflowError):
                return False

        if direction == "LONG":

            if not float(stop_loss) < float(entry):
                return False

            if not all(
                float(tp) > float(entry)
                for tp in targets
            ):
                return False

        else:

            if not float(stop_loss) > float(entry):
                return False

            if not all(
                0 < float(tp) < float(entry)
                for tp in targets
            ):
                return False

        reasons = signal.get("reasons", [])

        if isinstance(reasons, (list, tuple)):
            reasons_text = "\n".join(
                f"• {str(reason)[:200]}"
                for reason in reasons[:10]
            )
        else:
            reasons_text = str(reasons)[:1000]

        if not reasons_text:
            reasons_text = "No additional reasons provided"

        quality = signal.get("quality_score", "N/A")

        message = (
            "💎 FANDOGH ULTIMATE AI\n"
            "━━━━━━━━━━━━━━━━━━\n\n"

            f"📊 MARKET: {signal.get('market', 'N/A')}\n"
            f"📌 DIRECTION: {direction}\n"
            f"⭐ QUALITY SCORE: {quality}\n\n"

            "━━━━━━━━━━━━━━━━━━\n"
            "📍 PAPER TRADE LEVELS\n"
            "━━━━━━━━━━━━━━━━━━\n\n"

            f"🟢 ENTRY: {self._format_number(entry)}\n"
            f"🔴 STOP LOSS: {self._format_number(stop_loss)}\n\n"

            f"🎯 TP1: {self._format_number(targets[0])}\n"
            f"🎯 TP2: {self._format_number(targets[1])}\n"
            f"🎯 TP3: {self._format_number(targets[2])}\n\n"

            "━━━━━━━━━━━━━━━━━━\n"
            "🧠 ANALYSIS REASONS\n"
            "━━━━━━━━━━━━━━━━━━\n\n"

            f"{reasons_text}\n\n"

            "━━━━━━━━━━━━━━━━━━\n"
            "⚠️ PAPER ANALYSIS ONLY\n"
            "No real orders are executed.\n"
            "Educational simulation, not a trade recommendation."
        )

        return self.send_message(message)

    def send_status(self, message):

        return self.send_message(
            "💎 FANDOGH ULTIMATE AI\n\n"
            f"{message}"
        )

    def close(self):

        self.session.close()
