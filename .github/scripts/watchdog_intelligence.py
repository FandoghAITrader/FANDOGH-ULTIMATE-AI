"""Deterministic, evidence-based intelligence for the FANDOGH watchdog.

All scores are operational heuristics, never trading signals or probabilities.
"""
from datetime import datetime, timedelta, timezone

FAILED_CONCLUSIONS = {"failure", "timed_out", "action_required"}
EXPECTED_SYNTHETIC_FAILURE_WORKFLOW = "FANDOGH Sentinel Failure Handoff E2E"


def is_expected_synthetic_failure(run):
    """Identify the deliberately failing, manually dispatched Sentinel handoff test."""
    return (
        isinstance(run, dict)
        and run.get("name") == EXPECTED_SYNTHETIC_FAILURE_WORKFLOW
        and run.get("event") == "workflow_dispatch"
        and run.get("head_branch", "main") == "main"
        and run.get("status") == "completed"
        and run.get("conclusion") in FAILED_CONCLUSIONS
    )

FAILURE_RULES = (
    ("rate_limit", ("rate limit", "api rate limit", "secondary rate limit", "429")),
    ("permission", ("resource not accessible", "permission denied", "403", "insufficient permissions")),
    ("network", ("timeout", "timed out", "connection reset", "temporary failure", "502", "503", "504")),
    ("dependency", ("no matching distribution", "could not find a version", "modulenotfounderror", "importerror")),
    ("data_quality", ("stale data", "insufficient candles", "invalid ohlcv", "coverage gap", "sparse coverage")),
    ("test_regression", ("assertionerror", "failed test", "tests failed", "pytest", "run root test suite", "run unit tests")),
)

REMEDIATION = {
    "rate_limit": "Apply bounded backoff; inspect request volume and retry-after before retrying.",
    "permission": "Check the workflow's minimum required token permissions; do not broaden permissions automatically.",
    "network": "Retry only idempotent read-only operations with bounded exponential backoff.",
    "dependency": "Verify the pinned dependency and Python version; change lock/pins only through a tested PR.",
    "data_quality": "Quarantine the affected dataset and block downstream research until freshness and integrity gates pass.",
    "test_regression": "Reproduce the failing test and prepare a focused fix; never bypass or weaken the test.",
    "unknown": "Collect the failed step log and inspect the relevant workflow before proposing a repair.",
}


def diagnose_failure(run, jobs=(), log_excerpt=""):
    """Classify a failed run using explicit evidence; confidence is a heuristic."""
    evidence = []
    matched_rule_evidence = []
    text = " ".join([
        str(run.get("name", "")), str(run.get("display_title", "")),
        str(log_excerpt or ""),
        " ".join(
            str(job.get("name", "")) + " " + str(job.get("conclusion", "")) + " "
            + " ".join(str(step.get("name", "")) for step in (job.get("steps", []) or []))
            for job in jobs
        ),
    ]).lower()
    category = "unknown"
    for candidate, needles in FAILURE_RULES:
        matched = [needle for needle in needles if needle in text]
        if matched:
            category = candidate
            matched_rule_evidence.extend(matched[:3])
            evidence.extend(matched[:3])
            break
    failed_steps = []
    for job in jobs:
        for step in job.get("steps", []) or []:
            if step.get("conclusion") == "failure":
                failed_steps.append(str(step.get("name", "unnamed step")))
    if failed_steps:
        evidence.extend("failed step: " + name for name in failed_steps[:5])
    # Failed-step names prove where execution stopped, not why it failed.
    # Only a matched diagnostic signature can raise confidence above low.
    confidence = "medium" if matched_rule_evidence else "low"
    return {
        "category": category,
        "confidence": confidence,
        "evidence": evidence[:8],
        "recommended_action": REMEDIATION[category],
        "is_heuristic": True,
    }


def assess_operational_risk(runs, now=None):
    """Estimate near-term operational risk from recent Actions history."""
    now = now or datetime.now(timezone.utc)
    recent = []
    for run in runs or []:
        if is_expected_synthetic_failure(run):
            continue
        created = run.get("created_at")
        try:
            stamp = datetime.fromisoformat(str(created).replace("Z", "+00:00"))
        except (TypeError, ValueError):
            continue
        if stamp.tzinfo is None:
            stamp = stamp.replace(tzinfo=timezone.utc)
        age = now - stamp
        if timedelta(0) <= age <= timedelta(hours=6):
            recent.append(run)
    completed = [r for r in recent if r.get("status") == "completed"]
    failures = [r for r in completed if r.get("conclusion") in FAILED_CONCLUSIONS]
    def run_age(run):
        stamp = datetime.fromisoformat(str(run["created_at"]).replace("Z", "+00:00"))
        if stamp.tzinfo is None:
            stamp = stamp.replace(tzinfo=timezone.utc)
        return now - stamp
    recent_half = [r for r in recent if run_age(r) <= timedelta(hours=3)]
    prior_half = [r for r in recent if run_age(r) > timedelta(hours=3)]
    recent_failures = sum(1 for r in recent_half if r.get("status") == "completed" and r.get("conclusion") in FAILED_CONCLUSIONS)
    prior_failures = sum(1 for r in prior_half if r.get("status") == "completed" and r.get("conclusion") not in {"success", None})
    trend = "increasing" if recent_failures > prior_failures else ("decreasing" if recent_failures < prior_failures else "stable")
    by_workflow = {}
    for run in failures:
        name = str(run.get("name") or "unknown")
        by_workflow[name] = by_workflow.get(name, 0) + 1
    score = min(100, len(failures) * 20 + sum(max(0, n - 1) * 10 for n in by_workflow.values()))
    if len(failures) >= 3 or score >= 60:
        level = "high"
    elif failures or len(completed) < 2 or (trend == "increasing" and recent_failures >= 2):
        level = "watch"
    else:
        level = "normal"
    return {
        "level": level,
        "score": score,
        "window_hours": 6,
        "runs_observed": len(recent),
        "completed_runs": len(completed),
        "failed_runs": len(failures),
        "failure_trend": trend,
        "recent_3h_failures": recent_failures,
        "prior_3h_failures": prior_failures,
        "repeated_workflows": {name: count for name, count in by_workflow.items() if count > 1},
        "is_prediction": False,
        "description": "Operational risk indicator based on recent workflow failures; not a forecast or probability.",
    }


def collect_independent_incidents(incidents):
    """Keep every active subsystem incident; deduplicate by kind and run ID."""
    unique = {}
    for incident in incidents or []:
        if not incident:
            continue
        key = (incident.get("kind"), incident.get("run_id"))
        unique[key] = incident
    return list(unique.values())
