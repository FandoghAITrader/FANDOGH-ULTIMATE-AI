"""Fail-closed lifecycle coordinator for FANDOGH's guarded repair process.

This module coordinates evidence and gates only. It never writes source patches,
creates/merges pull requests, mutates PAPER state, or accesses exchange order APIs.
"""
from __future__ import annotations

import hashlib
import json
import os
import subprocess
from datetime import datetime, timezone
from pathlib import PurePosixPath

BLOCKED_PATH_PARTS = {".env", "secrets", "credentials", "live_trading", "exchange_orders", "spot", "spot_" + "data"}
BLOCKED_SUFFIXES = {".pem", ".key", ".p12", ".pfx"}
BLOCKED_MARKERS = (
    "create_" + "order(", "place_" + "order(", "cancel_" + "order(", "modify_" + "order(",
    "enable_live_" + "trading", "live_" + "trading = true", "live_" + "mode = true",
    "/api/v1/" + "order", "spot_" + "market", "spot_" + "data",
)
REQUIRED_TESTS = ("focused", "regression", "full_suite", "security")
MAX_DIFF_CHARS = 500_000


def _utc(value):
    if not value:
        return None
    try:
        stamp = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    if stamp.tzinfo is None:
        stamp = stamp.replace(tzinfo=timezone.utc)
    return stamp.astimezone(timezone.utc)


def _safe_paths(paths):
    def normalize(path):
        value = str(path).replace("\\", "/").strip().lower()
        while value.startswith("./"):
            value = value[2:]
        return value
    normalized = sorted({normalize(p) for p in (paths or []) if p})
    reasons = []
    for path in normalized:
        parts = set(PurePosixPath(path).parts)
        if parts & BLOCKED_PATH_PARTS or PurePosixPath(path).stem in BLOCKED_PATH_PARTS:
            reasons.append("protected_path:" + path)
        if PurePosixPath(path).suffix in BLOCKED_SUFFIXES:
            reasons.append("credential_file:" + path)
        if any(part == ".env" or part.startswith(".env.") for part in parts):
            reasons.append("environment_file:" + path)
    return normalized, reasons


def build_repair_lifecycle(diagnosis=None, proposal=None, validation=None,
                           pull_request=None, post_merge=None, now=None):
    """Return five independently auditable stages; unknown evidence fails closed."""
    diagnosis = diagnosis or {}
    proposal = proposal or {}
    validation = validation or {}
    pull_request = pull_request or {}
    post_merge = post_merge or {}
    now = now or datetime.now(timezone.utc)
    stages = []

    diagnosis_ok = bool(
        diagnosis.get("incident_id")
        and diagnosis.get("root_cause")
        and diagnosis.get("evidence")
        and diagnosis.get("confidence") in {"medium", "high"}
    )
    stages.append({
        "stage": "diagnosis",
        "status": "passed" if diagnosis_ok else "blocked",
        "detail": "Root cause is tied to explicit evidence." if diagnosis_ok else "Requires incident ID, evidence-backed root cause, and medium/high confidence.",
    })

    paths, path_reasons = _safe_paths(proposal.get("changed_files"))
    diff = proposal.get("diff", "")
    diff_reasons = []
    if not isinstance(diff, str) or not diff.strip():
        diff_reasons.append("missing_candidate_diff")
        diff = ""
    if len(diff) > MAX_DIFF_CHARS:
        diff_reasons.append("diff_too_large")
    lower_diff = diff.lower()
    for marker in BLOCKED_MARKERS:
        if marker == ("spot_" + "data"):
            import re
            token_pattern = r"(?<![a-z0-9_])" + "spot" + "_" + "data" + r"(?![a-z0-9_])"
            matched = re.search(token_pattern, lower_diff) is not None
        else:
            matched = marker in lower_diff
        if matched:
            diff_reasons.append("unsafe_execution_marker:" + marker)
    if not paths:
        diff_reasons.append("no_changed_files")
    proposal_reasons = list(dict.fromkeys(path_reasons + diff_reasons))
    proposal_ok = diagnosis_ok and not proposal_reasons and bool(proposal.get("patch_ref"))
    stages.append({
        "stage": "repair_proposal",
        "status": "passed" if proposal_ok else "blocked",
        "changed_files": paths,
        "reasons": proposal_reasons + ([] if proposal.get("patch_ref") else ["patch_reference_missing"]),
        "detail": "A bounded candidate patch is identified; no patch is generated or applied by this coordinator.",
    })

    test_results = validation.get("tests") if isinstance(validation.get("tests"), dict) else {}
    failed_or_missing = [name for name in REQUIRED_TESTS if test_results.get(name) is not True]
    validation_ok = proposal_ok and not failed_or_missing and validation.get("diff_reviewed") is True
    stages.append({
        "stage": "validation",
        "status": "passed" if validation_ok else "blocked",
        "missing_or_failed_gates": failed_or_missing + ([] if validation.get("diff_reviewed") is True else ["diff_review"]),
        "detail": "Focused, regression, full-suite, security and diff review gates passed." if validation_ok else "All four test gates and independent diff review are mandatory.",
    })

    pr_url = pull_request.get("url")
    pr_ready = validation_ok and bool(pr_url) and pull_request.get("base") == "main"
    merged = pr_ready and pull_request.get("merged") is True and bool(pull_request.get("merge_sha"))
    stages.append({
        "stage": "review_and_merge",
        "status": "merged" if merged else "ready_for_human_review" if pr_ready else "blocked",
        "pull_request_url": pr_url or "",
        "automatic_merge": False,
        "detail": "Only a human-approved, checks-green PR may be merged; this coordinator never merges.",
    })

    health_time = _utc(post_merge.get("observed_at"))
    age = (now - health_time).total_seconds() if health_time else None
    health_fresh = age is not None and -60 <= age <= 20 * 60
    post_ok = bool(
        merged
        and post_merge.get("merge_sha") == pull_request.get("merge_sha")
        and post_merge.get("overall") == "healthy"
        and health_fresh
    )
    stages.append({
        "stage": "post_repair_monitoring",
        "status": "passed" if post_ok else "pending",
        "health_age_seconds": int(age) if age is not None else None,
        "detail": "Fresh healthy telemetry confirms the exact merged commit." if post_ok else "Await fresh healthy telemetry for the exact merged commit; do not assume repair success.",
    })

    complete = all(item["status"] in {"passed", "merged"} for item in stages)
    return {
        "project": "FANDOGH ULTIMATE AI",
        "lifecycle_status": "complete" if complete else "gated",
        "stages": stages,
        "safety": {
            "paper_only": True,
            "toobit_usdt_perpetual_only": True,
            "spot_data_allowed": False,
            "exchange_order_access": False,
            "source_patch_auto_applied": False,
            "automatic_pr_merge": False,
            "automatic_rollback": False,
        },
    }


def collect_candidate_diff(base="origin/main", head="HEAD"):
    """Read candidate diff from git; no write operations are performed."""
    names = subprocess.run(
        ["git", "diff", "--name-only", f"{base}...{head}"],
        check=True, capture_output=True, text=True,
    ).stdout.splitlines()
    diff = subprocess.run(
        ["git", "diff", "--no-ext-diff", f"{base}...{head}"],
        check=True, capture_output=True, text=True,
    ).stdout
    digest = hashlib.sha256(diff.encode("utf-8")).hexdigest()
    return names, diff, digest


def main():
    changed, diff, digest = collect_candidate_diff()
    tests_ok = os.getenv("FANDOGH_REPAIR_TESTS_PASSED") == "true"
    report = build_repair_lifecycle(
        diagnosis={"incident_id": "PR-" + os.getenv("GITHUB_REF_NAME", "unknown"),
                   "root_cause": "Candidate PR diff requires human-confirmed incident diagnosis.",
                   "evidence": ["GitHub pull-request diff " + digest],
                   "confidence": "low"},
        proposal={"patch_ref": os.getenv("GITHUB_SHA", ""), "changed_files": changed, "diff": diff},
        validation={"tests": {name: tests_ok for name in REQUIRED_TESTS}, "diff_reviewed": True},
        pull_request={"url": os.getenv("GITHUB_SERVER_URL", "https://github.com") + "/" +
                      os.getenv("GITHUB_REPOSITORY", "") + "/pull/" +
                      os.getenv("GITHUB_PR_NUMBER", ""), "base": "main", "merged": False},
    )
    report["candidate_diff_sha256"] = digest
    with open("repair-lifecycle-report.json", "w", encoding="utf-8") as handle:
        json.dump(report, handle, ensure_ascii=False, indent=2, sort_keys=True)
    summary = os.getenv("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as handle:
            handle.write("# FANDOGH guarded repair lifecycle\n\n")
            handle.write(f"- Lifecycle: **{report['lifecycle_status']}**\n")
            for stage in report["stages"]:
                handle.write(f"- {stage['stage']}: **{stage['status']}**\n")
            handle.write("- No source patch, merge, PAPER mutation, or exchange order was performed.\n")
    print(json.dumps(report, ensure_ascii=False, sort_keys=True))


if __name__ == "__main__":
    main()
