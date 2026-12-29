"""Fail-closed validation gate for proposed FANDOGH repairs.

This module validates a candidate diff; it does not generate patches, merge PRs,
change PAPER state, access exchange APIs, or place/cancel orders.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import PurePosixPath

BLOCKED_PATH_PARTS = {
    ".env", "secrets", "credentials", "live_trading", "exchange_orders",
}
BLOCKED_DIFF_MARKERS = (
    "create_" + "order(",
    "place_" + "order(",
    "cancel_" + "order(",
    "modify_" + "order(",
    "enable_live_" + "trading",
    "LIVE_TRADING " + "= TRUE",
    "LIVE_MODE " + "= TRUE",
    "POST /api/v1/" + "order",
    "/api/v1/" + "order",
    "spot_" + "market",
    "spot_" + "data",
)
ALLOWED_BASES = {"main"}
MAX_DIFF_CHARS = 500_000


def _normalise_path(path: str) -> str:
    value = str(path or "").replace("\\\\", "/").strip();
    while value.startswith("./"):
        value = value[2:]
    return value.lower()


def inspect_candidate(changed_files, diff_text, tests_passed, base_ref="main"):
    """Return a deterministic fail-closed decision and explicit rejection reasons."""
    reasons = []
    files = sorted({_normalise_path(path) for path in (changed_files or []) if path})
    if base_ref not in ALLOWED_BASES:
        reasons.append("base_branch_not_allowlisted")
    if not files:
        reasons.append("no_changed_files_detected")
    if not isinstance(diff_text, str) or not diff_text.strip():
        reasons.append("empty_or_missing_diff")
        diff_text = ""
    if len(diff_text) > MAX_DIFF_CHARS:
        reasons.append("diff_exceeds_size_limit")

    for path in files:
        parts = set(PurePosixPath(path).parts)
        if any(part in BLOCKED_PATH_PARTS for part in parts):
            reasons.append("protected_path:" + path)
        if path.endswith((".pem", ".key", ".p12", ".pfx")):
            reasons.append("credential_or_key_file:" + path)

    lowered_diff = diff_text.lower()
    for marker in BLOCKED_DIFF_MARKERS:
        if marker.lower() in lowered_diff:
            reasons.append("unsafe_execution_marker:" + marker)

    if tests_passed is not True:
        reasons.append("required_tests_not_confirmed_passing")

    reasons = list(dict.fromkeys(reasons))
    return {
        "decision": "PASS" if not reasons else "REJECT",
        "reasons": reasons,
        "changed_files": files,
        "tests_passed": tests_passed is True,
        "base_ref": base_ref,
        "paper_only_required": True,
        "live_orders_allowed": False,
        "paper_state_mutation_allowed": False,
        "automatic_merge": False,
        "validator_is_not_patch_generator": True,
    }


def git_candidate(base_ref):
    """Read the candidate diff from git; no repository writes are performed."""
    subprocess.run(
        ["git", "fetch", "origin", base_ref, "--quiet"],
        check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
    )
    changed = subprocess.run(
        ["git", "diff", "--name-only", f"origin/{base_ref}...HEAD"],
        check=True, capture_output=True, text=True,
    ).stdout.splitlines()
    diff = subprocess.run(
        ["git", "diff", "--no-ext-diff", f"origin/{base_ref}...HEAD"],
        check=True, capture_output=True, text=True,
    ).stdout
    return changed, diff


def main():
    base_ref = os.getenv("FANDOGH_REPAIR_BASE", "main")
    tests_passed = os.getenv("FANDOGH_TESTS_PASSED") == "true"
    changed, diff = git_candidate(base_ref)
    report = inspect_candidate(changed, diff, tests_passed, base_ref)
    with open("repair-validation-report.json", "w", encoding="utf-8") as handle:
        json.dump(report, handle, ensure_ascii=False, indent=2, sort_keys=True)
    summary = os.getenv("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as handle:
            handle.write("# FANDOGH repair validation\\n\\n")
            handle.write(f"- Decision: **{report['decision']}**\\n")
            handle.write(f"- Tests passed: **{report['tests_passed']}**\\n")
            handle.write("- Automatic merge: **disabled**\\n")
            handle.write("- Live orders / PAPER mutation: **prohibited**\\n")
            for reason in report["reasons"]:
                handle.write(f"- Rejection: `{reason}`\\n")
    print(json.dumps(report, ensure_ascii=False, sort_keys=True))
    if report["decision"] != "PASS":
        raise SystemExit(1)


if __name__ == "__main__":
    try:
        main()
    except (OSError, subprocess.CalledProcessError) as error:
        print("FANDOGH repair validation failed closed: " + type(error).__name__, file=sys.stderr)
        raise SystemExit(2)
