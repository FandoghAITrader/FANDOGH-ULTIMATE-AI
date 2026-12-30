import json
import os
import sys
import unittest
from unittest.mock import Mock, patch
from urllib.error import HTTPError

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".github", "scripts"))
from sentinel_telegram import deliver_incidents, send_telegram_alert
from watchdog_supervisor import incident_fingerprint


REPOSITORY = "FandoghAITrader/FANDOGH-ULTIMATE-AI"


def incident(run_id=123):
    return {
        "component": "FANDOGH PAPER Schedule Watchdog",
        "severity": "high",
        "code": "workflow_failed",
        "detail": "latest qualifying run failed",
        "run_id": run_id,
        "evidence_ref": (
            f"https://github.com/{REPOSITORY}/actions/runs/{run_id}"
        ),
    }


class SentinelTelegramDeliveryTests(unittest.TestCase):
    def test_new_verified_incident_is_sent_and_persisted(self):
        item = incident()
        sender = Mock(return_value=True)
        result = deliver_incidents(
            [item], REPOSITORY, already_sent=[], token="test-token",
            chat_id="test-chat", sender=sender,
        )
        self.assertEqual(result["status"], "sent")
        self.assertEqual(result["sent_count"], 1)
        self.assertEqual(result["delivered_fingerprints"], [incident_fingerprint(item)])
        sender.assert_called_once()
        self.assertIn("FANDOGH SENTINEL X", sender.call_args.args[2])
        self.assertIn(item["evidence_ref"], sender.call_args.args[2])

    def test_same_incident_is_suppressed_across_runs(self):
        item = incident()
        fingerprint = incident_fingerprint(item)
        sender = Mock(return_value=True)
        result = deliver_incidents(
            [item], REPOSITORY, already_sent=[fingerprint],
            token="test-token", chat_id="test-chat", sender=sender,
        )
        self.assertEqual(result["status"], "deduplicated")
        self.assertEqual(result["duplicate_count"], 1)
        sender.assert_not_called()

    def test_unverified_or_mismatched_evidence_is_never_sent(self):
        bad = incident()
        bad["evidence_ref"] = "https://evil.example/actions/runs/123"
        query_tampered = incident(124)
        query_tampered["evidence_ref"] += "?redirect=https://evil.example"
        sender = Mock(return_value=True)
        result = deliver_incidents(
            [bad, query_tampered], REPOSITORY, token="test-token", chat_id="test-chat",
            sender=sender,
        )
        self.assertEqual(result["status"], "rejected_unverified_incidents")
        self.assertEqual(result["rejected_count"], 2)
        sender.assert_not_called()

    def test_missing_credentials_disables_notifications_without_attempt(self):
        sender = Mock(return_value=True)
        result = deliver_incidents(
            [incident()], REPOSITORY, token="", chat_id="test-chat", sender=sender,
        )
        self.assertEqual(result["status"], "disabled_missing_credentials")
        sender.assert_not_called()

    def test_pull_request_context_never_sends_live_alerts(self):
        sender = Mock(return_value=True)
        result = deliver_incidents(
            [incident()], REPOSITORY, token="test-token", chat_id="test-chat",
            sender=sender, enabled=False,
        )
        self.assertEqual(result["status"], "disabled_non_operational_event")
        sender.assert_not_called()

    def test_failed_delivery_is_not_marked_as_delivered(self):
        item = incident()
        sender = Mock(return_value=False)
        result = deliver_incidents(
            [item], REPOSITORY, token="test-token", chat_id="test-chat",
            sender=sender,
        )
        self.assertEqual(result["status"], "delivery_failed")
        self.assertEqual(result["failed_count"], 1)
        self.assertEqual(result["delivered_fingerprints"], [])
        sender.assert_called_once()

    def test_invalid_run_id_and_non_failure_code_are_rejected(self):
        invalid_id = incident()
        invalid_id["run_id"] = True
        invalid_code = incident(124)
        invalid_code["code"] = "workflow_cancelled"
        sender = Mock(return_value=True)
        result = deliver_incidents(
            [invalid_id, invalid_code], REPOSITORY,
            token="test-token", chat_id="test-chat", sender=sender,
        )
        self.assertEqual(result["rejected_count"], 2)
        sender.assert_not_called()

    @patch("sentinel_telegram.time.sleep")
    @patch("sentinel_telegram.urllib.request.urlopen")
    def test_sender_retries_transient_server_error_once(self, urlopen, sleep):
        response = Mock()
        response.__enter__ = Mock(return_value=response)
        response.__exit__ = Mock(return_value=False)
        response.read.return_value = json.dumps({"ok": True}).encode()
        urlopen.side_effect = [
            HTTPError("https://api.telegram.org/botSECRET/sendMessage", 500, "server error", {}, None),
            response,
        ]
        self.assertTrue(send_telegram_alert("SECRET", "chat", "test alert"))
        self.assertEqual(urlopen.call_count, 2)
        sleep.assert_called_once_with(0.5)

    @patch("sentinel_telegram.urllib.request.urlopen")
    def test_sender_does_not_retry_permanent_client_error(self, urlopen):
        urlopen.side_effect = HTTPError(
            "https://api.telegram.org/botSECRET/sendMessage", 400,
            "bad request", {}, None,
        )
        self.assertFalse(send_telegram_alert("SECRET", "chat", "test alert"))
        self.assertEqual(urlopen.call_count, 1)


if __name__ == "__main__":
    unittest.main()
