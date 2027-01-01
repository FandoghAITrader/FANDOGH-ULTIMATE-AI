"""FANDOGH SENTINEL X: deterministic supervisory policy and health aggregation.

This module is deliberately side-effect free. It evaluates evidence and emits
recommendations; it cannot edit source code, dispatch workflows, alter PAPER
state, access exchange order endpoints, or send notifications.
"""
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timedelta, timezone
from typing import Any, Iterable

HEALTH_STATES = {"healthy", "degraded", "failed", "unknown"}
SEVERITY_ORDER = {"critical": 4, "high": 3, "medium": 2, "low": 1, "info": 0}
SAFE_ARCHIVE_WORKFLOWS = {
    "Toobit Low-Timeframe Candle Archive",
    "Toobit Perpetual Order Book Archive",
}
PROTECTED_WORKFLOWS = {
    "FANDOGH ULTIMATE AI",
    "FANDOGH Best 1H and 4H PAPER Signals",
}
FORBIDDEN_ACTIONS = {
    "place_order", "cancel_order", "modify_order", "enable_live_trading",
    "ingest_spot_data", "release_quarantined_risk", "reopen_quarantined_trade",
    "force_push", "merge_without_checks",
}


def _parse_time(value: Any):
    if not value:
        return None
    if isinstance(value, datetime):
        stamp = value
    else:
        try:
            stamp = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        except (TypeError, ValueError):
            return None
    if stamp.tzinfo is None:
        stamp = stamp.replace(tzinfo=timezone.utc)
    return stamp.astimezone(timezone.utc)


def incident_fingerprint(incident: dict) -> str:
    """Stable identity for deduplicating the same subsystem/run incident."""
    identity = {
        "component": str(incident.get("component") or incident.get("kind") or "unknown"),
        "run_id": incident.get("run_id"),
        "code": str(incident.get("code") or incident.get("conclusion") or "unknown"),
    }
    raw = json.dumps(identity, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:20]


def evaluate_component(check: dict, now: datetime | None = None) -> dict:
    """Normalize one health check and apply explicit freshness/quality gates."""
    now = now or datetime.now(timezone.utc)
    name = str(check.get("name") or "unnamed")
    state = str(check.get("status") or "unknown").lower()
    if state not in HEALTH_STATES:
        state = "unknown"
    severity = str(check.get("severity") or "medium").lower()
    if severity not in SEVERITY_ORDER:
        severity = "medium"
    max_age = check.get("max_age_seconds")
    observed_at = _parse_time(check.get("observed_at"))
    age_seconds = None
    stale = False
    future_timestamp = False
    if observed_at is not None:
        raw_age = (now - observed_at).total_seconds()
        future_timestamp = raw_age < -60
        age_seconds = int(raw_age) if not future_timestamp else None
        if future_timestamp:
            stale = True
        elif isinstance(max_age, (int, float)) and max_age >= 0:
            stale = age_seconds > max_age
    elif max_age is not None:
        stale = True
    if stale and state == "healthy":
        state = "degraded"
    if state == "failed":
        severity = "critical" if severity in {"critical", "high"} else severity
    return {
        "name": name,
        "status": state,
        "severity": severity,
        "stale": stale,
        "future_timestamp": future_timestamp,
        "age_seconds": age_seconds,
        "detail": str(check.get("detail") or ""),
        "evidence_ref": str(check.get("evidence_ref") or ""),
    }


def aggregate_health(checks: Iterable[dict], now: datetime | None = None) -> dict:
    """Aggregate component states without allowing unknown to count as healthy."""
    normalized = [evaluate_component(item, now=now) for item in checks]
    counts = {state: sum(1 for item in normalized if item["status"] == state)
              for state in HEALTH_STATES}
    if not normalized or counts["unknown"] == len(normalized):
        overall = "unknown"
    elif counts["failed"]:
        overall = "failed"
    elif counts["degraded"] or counts["unknown"]:
        overall = "degraded"
    else:
        overall = "healthy"
    worst = max(
        normalized,
        key=lambda item: (
            {"failed": 4, "degraded": 3, "unknown": 2, "healthy": 1}[item["status"]],
            SEVERITY_ORDER[item["severity"]],
        ),
        default=None,
    )
    return {
        "overall": overall,
        "component_count": len(normalized),
        "counts": counts,
        "worst_component": worst["name"] if worst else None,
        "components": normalized,
        "healthy_means_all_checks_fresh": True,
    }


def remediation_decision(
    workflow_name: str,
    event: str,
    branch: str,
    conclusion: str,
    run_attempt: int | None,
    age_seconds: int | None,
    requested_action: str = "diagnose",
) -> dict:
    """Return a policy decision; never executes the proposed action."""
    action = str(requested_action or "diagnose").lower()
    if action in FORBIDDEN_ACTIONS:
        return {"decision": "blocked", "reason": "forbidden_action", "execute": False}
    if workflow_name in PROTECTED_WORKFLOWS:
        return {
            "decision": "diagnose_and_prepare_pr",
            "reason": "protected_paper_workflow",
            "execute": False,
        }
    if workflow_name in SAFE_ARCHIVE_WORKFLOWS:
        eligible = (
            event == "schedule"
            and branch == "main"
            and conclusion in {"failure", "timed_out"}
            and run_attempt == 1
            and isinstance(age_seconds, (int, float))
            and 0 <= age_seconds <= 900
            and action in {"diagnose", "retry_failed_jobs"}
        )
        return {
            "decision": "eligible_for_bounded_retry" if eligible else "diagnose_only",
            "reason": "allowlisted_read_only_archive" if eligible else "archive_retry_gate_not_met",
            "execute": False,
        }
    return {
        "decision": "diagnose_and_prepare_pr",
        "reason": "untrusted_or_unclassified_workflow",
        "execute": False,
    }


def build_supervisor_report(checks: Iterable[dict], incidents: Iterable[dict],
                            now: datetime | None = None) -> dict:
    """Build a compact, auditable Sentinel report from supplied evidence."""
    health = aggregate_health(checks, now=now)
    unique = {}
    for incident in incidents or []:
        if not isinstance(incident, dict):
            continue
        key = incident_fingerprint(incident)
        unique[key] = {
            "fingerprint": key,
            "component": str(incident.get("component") or incident.get("kind") or "unknown"),
            "severity": str(incident.get("severity") or "medium").lower(),
            "detail": str(incident.get("detail") or ""),
            "run_id": incident.get("run_id"),
            "evidence_ref": str(incident.get("evidence_ref") or ""),
        }
    ordered = sorted(
        unique.values(),
        key=lambda item: (
            -SEVERITY_ORDER.get(item["severity"], 2),
            item["component"],
            str(item["run_id"] or ""),
        ),
    )
    return {
        "product": "FANDOGH SENTINEL X",
        "health": health,
        "incident_count": len(ordered),
        "incidents": ordered,
        "autonomous_execution": False,
        "paper_state_mutation": False,
        "exchange_order_access": False,
        "spot_data_allowed": False,
        "merge_requires_approval": True,
    }
