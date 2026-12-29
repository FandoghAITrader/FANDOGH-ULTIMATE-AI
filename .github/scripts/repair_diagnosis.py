"""Evidence bridge from Sentinel/Watchdog incidents into guarded repair diagnosis.

A medium-confidence classification requires a matched diagnostic signature from
the existing watchdog intelligence engine. Unknown/low-confidence incidents stay
blocked; this module never edits code or triggers repair execution.
"""
from __future__ import annotations

from watchdog_intelligence import diagnose_failure

ROOT_CAUSE_LABELS = {
    "rate_limit": "GitHub API rate limiting is indicated by an explicit rate-limit signature.",
    "permission": "The workflow token or repository permission boundary rejected an operation.",
    "network": "A transient network or upstream-service failure is indicated by the captured log.",
    "dependency": "Python dependency resolution or import initialization failed.",
    "data_quality": "Market/archive input failed freshness, OHLCV, or coverage validation.",
    "test_regression": "A project test or regression assertion failed.",
    "unknown": "The root cause is not established by the available evidence.",
}


def build_repair_diagnosis(incident, run, jobs=(), log_excerpt=""):
    """Return lifecycle-compatible diagnosis; never promote unsupported evidence."""
    incident = incident if isinstance(incident, dict) else {}
    run = run if isinstance(run, dict) else {}
    diagnosis = diagnose_failure(run, jobs=jobs, log_excerpt=log_excerpt)
    # A signature in an arbitrary successful/manual run is not an incident.
    if run.get("conclusion") not in {"failure", "timed_out", "action_required"}:
        diagnosis = {
            "category": "unknown",
            "confidence": "low",
            "evidence": [],
            "recommended_action": "Only failed operational runs may enter repair diagnosis.",
            "is_heuristic": True,
        }

    workflow = str(run.get("name") or incident.get("component") or "unknown")
    run_id = run.get("id") or incident.get("run_id")
    kind = str(incident.get("kind") or "workflow_failure")
    incident_id = f"{workflow}:{run_id if run_id is not None else 'unknown'}:{kind}"

    evidence = list(diagnosis.get("evidence") or [])
    if run.get("html_url"):
        evidence.append("GitHub Actions run: " + str(run["html_url"]))
    if incident.get("evidence_ref"):
        evidence.append("Incident evidence: " + str(incident["evidence_ref"]))

    confidence = diagnosis.get("confidence", "low")
    category = diagnosis.get("category", "unknown")
    root_cause = ROOT_CAUSE_LABELS.get(category, ROOT_CAUSE_LABELS["unknown"])
    if confidence != "medium" or category == "unknown" or not evidence:
        confidence = "low"

    return {
        "incident_id": incident_id,
        "root_cause": root_cause,
        "evidence": evidence[:10],
        "confidence": confidence,
        "category": category,
        "diagnostic_signature_matched": confidence == "medium",
        "recommended_action": diagnosis.get("recommended_action", ""),
        "is_heuristic": True,
        "repair_allowed": confidence == "medium",
    }
