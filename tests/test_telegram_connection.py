
import os
import unittest
from unittest.mock import Mock, patch

import requests

from telegram_bot import TelegramBot


class TelegramConnectionTests(unittest.TestCase):

    ENV = {
        "BOT_TOKEN": "test-token",
        "CHAT_ID": "test-chat",
    }

    @patch.dict(os.environ, {}, clear=True)
    def test_missing_token_raises_error(self):
        with self.assertRaises(ValueError):
            TelegramBot()

    @patch.dict(
        os.environ,
        {"BOT_TOKEN": "test-token"},
        clear=True,
    )
    def test_missing_chat_id_raises_error(self):
        with self.assertRaises(ValueError):
            TelegramBot()

    @patch.dict(os.environ, ENV, clear=True)
    def test_session_is_created(self):
        bot = TelegramBot()
        self.assertIsNotNone(bot.session)
        bot.close()

    @patch.dict(os.environ, ENV, clear=True)
    def test_successful_message_delivery(self):
        bot = TelegramBot()

        response = Mock()
        response.raise_for_status.return_value = None
        response.json.return_value = {"ok": True}

        bot.session.post = Mock(return_value=response)

        result = bot.send_message("Connection test")

        self.assertTrue(result)
        bot.session.post.assert_called_once()
        bot.close()

    @patch.dict(os.environ, ENV, clear=True)
    def test_chunked_message_stops_after_first_failed_chunk(self):
        bot = TelegramBot()

        response = Mock()
        response.raise_for_status.return_value = None
        response.json.return_value = {"ok": False}
        bot.session.post = Mock(return_value=response)

        result = bot.send_message("x" * 8001)

        self.assertFalse(result)
        bot.session.post.assert_called_once()
        bot.close()

    @patch.dict(os.environ, ENV, clear=True)
    def test_api_rejection_returns_false(self):
        bot = TelegramBot()

        response = Mock()
        response.raise_for_status.return_value = None
        response.json.return_value = {"ok": False}

        bot.session.post = Mock(return_value=response)

        self.assertFalse(bot.send_message("Connection test"))
        bot.close()

    @patch.dict(os.environ, ENV, clear=True)
    def test_malformed_api_response_shapes_return_false(self):
        for malformed_result in (None, [], "not-an-object", 42):
            with self.subTest(result=malformed_result):
                bot = TelegramBot()
                response = Mock()
                response.raise_for_status.return_value = None
                response.json.return_value = malformed_result
                bot.session.post = Mock(return_value=response)

                self.assertFalse(
                    bot.send_message("Connection test")
                )
                bot.close()

    @patch.dict(os.environ, ENV, clear=True)
    def test_empty_message_is_rejected(self):
        bot = TelegramBot()

        bot.session.post = Mock()

        self.assertFalse(bot.send_message(""))
        bot.session.post.assert_not_called()

        bot.close()

    @patch.dict(os.environ, ENV, clear=True)
    def test_timeout_returns_false(self):
        bot = TelegramBot()

        bot.session.post = Mock(
            side_effect=requests.exceptions.Timeout(
                "Connection timed out"
            )
        )

        self.assertFalse(
            bot.send_message("Connection test")
        )

        bot.close()

    @patch.dict(os.environ, ENV, clear=True)
    def test_invalid_json_returns_false(self):
        bot = TelegramBot()

        response = Mock()
        response.raise_for_status.return_value = None
        response.json.side_effect = ValueError(
            "Invalid JSON response"
        )

        bot.session.post = Mock(return_value=response)

        self.assertFalse(
            bot.send_message("Connection test")
        )

        bot.close()


if __name__ == "__main__":
    unittest.main()
