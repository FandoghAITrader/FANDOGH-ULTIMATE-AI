
import logging
import os
import unittest
from unittest.mock import Mock, patch

import requests

from telegram_bot import TelegramBot


class TelegramSecurityTests(unittest.TestCase):

    ENV = {
        "BOT_TOKEN": "SECRET_TEST_TOKEN_123",
        "CHAT_ID": "SECRET_TEST_CHAT",
    }

    @patch.dict(os.environ, ENV, clear=True)
    def test_token_is_not_logged_on_success(self):
        bot = TelegramBot()

        response = Mock()
        response.raise_for_status.return_value = None
        response.json.return_value = {"ok": True}

        bot.session.post = Mock(return_value=response)

        with self.assertNoLogs(
            "FANDOGH_TELEGRAM",
            level=logging.ERROR,
        ):
            result = bot.send_message("Safe test message")

        self.assertTrue(result)
        bot.close()

    @patch.dict(os.environ, ENV, clear=True)
    def test_token_is_not_logged_on_network_error(self):
        bot = TelegramBot()

        bot.session.post = Mock(
            side_effect=requests.exceptions.Timeout(
                "Test timeout"
            )
        )

        with self.assertLogs(
            "FANDOGH_TELEGRAM",
            level=logging.ERROR,
        ) as captured:
            result = bot.send_message("Safe test message")

        self.assertFalse(result)

        logs = "\n".join(captured.output)

        self.assertNotIn("SECRET_TEST_TOKEN_123", logs)
        self.assertNotIn("SECRET_TEST_CHAT", logs)

        bot.close()

    @patch.dict(os.environ, ENV, clear=True)
    def test_token_and_api_url_are_not_logged_from_request_exception(self):
        bot = TelegramBot()
        secret_url = f"{bot.api_url}/sendMessage"
        bot.session.post = Mock(
            side_effect=requests.exceptions.ConnectionError(
                f"Request failed for {secret_url}"
            )
        )

        with self.assertLogs(
            "FANDOGH_TELEGRAM",
            level=logging.ERROR,
        ) as captured:
            result = bot.send_message("Safe test message")

        self.assertFalse(result)
        logs = " ".join(captured.output)
        self.assertNotIn(self.ENV["BOT_TOKEN"], logs)
        self.assertNotIn(secret_url, logs)
        self.assertIn("ConnectionError", logs)
        bot.close()

    @patch.dict(os.environ, ENV, clear=True)
    def test_token_is_not_in_message_text(self):
        bot = TelegramBot()

        message = "Safe test message"

        response = Mock()
        response.raise_for_status.return_value = None
        response.json.return_value = {"ok": True}

        bot.session.post = Mock(return_value=response)

        result = bot.send_message(message)

        self.assertTrue(result)

        sent_payload = bot.session.post.call_args.kwargs["json"]

        self.assertEqual(sent_payload["text"], message)
        self.assertNotIn(
            "SECRET_TEST_TOKEN_123",
            sent_payload["text"],
        )

        bot.close()


if __name__ == "__main__":
    unittest.main()
