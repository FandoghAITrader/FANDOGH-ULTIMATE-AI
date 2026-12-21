
import os
import logging
import requests

logger = logging.getLogger("FANDOGH_TELEGRAM")

MAX_MESSAGE_LENGTH = 4000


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

        if not message:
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
                    timeout=20
                )

                response.raise_for_status()
                result = response.json()

                if not result.get("ok"):
                    logger.error(
                        "Telegram API rejected message"
                    )
                    all_sent = False

            except requests.RequestException:
                logger.exception(
                    "Telegram message delivery failed"
                )
                all_sent = False

        return all_sent

    def send_signal(self, signal):

        if not isinstance(signal, dict):
            return False

        message = (
            "💎 FANDOGH ULTIMATE AI PRO\n\n"
            f"📊 Market: {signal.get('market', 'N/A')}\n"
            f"📍 Educational classification: "
            f"{signal.get('signal', 'WAIT')}\n"
            f"🧠 Analysis: {signal.get('strategy', 'N/A')}\n\n"
            "📈 Analysis reasons:\n"
            f"{signal.get('reasons', 'Not provided')}\n\n"
            "📚 EDUCATIONAL PAPER ANALYSIS ONLY\n"
            "No real orders or trading instructions."
        )

        return self.send_message(message)

    def send_status(self, message):
        return self.send_message(
            f"💎 FANDOGH ULTIMATE AI PRO\n\n{message}"
        )

    def close(self):
        self.session.close()
