"""Fail-closed lifecycle coordinator for FANDOGH's guarded repair process.

This module coordinates evidence and gates only. It never writes source patches,
creates/merges pull requests, mutates PAPER state, or accesses exchange order APIs.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath

BLOCKED_PATH_PARTS = {
    ".env", "secrets", "credentials", "live_trading", "exchange_orders",
    "spot", "spot_" + "data", ".ssh", ".aws", "private_keys",
}
BLOCKED_SUFFIXES = {
    ".pem", ".key", ".p12", ".pfx", ".p7b", ".p7c", ".der", ".jks", ".keystore",
}
SENSITIVE_CONFIG_SUFFIXES = {".json", ".yaml", ".yml", ".toml", ".ini", ".cfg", ".conf", ".txt"}
SENSITIVE_STEM_PATTERNS = (
    re.compile(r"^secrets?$"),
    re.compile(r"^credentials?$"),
    re.compile(r"^(?:private[-_.]?(?:key|token|credential)|(?:access|refresh)[-_.]?token|api[-_.]?key)$"),
)
UNSAFE_DIFF_PATTERNS = (
    ("order_api_call", re.compile(r"\b(?:create|place|cancel|modify)_order\s*\(")),
    ("enable_live_" + "trading", re.compile(r"\benable_live_" + "trading" + r"\b")),
    ("live_trading_enabled", re.compile(r"\blive_trading\b\s*[\"']?\s*[:=]\s*[\"']?(?:true|1|yes|on|enabled)\b")),
    ("live_mode_enabled", re.compile(r"\blive_mode\b\s*[\"']?\s*[:=]\s*[\"']?(?:true|1|yes|on|enabled)\b")),
    ("order_api_endpoint", re.compile("/api/v1/" + "order")),
    ("spot_" + "market", re.compile(r"(?<![a-z0-9_])" + "spot" + "_" + "market" + r"(?![a-z0-9_])")),
    ("spot_" + "data", re.compile(r"(?<![a-z0-9_])" + "spot" + "_" + "data" + r"(?![a-z0-9_])")),
    ("private_key_material_detected", re.compile(r"-----begin (?:rsa |ec |openssh )?private key-----")),
    ("github_token_like_secret_detected", re.compile(r"(?<![a-z0-9])(?:gh[pousr]_[a-z0-9]{20,}|github_pat_[a-z0-9_]{20,})(?![a-z0-9])")),
    ("aws_access_key_like_secret_detected", re.compile(r"(?<![a-z0-9])(?:akia|asia)[a-z0-9]{16}(?![a-z0-9])")),
    ("workflow_permission_escalation", re.compile(r"(?m)^\\+\\s*(?:permissions:\\s*write-all|(?:actions|attestations|checks|contents|deployments|discussions|id-token|issues|packages|pages|pull-requests|repository-projects|security-events|statuses):\\s*write)\\b")),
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
    if not isinstance(paths, (list, tuple, set)):
        return [], ["invalid_changed_files_collection"]

    normalized = set()
    reasons = []
    for raw_path in paths:
        if not isinstance(raw_path, str) or not raw_path.strip():
            reasons.append("invalid_changed_file_path")
            continue
        value = raw_path.replace("\\", "/").strip()
        while value.startswith("./"):
            value = value[2:]
        if (not value or value == "."
                or any(ord(char) < 32 or ord(char) == 127 for char in value)):
            reasons.append("invalid_changed_file_path")
            continue
        candidate = PurePosixPath(value)
        if (candidate.is_absolute() or ".." in candidate.parts
                or re.match(r"^[a-z]:", value, re.IGNORECASE)):
            reasons.append("unsafe_path_traversal:" + value[:200])
            continue
        normalized.add(value)

    normalized = sorted(normalized)
    for path in normalized:
        lowered = path.lower()
        parts = {part.lower() for part in PurePosixPath(lowered).parts}
        if parts & BLOCKED_PATH_PARTS or PurePosixPath(lowered).stem in BLOCKED_PATH_PARTS:
            reasons.append("protected_path:" + path[:200])
        if PurePosixPath(lowered).suffix in BLOCKED_SUFFIXES:
            reasons.append("credential_file:" + path[:200])
        if any(part == ".env" or part.startswith(".env.") for part in parts):
            reasons.append("environment_file:" + path[:200])
        parsed = PurePosixPath(lowered)
        if (parsed.suffix in SENSITIVE_CONFIG_SUFFIXES
                and any(pattern.fullmatch(parsed.stem) for pattern in SENSITIVE_STEM_PATTERNS)):
            reasons.append("sensitive_config_file:" + path[:200])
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
    for marker, pattern in UNSAFE_DIFF_PATTERNS:
        if pattern.search(lower_diff):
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
        "detail": ("A bounded candidate patch is identified; no patch is generated or applied by this coordinator."
                   if proposal_ok else "Proposal is blocked until evidence-backed diagnosis, a safe candidate diff, and a patch reference are available."),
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


def load_sentinel_incident(path_value):
    """Load a bounded, workspace-local Sentinel incident envelope; missing input fails closed."""
    if not path_value:
        return None
    workspace = Path.cwd().resolve()
    candidate = (workspace / path_value).resolve()
    if workspace not in candidate.parents or not candidate.is_file():
        raise ValueError("Sentinel incident file must be an existing workspace-local file.")
    if candidate.stat().st_size > 100_000:
        raise ValueError("Sentinel incident payload exceeds 100 KB.")
    with candidate.open("r", encoding="utf-8") as handle:
        payload = json.load(handle)
    if not isinstance(payload, dict):
        raise ValueError("Sentinel incident payload must be a JSON object.")
    if type(payload.get("schema_version")) is not int or payload.get("schema_version") != 1:
        raise ValueError("Unsupported Sentinel incident payload schema.")
    if not isinstance(payload.get("incident"), dict) or not isinstance(payload.get("run"), dict):
        raise ValueError("Sentinel payload requires incident and run objects.")
    incident = payload["incident"]
    run = payload["run"]
    run_id = run.get("id")
    incident_run_id = incident.get("run_id")
    if not isinstance(run_id, int) or isinstance(run_id, bool) or run_id <= 0:
        raise ValueError("Sentinel run ID must be a positive integer.")
    if (not isinstance(incident_run_id, int) or isinstance(incident_run_id, bool)
            or incident_run_id != run_id):
        raise ValueError("Sentinel incident and run IDs do not match.")
    if run.get("status") != "completed" or run.get("conclusion") not in {"failure", "timed_out", "action_required"}:
        raise ValueError("Sentinel payload must reference a completed actionable failure.")
    if incident.get("conclusion") != run.get("conclusion"):
        raise ValueError("Sentinel incident and run conclusions do not match.")
    jobs = payload.get("jobs", [])
    if not isinstance(jobs, list) or not all(isinstance(item, dict) for item in jobs):
        raise ValueError("Sentinel jobs must be a list of objects.")
    if len(jobs) > 20:
        raise ValueError("Sentinel payload contains too many jobs.")
    for job in jobs:
        steps = job.get("steps", [])
        if not isinstance(steps, list) or len(steps) > 10:
            raise ValueError("Sentinel job steps exceed the bounded envelope limit.")
        if not all(isinstance(step, dict) for step in steps):
            raise ValueError("Sentinel job steps must be objects.")
    log_excerpt = payload.get("log_excerpt", "")
    if not isinstance(log_excerpt, str) or len(log_excerpt) > 50_000:
        raise ValueError("Sentinel log excerpt must be text no longer than 50 KB.")
    return payload


def build_pull_request_url(server, repository, number):
    """Return a PR URL only when a real positive PR number is available."""
    value = str(number or "").strip()
    if not value.isdigit() or int(value) <= 0 or not repository:
        return ""
    return str(server or "https://github.com").rstrip("/") + "/" + str(repository).strip("/") + "/pull/" + value


def build_review_only_report(pull_request=None, candidate_diff_sha256=""):
    """Report code-review CI separately; a PR is not an operational repair incident."""
    pull_request = pull_request if isinstance(pull_request, dict) else {}
    return {
        "project": "FANDOGH ULTIMATE AI",
        "mode": "code_review_only",
        "lifecycle_status": "not_applicable",
        "stages": [],
        "review_gate": {
            "status": "awaiting_independent_human_review",
            "pull_request_url": str(pull_request.get("url") or ""),
            "base": str(pull_request.get("base") or ""),
            "diff_review_attested": False,
            "automatic_merge": False,
            "detail": "A code-review PR is not an incident repair. Independent human review remains a separate merge requirement.",
        },
        "candidate_diff_sha256": str(candidate_diff_sha256 or ""),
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


def main():
    changed, diff, digest = collect_candidate_diff()
    tests_ok = os.getenv("FANDOGH_REPAIR_TESTS_PASSED") == "true"
    diagnosis = {
        "incident_id": "PR-" + os.getenv("GITHUB_REF_NAME", "unknown"),
        "root_cause": "Candidate PR diff is not an operational incident diagnosis.",
        "evidence": ["GitHub pull-request diff " + digest],
        "confidence": "low",
    }
    incident_path = os.getenv("FANDOGH_SENTINEL_INCIDENT_FILE", "")
    if incident_path:
        try:
            from repair_diagnosis import build_repair_diagnosis
            payload = load_sentinel_incident(incident_path)
            if payload:
                diagnosis = build_repair_diagnosis(
                    payload["incident"], payload["run"],
                    jobs=payload.get("jobs", []),
                    log_excerpt=payload.get("log_excerpt", ""),
                )
        except (OSError, ValueError, json.JSONDecodeError) as exc:
            diagnosis = {
                "incident_id": "invalid-sentinel-payload",
                "root_cause": "Sentinel incident payload failed validation.",
                "evidence": [type(exc).__name__],
                "confidence": "low",
            }
    pr_url = build_pull_request_url(
        os.getenv("GITHUB_SERVER_URL", "https://github.com"),
        os.getenv("GITHUB_REPOSITORY", ""),
        os.getenv("GITHUB_PR_NUMBER", ""),
    )
    if os.getenv("GITHUB_EVENT_NAME") == "pull_request" and not incident_path:
        report = build_review_only_report(
            pull_request={"url": pr_url, "base": "main"},
            candidate_diff_sha256=digest,
        )
    else:
        report = build_repair_lifecycle(
            diagnosis=diagnosis,
            proposal={"patch_ref": os.getenv("GITHUB_SHA", ""), "changed_files": changed, "diff": diff},
            validation={"tests": {name: tests_ok for name in REQUIRED_TESTS},
                        "diff_reviewed": os.getenv("FANDOGH_DIFF_REVIEWED") == "true"},
            pull_request={"url": pr_url, "base": "main", "merged": False},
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
