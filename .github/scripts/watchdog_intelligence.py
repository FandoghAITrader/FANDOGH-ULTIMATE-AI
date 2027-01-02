"""Evidence-ranked, ambiguity-aware diagnostics for the FANDOGH watchdog.

Classifications are deterministic heuristics, never probabilities or trading signals.
Ambiguous or weak evidence stays low-confidence and cannot authorize a repair proposal.
This module never executes remediation.
"""
import json
from datetime import datetime, timedelta, timezone

FAILED_CONCLUSIONS = {"failure", "timed_out", "action_required"}
EXPECTED_SYNTHETIC_FAILURE_WORKFLOW = "FANDOGH Sentinel Failure Handoff E2E"
# PR diff security checks are code-review gates, not runtime PAPER operations.
NON_OPERATIONAL_WORKFLOWS = {"FANDOGH Pull Request Security Gate"}

# Deliberately specific signatures. Generic tokens like "403", "pytest", or
# "timeout" alone must not establish a root cause.
FAILURE_RULES = (
    ("rate_limit", ("api rate limit", "rate limit exceeded: 429", "secondary rate limit",
                    "too many requests", "http 429", "status code 429")),
    ("permission", ("resource not accessible", "permission denied",
                    "insufficient permissions", "not authorized", "http 403 forbidden")),
    ("network", ("connection reset", "temporary failure in name resolution",
                 "connection timed out", "read timed out", "connect timeout",
                 "upstream returned 502", "upstream returned 503",
                 "upstream returned 504", "bad gateway", "service unavailable",
                 "gateway timeout")),
    ("dependency", ("no matching distribution", "could not find a version",
                    "modulenotfounderror", "importerror", "dependency resolution failed")),
    ("data_quality", ("stale data", "insufficient candles", "invalid ohlcv",
                      "coverage gap", "sparse coverage", "data freshness validation failed")),
    ("test_regression", ("assertionerror", "failed test", "tests failed",
                         "test suite failed")),
)

REMEDIATION = {
    "rate_limit": "Apply bounded backoff; inspect retry-after and request volume before any retry.",
    "permission": "Check minimum required token permissions; never broaden permissions automatically.",
    "network": "Retry only idempotent read-only operations with bounded exponential backoff.",
    "dependency": "Verify pinned dependency and Python version; change pins only through a tested PR.",
    "data_quality": "Quarantine affected data and block downstream research until freshness and integrity gates pass.",
    "test_regression": "Reproduce the failing test and prepare a focused fix; never bypass or weaken the test.",
    "unknown": "Collect the failed-step log and inspect the relevant workflow before proposing a repair.",
}


def is_expected_synthetic_failure(run):
    """Identify the deliberately failing, manually dispatched Sentinel handoff test."""
    return (
        isinstance(run, dict)
        and run.get("name") == EXPECTED_SYNTHETIC_FAILURE_WORKFLOW
        and run.get("event") == "workflow_dispatch"
        and run.get("head_branch") == "main"
        and run.get("status") == "completed"
        and run.get("conclusion") in FAILED_CONCLUSIONS
    )


def is_expected_security_review_block(run, log_excerpt):
    """Recognize a policy block only when the trusted gate log proves it."""
    if not (
        isinstance(run, dict)
        and run.get("name") == "FANDOGH Pull Request Security Gate"
        and run.get("event") == "workflow_run"
        and run.get("head_branch") == "main"
        and run.get("status") == "completed"
        and run.get("conclusion") == "failure"
        and isinstance(log_excerpt, str)
        and log_excerpt
    ):
        return None

    for line in log_excerpt.splitlines():
        start = line.find("{")
        if start < 0:
            continue
        try:
            report = json.loads(line[start:])
        except (TypeError, ValueError):
            continue
        if not isinstance(report, dict):
            continue
        reasons = report.get("reasons")
        changed_files = report.get("changed_files")
        valid_changed_files = (
            isinstance(changed_files, list)
            and bool(changed_files)
            and all(
                isinstance(path, str) and path and path == path.strip()
                and not path.startswith("/")
                and "\\" not in path
                and ".." not in path.split("/")
                for path in changed_files
            )
        )
        valid_reasons = (
            isinstance(reasons, list)
            and bool(reasons)
            and valid_changed_files
            and all(
                isinstance(reason, str)
                and reason.startswith("manual_security_review_required:")
                and reason.partition(":")[2] in changed_files
                for reason in reasons
            )
        )
        digest = report.get("diff_sha256")
        if (
            report.get("status") == "blocked"
            and report.get("base_ref") == "main"
            and valid_reasons
            and report.get("automatic_merge") is False
            and report.get("paper_only") is True
            and report.get("exchange_orders") is False
            and isinstance(digest, str)
            and len(digest) == 64
            and all(char in "0123456789abcdef" for char in digest.lower())
        ):
            return report
    return None



def select_recent_security_review_runs(runs, now=None, limit=2):
    """Select a tiny, recent, newest-first set before making log API requests."""
    if not isinstance(runs, (list, tuple)) or not isinstance(limit, int) or limit <= 0:
        return []
    now = now or datetime.now(timezone.utc)
    if not isinstance(now, datetime) or now.tzinfo is None or now.utcoffset() is None:
        return []
    candidates = []
    for run in runs:
        if not (
            isinstance(run, dict)
            and run.get("name") == "FANDOGH Pull Request Security Gate"
            and run.get("event") == "workflow_run"
            and run.get("head_branch") == "main"
            and run.get("status") == "completed"
            and run.get("conclusion") == "failure"
        ):
            continue
        try:
            created = datetime.fromisoformat(str(run.get("created_at", "")).replace("Z", "+00:00"))
        except (TypeError, ValueError):
            continue
        if created.tzinfo is None or created.utcoffset() is None:
            continue
        age = now - created
        if timedelta(0) <= age <= timedelta(hours=6):
            candidates.append((created, run))
    candidates.sort(key=lambda item: item[0], reverse=True)
    return [run for _, run in candidates[:limit]]

def _diagnostic_sources(run, jobs, log_excerpt):
    """Return bounded text sources with provenance; step labels are weak evidence."""
    run = run if isinstance(run, dict) else {}
    jobs = jobs if isinstance(jobs, (list, tuple)) else []
    sources = []
    for field in ("name", "display_title"):
        value = run.get(field)
        if isinstance(value, str) and value.strip():
            sources.append((f"run.{field}", value[:500], "context"))
    if isinstance(log_excerpt, str) and log_excerpt.strip():
        sources.append(("log_excerpt", log_excerpt[:50_000], "diagnostic"))
    for job_index, job in enumerate(jobs):
        if not isinstance(job, dict):
            continue
        steps = job.get("steps", [])
        if not isinstance(steps, (list, tuple)):
            continue
        for step_index, step in enumerate(steps):
            if isinstance(step, dict) and step.get("conclusion") == "failure":
                label = str(step.get("name") or "unnamed step")[:200]
                sources.append((f"job[{job_index}].step[{step_index}]", label, "location"))
    return sources


def diagnose_failure(run, jobs=(), log_excerpt=""):
    """Classify all matched signatures; conflicting categories fail closed.

    Medium confidence requires a specific signature in captured log evidence
    and exactly one supported category. Workflow/step labels alone only locate
    a failure; they do not establish its root cause.
    """
    run = run if isinstance(run, dict) else {}
    jobs = jobs if isinstance(jobs, (list, tuple)) else []
    log_excerpt = log_excerpt if isinstance(log_excerpt, str) else ""
    sources = _diagnostic_sources(run, jobs, log_excerpt)
    matched = {}
    for category, signatures in FAILURE_RULES:
        for source_name, source_text, source_kind in sources:
            lowered = source_text.lower()
            for signature in signatures:
                if signature in lowered:
                    matched.setdefault(category, []).append({
                        "signature": signature, "source": source_name,
                        "source_kind": source_kind,
                    })

    # Deduplicate signatures across sources, retaining the strongest provenance.
    ranked_evidence = {}
    for candidate, items in matched.items():
        unique = {}
        for item in items:
            signature = item["signature"]
            previous = unique.get(signature)
            priority = {"diagnostic": 3, "context": 1, "location": 0}
            if previous is None or priority[item["source_kind"]] > priority[previous["source_kind"]]:
                unique[signature] = item
        ranked_evidence[candidate] = list(unique.values())

    def evidence_score(items):
        # A specific captured log signature outranks metadata; each signature counts once.
        return sum({"diagnostic": 3, "context": 1, "location": 0}[item["source_kind"]]
                   for item in items)

    categories = sorted(
        ranked_evidence,
        key=lambda candidate: (-evidence_score(ranked_evidence[candidate]),
                               -len(ranked_evidence[candidate]), candidate),
    )
    ambiguous = len(categories) > 1
    category = categories[0] if len(categories) == 1 else "unknown"
    has_log_evidence = any(
        item["source_kind"] == "diagnostic"
        for items in ranked_evidence.values() for item in items
    )
    confidence = "medium" if len(categories) == 1 and has_log_evidence else "low"

    failed_steps = []
    for job in jobs:
        if isinstance(job, dict):
            steps = job.get("steps", [])
            if not isinstance(steps, (list, tuple)):
                continue
            failed_steps.extend(
                str(step.get("name") or "unnamed step")[:200]
                for step in steps
                if isinstance(step, dict) and step.get("conclusion") == "failure"
            )
    evidence = [
        f"matched signature '{item['signature']}' in {item['source']}"
        for items in matched.values() for item in items
    ]
    evidence.extend("failed step: " + name for name in failed_steps[:5])
    if ambiguous:
        evidence.append("conflicting diagnostic categories: " + ", ".join(categories))
    if not evidence:
        evidence.append("no recognized diagnostic signature in supplied evidence")

    if ambiguous:
        action = "Conflicting signatures were found; gather complete failed-step logs and require human diagnosis."
    elif confidence == "low" and category != "unknown":
        action = "A possible category appears only in workflow metadata; obtain failed-step logs before proposing a repair."
    else:
        action = REMEDIATION[category]

    ranked = [{
        "category": candidate,
        "matched_signatures": len(ranked_evidence[candidate]),
        "evidence_score": evidence_score(ranked_evidence[candidate]),
        "evidence": [
            {"signature": item["signature"], "source": item["source"]}
            for item in ranked_evidence[candidate][:8]
        ],
    } for candidate in categories]
    return {
        "category": category, "confidence": confidence, "evidence": evidence[:12],
        "recommended_action": action, "is_heuristic": True,
        "candidate_categories": ranked, "ambiguous": ambiguous,
        "diagnosis_version": 2,
        "repair_allowed": confidence == "medium" and not ambiguous,
    }


def assess_operational_risk(runs, now=None):
    """Estimate recent operational risk; this is not a forecast or probability."""
    now = now or datetime.now(timezone.utc)
    recent = []
    runs = runs if isinstance(runs, (list, tuple)) else []
    for run in runs:
        if (
            not isinstance(run, dict)
            or is_expected_synthetic_failure(run)
            or run.get("name") in NON_OPERATIONAL_WORKFLOWS
        ):
            continue
        try:
            stamp = datetime.fromisoformat(str(run.get("created_at")).replace("Z", "+00:00"))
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
    recent_failures = sum(1 for r in recent_half if r.get("status") == "completed"
                          and r.get("conclusion") in FAILED_CONCLUSIONS)
    prior_failures = sum(1 for r in prior_half if r.get("status") == "completed"
                         and r.get("conclusion") in FAILED_CONCLUSIONS)
    trend = "increasing" if recent_failures > prior_failures else (
        "decreasing" if recent_failures < prior_failures else "stable")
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
        "level": level, "score": score, "window_hours": 6,
        "runs_observed": len(recent), "completed_runs": len(completed),
        "failed_runs": len(failures), "failure_trend": trend,
        "recent_3h_failures": recent_failures, "prior_3h_failures": prior_failures,
        "repeated_workflows": {name: count for name, count in by_workflow.items() if count > 1},
        "is_prediction": False,
        "description": "Operational risk indicator based on recent workflow failures; not a forecast or probability.",
    }


def collect_independent_incidents(incidents):
    """Keep every active subsystem incident; deduplicate by kind and run ID."""
    unique = {}
    incidents = incidents if isinstance(incidents, (list, tuple)) else []
    for incident in incidents:
        if not isinstance(incident, dict):
            continue
        kind = incident.get("kind")
        if (
            kind == "workflow_failure"
            and incident.get("workflow_name") in NON_OPERATIONAL_WORKFLOWS
        ):
            # PR gate status remains visible on the PR; it is not runtime health.
            continue
        run_id = incident.get("run_id")
        if not isinstance(kind, str) or (
            run_id is not None
            and (not isinstance(run_id, (int, str)) or isinstance(run_id, bool))
        ):
            continue
        key = (kind, run_id)
        unique[key] = incident
    return list(unique.values())
