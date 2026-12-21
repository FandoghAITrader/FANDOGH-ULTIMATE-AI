
import os
import logging
import requests

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)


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

    def send_message(self, message):

        if not message:
            return False

        url = f"{self.api_url}/sendMessage"

        payload = {
            "chat_id": self.chat_id,
            "text": str(message),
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
                logger.error("Telegram rejected message")
                return False

            logger.info("Telegram message sent")
            return True

        except requests.RequestException as error:
            logger.error("Telegram error: %s", error)
            return False

    def send_signal(self, signal):

        if not isinstance(signal, dict):
            return False

        message = f"""
💎 FANDOGH ULTIMATE AI

📊 بازار: {signal.get('market', 'N/A')}

📍 سیگنال: {signal.get('signal', 'WAIT')}

💰 ورود: {signal.get('entry', 'N/A')}

🛑 حد ضرر: {signal.get('stop_loss', 'N/A')}

🎯 حد سود اول: {signal.get('tp1', 'N/A')}
🎯 حد سود دوم: {signal.get('tp2', 'N/A')}
🎯 حد سود سوم: {signal.get('tp3', 'N/A')}

🧠 استراتژی: {signal.get('strategy', 'N/A')}

📈 دلایل تحلیل:
{chr(10).join(signal.get('reasons', []))}

⚙️ وضعیت: PAPER TRADING
⚠️ آموزشی و آزمایشی
"""

        return self.send_message(message)

    def send_status(self, message):
        return self.send_message(
            f"💎 FANDOGH ULTIMATE AI\n\n{message}"
        )
