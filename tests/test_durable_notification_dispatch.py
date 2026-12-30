import json
import os
import tempfile
import unittest
from unittest.mock import Mock, patch

import durable_notification_dispatch as dispatch


class DurableNotificationDispatchTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.previous_cwd = os.getcwd()
        os.chdir(self.temp.name)
        with open("report_state.json", "w", encoding="utf-8") as handle:
            json.dump({}, handle)

    def tearDown(self):
        os.chdir(self.previous_cwd)
        self.temp.cleanup()

    def _run_main(self, publish_side_effect=None):
        order = []
        engine = Mock()
        engine._startup_recovered_notifications = False
        telegram = Mock()

        with (
            patch.object(dispatch, "PerformanceEngine", return_value=engine),
            patch.object(dispatch, "TelegramBot", return_value=telegram),
            patch.object(dispatch, "load_report_state", return_value={}),
            patch.object(dispatch, "claim_deferred_status_notifications", return_value=0),
            patch.object(dispatch, "save_report_state"),
            patch.object(
                dispatch,
                "publish_encrypted_state",
                side_effect=publish_side_effect or (lambda _message: order.append("publish")),
            ),
            patch.object(
                dispatch.UltimateAI,
                "claim_pending_notifications",
                return_value={"signals": 1, "events": 0},
            ),
            patch.object(
                dispatch.UltimateAI,
                "deliver_claimed_notifications",
                side_effect=lambda: order.append("send"),
            ),
            patch.object(
                dispatch,
                "deliver_claimed_status_notifications",
                return_value={"sent": 0, "unknown": 0},
            ),
        ):
            dispatch.main()

        return order, engine, telegram

    def test_remote_claim_checkpoint_happens_before_any_send(self):
        order, engine, telegram = self._run_main()
        self.assertEqual(order, ["publish", "send", "publish"])
        engine.save.assert_called_once()
        telegram.close.assert_called_once()

    def test_pre_send_checkpoint_failure_blocks_telegram_delivery(self):
        def fail_publish(_message):
            raise OSError("state branch push failed")

        with self.assertRaises(OSError):
            self._run_main(publish_side_effect=fail_publish)

    def test_no_pending_notifications_does_not_send_or_publish(self):
        order = []
        engine = Mock()
        engine._startup_recovered_notifications = False
        telegram = Mock()
        with (
            patch.object(dispatch, "PerformanceEngine", return_value=engine),
            patch.object(dispatch, "TelegramBot", return_value=telegram),
            patch.object(dispatch, "load_report_state", return_value={}),
            patch.object(dispatch, "claim_deferred_status_notifications", return_value=0),
            patch.object(dispatch, "save_report_state"),
            patch.object(dispatch, "publish_encrypted_state", side_effect=lambda msg: order.append("publish")),
            patch.object(dispatch.UltimateAI, "claim_pending_notifications", return_value={"signals": 0, "events": 0}),
            patch.object(dispatch.UltimateAI, "deliver_claimed_notifications", side_effect=lambda: order.append("send")),
            patch.object(dispatch, "deliver_claimed_status_notifications", return_value={"sent": 0, "unknown": 0}),
        ):
            dispatch.main()
        self.assertEqual(order, [])
        telegram.close.assert_called_once()


if __name__ == "__main__":
    unittest.main(verbosity=2)
