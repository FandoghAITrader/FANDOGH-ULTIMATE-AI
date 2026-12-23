
import logging
import os
import unittest
from unittest.mock import Mock, patch

from telegram_bot import TelegramBot


class TelegramSecurityTests(unittest.TestCase):

    @patch.dict(
        os.environ,
        {
            "BOT_TOKEN": "SECRET_TEST_TOKEN_123",
            "CHAT_ID": "SECRET_TEST_CHAT",
        },
        clear=True,
    )
    def test_token_is_not_logged_on_success(self):
        bot = TelegramBot()

        response = Mock()
        response.raise_for_status.return_value = None
        response.json.return_value = {"ok": True}

        bot.session.post = Mock(return_value=response)

        with self.assertLogs(
            "FANDOGH_TELEGRAM",
            level=logging.ERROR,
        ) as captured:
            result = bot.send_message("Safe test message")

        self.assertTrue(result)
        self.assertNotIn(
            "SECRET_TEST_TOKEN_123",
            "\n".join(captured.output),
        )

        bot.close()

    @patch.dict(
        os.environ,
        {
            "BOT_TOKEN": "SECRET_TEST_TOKEN_123",
            "CHAT_ID": "SECRET_TEST_CHAT",
        },
        clear=True,
    )
    def test_token_is_not_logged_on_network_error(self):
        bot = TelegramBot()

        import requests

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

        self.assertNotIn(
            "SECRET_TEST_TOKEN_123",
            logs,
        )

        self.assertNotIn(
            "SECRET_TEST_CHAT",
            logs,
        )

        bot.close()

    @patch.dict(
        os.environ,
        {
            "BOT_TOKEN": "SECRET_TEST_TOKEN_123",
            "CHAT_ID": "SECRET_TEST_CHAT",
        },
        clear=True,
    )
    def test_token_is_not_in_message_text(self):
        bot = TelegramBot()

        message = "Safe test message"

        bot.session.post = Mock(
            return_value=Mock(
                raise_for_status=Mock(),
                json=Mock(return_value={"ok": True}),
            )
        )

        bot.send_message(message)

        sent_payload = bot.session.post.call_args.kwargs["json"]

        self.assertEqual(sent_payload["text"], message)
        self.assertNotIn(
            "SECRET_TEST_TOKEN_123",
            sent_payload["text"],
        )

        bot.close()


if __name__ == "__main__":
    unittest.main()
