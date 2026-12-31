#!/usr/bin/env python3
"""Read-only PR diff security gate; run from trusted main after CI completes."""

import hashlib
import json
import os
import re
import subprocess
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlparse
from urllib.request import Request, urlopen

from repair_lifecycle import MAX_DIFF_CHARS, UNSAFE_DIFF_PATTERNS, _safe_paths

ACTION_LINE = re.compile(r"^\+\s*uses:\s*([^\s]+)", re.IGNORECASE)
PINNED_SHA = re.compile(r"^[0-9a-f]{40}$", re.IGNORECASE)
WORKFLOW_WRITE_PERMISSION = re.compile(
    r"""(?im)^\+\s*(?:permissions:\s*(?:write-all|\{[^}]*["']?(?:actions|attestations|checks|contents|deployments|discussions|id-token|issues|packages|pages|pull-requests|repository-projects|security-events|statuses)["']?\s*:\s*["']?write["']?)|["']?(?:actions|attestations|checks|contents|deployments|discussions|id-token|issues|packages|pages|pull-requests|repository-projects|security-events|statuses)["']?\s*:\s*["']?write["']?)"""
)
SYMLINK_OR_SUBMODULE = re.compile(
    r"(?m)^\s*(?:create|delete) mode (?:120000|160000)\b|^\s*mode change \d{6} => (?:120000|160000)\b"
)
BINARY_DIFF = re.compile(r"(?m)^binary files .+ differ$")
NON_OVERRIDEABLE_SECURITY_PATHS = {
    ".github/scripts/repair_gate.py",
    ".github/scripts/repair_lifecycle.py",
    ".github/workflows/pr-security-gate.yml",
    ".github/workflows/repair-lifecycle.yml",
    "tests/test_repair_gate.py",
    "tests/test_repair_lifecycle.py",
}
REVIEW_REQUIRED_PATHS = {
    ".github/scripts/execution_watchdog.py",
    ".github/scripts/sentinel_report.py",
    ".github/workflows/full_project_tests.yml",
    ".github/workflows/regression.yml",
    ".github/workflows/dependency_security_audit.yml",
    ".github/workflows/run.yml",
    ".github/workflows/execution-watchdog.yml",
    ".github/workflows/paper_watchdog.yml",
    ".github/workflows/archive-toobit-history.yml",
    ".github/workflows/archive-toobit-orderbook.yml",
    ".github/workflows/toobit-archive-integrity-audit.yml",
    ".github/workflows/sentinel-x.yml",
    ".github/workflows/sentinel-failure-handoff-e2e.yml",
    "paper_watchdog.py",
    "state_store.py",
    "durable_notification_dispatch.py",
}


def _raw_has_symlink_or_submodule(diff_raw):
    for line in str(diff_raw or "").splitlines():
        if not line.startswith(":"):
            continue
        fields = line.split()
        if len(fields) < 2:
            continue
        if fields[0][1:] in {"120000", "160000"} or fields[1] in {"120000", "160000"}:
            return True
    return False


def inspect_candidate(changed_files, diff_text, base_ref="main", diff_summary="", diff_raw=""):
    reasons = []
    warnings = []
    if base_ref != "main":
        reasons.append("unsupported_base_ref")
    paths, path_reasons = _safe_paths(changed_files)
    reasons.extend(path_reasons)
    for path in paths:
        normalized = path.lower()
        if normalized in NON_OVERRIDEABLE_SECURITY_PATHS:
            reasons.append("non_overrideable_security_gate_path:" + path)
        elif normalized.startswith(".github/workflows/") or normalized in REVIEW_REQUIRED_PATHS:
            reasons.append("manual_security_review_required:" + path)
    if not paths:
        reasons.append("no_changed_files")
    if not isinstance(diff_text, str) or not diff_text.strip():
        reasons.append("missing_candidate_diff")
        diff_text = ""
    if len(diff_text) > MAX_DIFF_CHARS:
        reasons.append("diff_too_large")
    lowered = diff_text.lower()
    for marker, pattern in UNSAFE_DIFF_PATTERNS:
        if pattern.search(lowered):
            reasons.append("unsafe_execution_marker:" + marker)
    if WORKFLOW_WRITE_PERMISSION.search(diff_text):
        reasons.append("workflow_permission_escalation")
    for line in diff_text.splitlines():
        if not line.startswith("+") or line.startswith("+++"):
            continue
        match = ACTION_LINE.match(line)
        if not match:
            continue
        reference = match.group(1)
        if reference.startswith("./"):
            continue
        if reference.startswith("docker://"):
            if not re.search(r"@sha256:[0-9a-f]{64}$", reference, re.IGNORECASE):
                reasons.append("mutable_docker_action_reference:" + reference[:180])
            continue
        if "@" not in reference:
            reasons.append("unpinned_github_action_reference:" + reference[:180])
            continue
        revision = reference.rsplit("@", 1)[1]
        if not PINNED_SHA.fullmatch(revision):
            reasons.append("mutable_github_action_reference:" + reference[:180])
    if SYMLINK_OR_SUBMODULE.search(str(diff_summary or "")) or _raw_has_symlink_or_submodule(diff_raw):
        reasons.append("symlink_or_submodule_change")
    if "git binary patch" in lowered or BINARY_DIFF.search(lowered):
        reasons.append("binary_diff_not_reviewable")
    reasons = list(dict.fromkeys(reasons))
    warnings = list(dict.fromkeys(warnings))
    return {
        "status": "passed" if not reasons else "blocked",
        "base_ref": base_ref,
        "changed_files": paths,
        "reasons": reasons,
        "warnings": warnings,
        "diff_sha256": hashlib.sha256(diff_text.encode("utf-8")).hexdigest(),
        "automatic_merge": False,
        "paper_only": True,
        "exchange_orders": False,
    }


def _git(*args):
    result = subprocess.run(
        ["git", *args], check=True, text=True, capture_output=True, timeout=60
    )
    return result.stdout


def collect_candidate(pr_number, base_ref="main", expected_head_sha="", expected_base_sha=""):
    """Inspect the immutable base/head snapshots carried by the workflow_run event."""
    if base_ref != "main":
        raise ValueError("only the main base branch is allowed")
    if not str(pr_number).isdigit() or int(pr_number) <= 0:
        raise ValueError("a positive pull request number is required")
    if not PINNED_SHA.fullmatch(str(expected_head_sha)):
        raise ValueError("an exact pull request head SHA is required")
    if not PINNED_SHA.fullmatch(str(expected_base_sha)):
        raise ValueError("an exact pull request base SHA is required")
    pr_number = int(pr_number)
    base_ref_name = f"refs/remotes/origin/fandogh-pr/{pr_number}/base"
    head_ref_name = f"refs/remotes/origin/fandogh-pr/{pr_number}/head"
    # Fetch the exact event SHAs, not the moving main or refs/pull/N/head names.
    # This prevents a newer push from making an older workflow_run fail its gate.
    _git("fetch", "--no-tags", "--depth=1", "origin",
         f"{expected_base_sha}:{base_ref_name}")
    _git("fetch", "--no-tags", "--depth=1", "origin",
         f"{expected_head_sha}:{head_ref_name}")
    actual_base_sha = _git("rev-parse", base_ref_name).strip()
    actual_head_sha = _git("rev-parse", head_ref_name).strip()
    if actual_base_sha.lower() != str(expected_base_sha).lower():
        raise RuntimeError("pull request base snapshot mismatch during diff inspection")
    if actual_head_sha.lower() != str(expected_head_sha).lower():
        raise RuntimeError("pull request head snapshot mismatch during diff inspection")
    # Two-dot diff is intentional: compare exactly the base and head snapshots
    # supplied by GitHub for this event; do not recalculate against a moving main.
    comparison = f"{base_ref_name} {head_ref_name}"
    changed = [
        item for item in _git("diff", "--name-only", "--no-renames", "-z", comparison).split("\0")
        if item
    ]
    diff = _git("diff", "--no-renames", "--no-ext-diff", "--no-textconv", "--no-color", comparison)
    summary = _git("diff", "--no-renames", "--summary", comparison)
    raw = _git("diff", "--no-renames", "--raw", "--no-abbrev", comparison)
    return changed, diff, summary, raw


def publish_check_run(report, token, repository, pr_number, head_sha, details_url=""):
    """Create or update a single required check on the exact PR head commit."""
    if (
        not token
        or not isinstance(repository, str)
        or "/" not in repository
        or not str(pr_number).isdigit()
        or not PINNED_SHA.fullmatch(str(head_sha))
    ):
        return False
    external_id = f"fandogh-pr-security:{int(pr_number)}:{head_sha}"
    api_base = f"https://api.github.com/repos/{repository}"
    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "FANDOGH-PR-Security-Gate",
    }
    try:
        query_url = (
            f"{api_base}/commits/{head_sha}/check-runs"
            "?check_name=FANDOGH%20Pull%20Request%20Security%20Gate&per_page=100"
        )
        with urlopen(Request(query_url, headers=headers, method="GET"), timeout=20) as response:
            existing_data = json.loads(response.read().decode("utf-8"))
        existing = next(
            (
                item for item in existing_data.get("check_runs", [])
                if item.get("external_id") == external_id
            ),
            None,
        )
        conclusion = "success" if report.get("status") == "passed" else "failure"
        reasons = report.get("reasons") or []
        warnings = report.get("warnings") or []
        summary = (
            f"Inspected {len(report.get('changed_files') or [])} changed files "
            f"using trusted main-branch code. Decision: {report.get('status')}. "
            "Candidate code was not checked out or executed."
        )
        detail_lines = [f"- {reason}" for reason in reasons]
        detail_lines.extend(f"- Warning: {warning}" for warning in warnings)
        detail_lines.append(f"- Diff SHA-256: {report.get('diff_sha256', '')}")
        payload = {
            "name": "FANDOGH Pull Request Security Gate",
            "head_sha": head_sha,
            "external_id": external_id,
            "status": "completed",
            "conclusion": conclusion,
            "output": {
                "title": "PR diff security scan passed" if conclusion == "success" else "PR diff security scan blocked",
                "summary": summary,
                "text": "\n".join(detail_lines)[:12000],
            },
        }
        parsed_details = urlparse(details_url) if isinstance(details_url, str) else None
        if parsed_details and parsed_details.scheme == "https" and parsed_details.hostname == "github.com":
            payload["details_url"] = details_url
        if existing:
            payload.pop("head_sha", None)
            endpoint = f"{api_base}/check-runs/{existing['id']}"
            method = "PATCH"
        else:
            endpoint = f"{api_base}/check-runs"
            method = "POST"
        request = Request(
            endpoint,
            data=json.dumps(payload).encode("utf-8"),
            headers={**headers, "Content-Type": "application/json"},
            method=method,
        )
        with urlopen(request, timeout=20) as response:
            response.read()
        return True
    except (HTTPError, URLError, OSError, ValueError, KeyError, TypeError):
        return False


def main():
    pr_number = os.getenv("PR_NUMBER", "")
    base_ref = os.getenv("PR_BASE_REF", "")
    head_sha = os.getenv("PR_HEAD_SHA", "")
    base_sha = os.getenv("PR_BASE_SHA", "")
    try:
        changed, diff, summary, raw = collect_candidate(
            pr_number, base_ref, head_sha, base_sha
        )
        report = inspect_candidate(changed, diff, base_ref, summary, raw)
    except (OSError, RuntimeError, subprocess.SubprocessError, ValueError) as exc:
        report = {
            "status": "blocked",
            "base_ref": base_ref,
            "changed_files": [],
            "reasons": ["candidate_diff_collection_failed:" + type(exc).__name__],
            "warnings": [],
            "diff_sha256": "",
            "automatic_merge": False,
            "paper_only": True,
            "exchange_orders": False,
        }
    Path("repair-validation-report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    summary_path = os.getenv("GITHUB_STEP_SUMMARY")
    if summary_path:
        with open(summary_path, "a", encoding="utf-8") as handle:
            handle.write("# FANDOGH pull-request security gate\n\n")
            handle.write(f"- Decision: **{report['status']}**\n")
            handle.write(f"- Changed files reviewed: **{len(report['changed_files'])}**\n")
            for reason in report["reasons"]:
                handle.write(f"- Block: {reason}\n")
            for warning in report.get("warnings", []):
                handle.write(f"- Warning: {warning}\n")
            handle.write("- The gate only reads PR diffs; it never checks out or executes candidate code.\n")
            handle.write("- No source patch, merge, PAPER mutation, or exchange order was performed.\n")
    print(json.dumps(report, ensure_ascii=False, sort_keys=True))
    published = publish_check_run(
        report,
        os.getenv("GITHUB_TOKEN", ""),
        os.getenv("GITHUB_REPOSITORY", ""),
        pr_number,
        head_sha,
        os.getenv("SECURITY_RUN_URL", ""),
    )
    if not published:
        print("failed to publish the PR security check run")
        raise SystemExit(2)
    if report["status"] != "passed":
        raise SystemExit(1)


if __name__ == "__main__":
    main()
