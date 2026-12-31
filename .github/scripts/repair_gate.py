#!/usr/bin/env python3
"""Fail-closed, read-only security gate for every pull-request diff."""

import hashlib
import json
import os
import re
import subprocess
from pathlib import Path

from repair_lifecycle import MAX_DIFF_CHARS, UNSAFE_DIFF_PATTERNS, _safe_paths

ACTION_LINE = re.compile(r"^\+\s*uses:\s*([^\s]+)", re.IGNORECASE)
PINNED_SHA = re.compile(r"^[0-9a-f]{40}$", re.IGNORECASE)


def inspect_candidate(changed_files, diff_text, tests_passed, base_ref="main", diff_summary=""):
    reasons = []
    if base_ref != "main":
        reasons.append("unsupported_base_ref")
    paths, path_reasons = _safe_paths(changed_files)
    reasons.extend(path_reasons)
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
    for line in diff_text.splitlines():
        if not line.startswith("+") or line.startswith("+++"):
            continue
        match = ACTION_LINE.match(line)
        if not match:
            continue
        reference = match.group(1)
        if "@" in reference:
            revision = reference.rsplit("@", 1)[1]
            if not PINNED_SHA.fullmatch(revision):
                reasons.append("mutable_github_action_reference:" + reference[:180])
    summary = str(diff_summary or "").lower()
    if "120000" in summary or "160000" in summary:
        reasons.append("symlink_or_submodule_change")
    if any(line.startswith(("GIT binary patch", "Binary files ")) for line in diff_text.splitlines()):
        reasons.append("binary_diff_not_reviewable")
    if tests_passed is not True:
        reasons.append("required_tests_not_confirmed_passing")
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


def collect_candidate(base_ref="main"):
    if base_ref != "main":
        raise ValueError("only the main base branch is allowed")
    _git("fetch", "--no-tags", "origin", base_ref)
    comparison = "origin/" + base_ref + "...HEAD"
    changed = [item for item in _git("diff", "--name-only", "-z", comparison).split("\0") if item]
    diff = _git("diff", "--no-ext-diff", "--no-color", comparison)
    summary = _git("diff", "--summary", comparison)
    return changed, diff, summary


def main():
    base_ref = os.getenv("FANDOGH_REPAIR_BASE", "main")
    tests_passed = os.getenv("FANDOGH_REPAIR_TESTS_PASSED") == "true"
    try:
        changed, diff, summary = collect_candidate(base_ref)
        report = inspect_candidate(changed, diff, tests_passed, base_ref, summary)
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
            handle.write("- No source patch, merge, PAPER mutation, or exchange order was performed.\n")
    print(json.dumps(report, ensure_ascii=False, sort_keys=True))
    if report["status"] != "passed":
        raise SystemExit(1)


if __name__ == "__main__":
    main()
