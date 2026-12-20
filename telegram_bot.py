
import os
import logging
import requests

logging.basicConfig(level=logging.INFO)

TELEGRAM_API = "https://api.telegram.org"


class TelegramBot:

    def __init__(self):

        self.token = os.getenv("BOT_TOKEN")
        self.chat_id = os.getenv("CHAT_ID")

        if not self.token:
            raise ValueError("BOT_TOKEN is missing")

        if not self.chat_id:
            raise ValueError("CHAT_ID is missing")

        self.session = requests.Session()
        self.session.headers.update({
            "Content-Type": "application/json"
        })

    def send_message(self, message):

        if not isinstance(message, str) or not message.strip():
            raise ValueError("Message cannot be empty")

        url = (
            f"{TELEGRAM_API}/bot"
            f"{self.token}/sendMessage"
        )

        response = self.session.post(
            url,
            json={
                "chat_id": self.chat_id,
                "text": message,
                "disable_web_page_preview": True
            },
            timeout=20
        )

        response.raise_for_status()

        result = response.json()

        if not result.get("ok"):
            raise RuntimeError("Telegram delivery failed")

        logging.info("Telegram message sent successfully")

        return result

    def send_signal(self, report):

        from signal_engine import SignalEngine

        message = SignalEngine.format_telegram(report)

        return self.send_message(message)

    def send_status(self, text):

        return self.send_message(
            f"💎 FANDOGH ULTIMATE AI\n\n{text}"
        )
