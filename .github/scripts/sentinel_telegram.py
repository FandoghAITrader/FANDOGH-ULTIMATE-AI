"""Bounded, evidence-gated Telegram notifications for Sentinel X.

This module only reports workflow incidents. It has no exchange, order, repair,
workflow-dispatch, repository-write, or PAPER-state capabilities.
"""
from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.request
from urllib.parse import urlparse

from watchdog_supervisor import incident_fingerprint

TELEGRAM_API = "https://api.telegram.org"
REQUEST_TIMEOUT_SECONDS = 8
MAX_ATTEMPTS = 2
MAX_MESSAGE_LENGTH = 3500


def _valid_incident(incident, repository):
    if not isinstance(incident, dict):
        return False
    run_id = incident.get("run_id")
    if not isinstance(run_id, int) or isinstance(run_id, bool) or run_id <= 0:
        return False
    if incident.get("code") != "workflow_failed":
        return False
    evidence = incident.get("evidence_ref")
    if not isinstance(evidence, str):
        return False
    parsed = urlparse(evidence)
    expected_path = f"/{repository.strip('/')}/actions/runs/{run_id}"
    return (
        parsed.scheme == "https"
        and parsed.hostname == "github.com"
        and parsed.netloc == "github.com"
        and parsed.path.rstrip("/") == expected_path
        and not parsed.query
        and not parsed.fragment
        and not parsed.username
        and not parsed.password
    )


def format_incident_message(incident):
    component = " ".join(str(incident.get("component") or "unknown").split())[:140]
    severity = " ".join(str(incident.get("severity") or "high").split())[:24].upper()
    detail = " ".join(str(incident.get("detail") or "Workflow failed").split())[:700]
    evidence = str(incident.get("evidence_ref") or "")
    message = (
        "🚨 FANDOGH SENTINEL X — هشدار حادثه\n"
        f"بخش: {component}\n"
        f"شدت: {severity}\n"
        f"شناسه اجرا: {incident.get('run_id')}\n"
        f"شرح: {detail}\n"
        f"مدرک: {evidence}\n"
        "وضعیت: گزارش نظارتی؛ بدون تعمیر خودکار یا معامله واقعی."
    )
    return message[:MAX_MESSAGE_LENGTH]


def send_telegram_alert(token, chat_id, message):
    """Send one alert with a strict timeout and at most one retry."""
    if not token or not chat_id or not isinstance(message, str) or not message.strip():
        return False
    url = f"{TELEGRAM_API}/bot{token}/sendMessage"
    body = json.dumps({
        "chat_id": str(chat_id),
        "text": message[:MAX_MESSAGE_LENGTH],
        "disable_web_page_preview": True,
    }).encode("utf-8")
    request = urllib.request.Request(
        url,
        data=body,
        headers={"Content-Type": "application/json", "User-Agent": "FANDOGH-SENTINEL-X"},
        method="POST",
    )
    for attempt in range(MAX_ATTEMPTS):
        try:
            with urllib.request.urlopen(request, timeout=REQUEST_TIMEOUT_SECONDS) as response:
                payload = json.loads(response.read().decode("utf-8"))
            return isinstance(payload, dict) and payload.get("ok") is True
        except urllib.error.HTTPError as error:
            # Never log exception text: the request URL contains the bot token.
            retryable = error.code == 429 or error.code >= 500
            if not retryable or attempt + 1 >= MAX_ATTEMPTS:
                return False
        except (urllib.error.URLError, TimeoutError, OSError, ValueError):
            if attempt + 1 >= MAX_ATTEMPTS:
                return False
        if attempt + 1 < MAX_ATTEMPTS:
            time.sleep(0.5)
    return False


def deliver_incidents(incidents, repository, already_sent=None, token=None, chat_id=None,
                      sender=send_telegram_alert, enabled=True):
    """Deliver new verified incidents and return durable dedupe state.

    Only confirmed Telegram success is added to delivered_fingerprints. Failed
    sends remain eligible for a later bounded attempt; no infinite retry loop.
    """
    if not enabled:
        previous = list(dict.fromkeys(
            value for value in (already_sent or [])
            if isinstance(value, str) and len(value) == 20
        ))
        return {
            "status": "disabled_non_operational_event",
            "sent_count": 0,
            "duplicate_count": 0,
            "failed_count": 0,
            "rejected_count": 0,
            "delivered_fingerprints": previous,
            "attempted_fingerprints": [],
        }
    token = token if token is not None else os.getenv("BOT_TOKEN")
    chat_id = chat_id if chat_id is not None else os.getenv("CHAT_ID")
    previous = list(dict.fromkeys(
        value for value in (already_sent or [])
        if isinstance(value, str) and len(value) == 20
    ))
    known = set(previous)
    newly_delivered = []
    attempted = []
    rejected = 0
    duplicates = 0
    failures = 0

    if not token or not chat_id:
        return {
            "status": "disabled_missing_credentials",
            "sent_count": 0,
            "duplicate_count": 0,
            "failed_count": 0,
            "rejected_count": 0,
            "delivered_fingerprints": previous,
            "attempted_fingerprints": [],
        }

    for incident in incidents or []:
        if not _valid_incident(incident, repository):
            rejected += 1
            continue
        fingerprint = incident_fingerprint(incident)
        if fingerprint in known:
            duplicates += 1
            continue
        attempted.append(fingerprint)
        try:
            delivered = sender(token, chat_id, format_incident_message(incident))
        except Exception:
            # Sender implementations are isolated; exception text may contain secrets.
            delivered = False
        if delivered is True:
            known.add(fingerprint)
            newly_delivered.append(fingerprint)
        else:
            failures += 1

    combined = (previous + newly_delivered)[-1000:]
    if failures:
        status = "partial_failure" if newly_delivered else "delivery_failed"
    elif newly_delivered:
        status = "sent"
    elif duplicates:
        status = "deduplicated"
    elif rejected:
        status = "rejected_unverified_incidents"
    else:
        status = "no_new_incidents"

    return {
        "status": status,
        "sent_count": len(newly_delivered),
        "duplicate_count": duplicates,
        "failed_count": failures,
        "rejected_count": rejected,
        "delivered_fingerprints": combined,
        "attempted_fingerprints": attempted,
    }
