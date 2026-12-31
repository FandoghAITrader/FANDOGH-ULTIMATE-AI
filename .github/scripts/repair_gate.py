#!/usr/bin/env python3
"""Read-only security gate for PR diffs; intended to run from the trusted base branch."""

import hashlib
import json
import os
import re
import subprocess
from pathlib import Path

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
PROTECTED_SECURITY_PATHS = {
    ".github/scripts/repair_gate.py",
    ".github/scripts/repair_lifecycle.py",
    ".github/scripts/execution_watchdog.py",
    ".github/scripts/sentinel_report.py",
    ".github/workflows/pr-security-gate.yml",
    ".github/workflows/repair-lifecycle.yml",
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
    "tests/test_repair_gate.py",
    "tests/test_repair_lifecycle.py",
}


def _raw_has_symlink_or_submodule(diff_raw):
    for line in str(diff_raw or "").splitlines():
        if not line.startswith(":"):
            continue
        fields = line.split()
        if len(fields) < 2:
            continue
        old_mode = fields[0][1:]
        new_mode = fields[1]
        if old_mode in {"120000", "160000"} or new_mode in {"120000", "160000"}:
            return True
    return False


def inspect_candidate(changed_files, diff_text, base_ref="main", diff_summary="", diff_raw=""):
    reasons = []
    if base_ref != "main":
        reasons.append("unsupported_base_ref")
    paths, path_reasons = _safe_paths(changed_files)
    reasons.extend(path_reasons)
    for path in paths:
        if path.lower() in PROTECTED_SECURITY_PATHS:
            reasons.append("protected_security_gate_path:" + path)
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
    return {
        "status": "passed" if not reasons else "blocked",
        "base_ref": base_ref,
        "changed_files": paths,
        "reasons": reasons,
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


def collect_candidate(pr_number, base_ref="main", expected_head_sha=""):
    if base_ref != "main":
        raise ValueError("only the main base branch is allowed")
    if not str(pr_number).isdigit() or int(pr_number) <= 0:
        raise ValueError("a positive pull request number is required")
    if not PINNED_SHA.fullmatch(str(expected_head_sha)):
        raise ValueError("an exact pull request head SHA is required")
    pr_number = int(pr_number)
    remote_pr_ref = f"refs/remotes/origin/pr/{pr_number}"
    _git("fetch", "--no-tags", "origin", base_ref)
    _git(
        "fetch", "--no-tags", "origin",
        f"+refs/pull/{pr_number}/head:{remote_pr_ref}",
    )
    actual_head_sha = _git("rev-parse", remote_pr_ref).strip()
    if actual_head_sha.lower() != str(expected_head_sha).lower():
        raise RuntimeError("pull request head changed during diff inspection")
    comparison = f"origin/{base_ref}...{remote_pr_ref}"
    changed = [
        item for item in _git("diff", "--name-only", "--no-renames", "-z", comparison).split("\0")
        if item
    ]
    diff = _git("diff", "--no-renames", "--no-ext-diff", "--no-color", comparison)
    summary = _git("diff", "--no-renames", "--summary", comparison)
    raw = _git("diff", "--no-renames", "--raw", "--no-abbrev", comparison)
    return changed, diff, summary, raw


def main():
    pr_number = os.getenv("PR_NUMBER", "")
    base_ref = os.getenv("PR_BASE_REF", "")
    head_sha = os.getenv("PR_HEAD_SHA", "")
    try:
        changed, diff, summary, raw = collect_candidate(pr_number, base_ref, head_sha)
        report = inspect_candidate(changed, diff, base_ref, summary, raw)
    except (OSError, RuntimeError, subprocess.SubprocessError, ValueError) as exc:
        report = {
            "status": "blocked",
            "base_ref": base_ref,
            "changed_files": [],
            "reasons": ["candidate_diff_collection_failed:" + type(exc).__name__],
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
            handle.write("- The gate only reads PR diffs; it never checks out or executes candidate code.\n")
            handle.write("- No source patch, merge, PAPER mutation, or exchange order was performed.\n")
    print(json.dumps(report, ensure_ascii=False, sort_keys=True))
    if report["status"] != "passed":
        raise SystemExit(1)


if __name__ == "__main__":
    main()
