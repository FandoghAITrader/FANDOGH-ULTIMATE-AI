import os
import tempfile
import unittest

from ultimate_ai import UltimateAI


class BacktestTelegramIsolationTests(unittest.TestCase):
    def test_analysis_engine_can_run_without_telegram_credentials(self):
        previous_token = os.environ.pop("BOT_TOKEN", None)
        previous_chat = os.environ.pop("CHAT_ID", None)
        try:
            with tempfile.TemporaryDirectory() as directory:
                ai = UltimateAI(
                    performance_filename=os.path.join(directory, "performance.json"),
                    telegram_enabled=False,
                )
                self.assertIsNone(ai.telegram)
                ai.deliver_pending_notifications()
                ai.performance.save()
        finally:
            if previous_token is not None:
                os.environ["BOT_TOKEN"] = previous_token
            if previous_chat is not None:
                os.environ["CHAT_ID"] = previous_chat


if __name__ == "__main__":
    unittest.main()
