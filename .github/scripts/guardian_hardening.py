"""Fail-closed Sentinel handoff verification and lifecycle outcome attestation.

This helper only validates evidence and annotates reports. It never repairs code,
changes PAPER state, calls exchange APIs, dispatches workflows, or merges PRs.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from repair_lifecycle import load_sentinel_incident

REQUIRED_SAFETY = {
    "paper_only": True,
    "toobit_usdt_perpetual_only": True,
    "spot_data_allowed": False,
    "exchange_order_access": False,
    "source_patch_auto_applied": False,
    "automatic_pr_merge": False,
    "automatic_rollback": False,
}


def verify_incident_evidence(path: str) -> dict:
    """Require a valid, bounded incident envelope; missing/invalid evidence raises."""
    candidate = Path(path)
    if not candidate.is_file() or candidate.stat().st_size == 0:
        raise ValueError("Required Sentinel incident evidence is missing or empty.")
    payload = load_sentinel_incident(str(candidate))
    return {
        "valid": True,
        "run_id": payload["run"]["id"],
        "conclusion": payload["run"]["conclusion"],
        "job_count": len(payload.get("jobs", [])),
        "log_excerpt_present": bool(payload.get("log_excerpt")),
    }


def build_execution_attestation(event_name: str, upstream_name: str,
                                tests_passed: bool, evidence_required: bool,
                                evidence: dict | None) -> dict:
    """Separate CI execution outcome from the independent repair lifecycle gate."""
    valid_evidence = bool(isinstance(evidence, dict) and evidence.get("valid") is True)
    if evidence_required and not valid_evidence:
        raise ValueError("Required Sentinel evidence was not validated.")
    if not tests_passed:
        execution_status = "failed"
    elif evidence_required and valid_evidence:
        execution_status = "passed_with_verified_incident_evidence"
    else:
        execution_status = "passed"
    return {
        "event": event_name or "unknown",
        "upstream_workflow": upstream_name or "unknown",
        "tests_passed": bool(tests_passed),
        "incident_evidence_required": bool(evidence_required),
        "incident_evidence": evidence or {"valid": False, "reason": "not_required"},
        "execution_status": execution_status,
        "repair_lifecycle_is_separate": True,
    }


def annotate_report(report_path: str, event_name: str, upstream_name: str,
                    tests_passed: bool, evidence_required: bool,
                    evidence_path: str = "") -> dict:
    """Annotate an existing lifecycle report and preserve fail-closed safety."""
    path = Path(report_path)
    if not path.is_file():
        raise ValueError("Lifecycle report is missing.")
    report = json.loads(path.read_text(encoding="utf-8"))
    evidence = verify_incident_evidence(evidence_path) if evidence_path else None
    attestation = build_execution_attestation(
        event_name, upstream_name, tests_passed, evidence_required, evidence
    )
    safety = report.get("safety")
    if not isinstance(safety, dict) or any(safety.get(k) is not v for k, v in REQUIRED_SAFETY.items()):
        raise ValueError("Lifecycle report violates a mandatory safety invariant.")
    report["execution"] = attestation
    report["repair_lifecycle_status"] = report.get("lifecycle_status", "unknown")
    report["status_semantics"] = (
        "execution_status describes workflow/test/evidence execution; "
        "repair_lifecycle_status describes diagnosis, proposal, validation, human review, "
        "and post-repair monitoring. A passed execution does not mean a repair is complete."
    )
    path.write_text(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True) + "\\n",
                    encoding="utf-8")
    return report


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--mode", choices=("verify", "annotate"), required=True)
    parser.add_argument("--path", default="sentinel-incident.json")
    parser.add_argument("--report", default="repair-lifecycle-report.json")
    parser.add_argument("--event", default="")
    parser.add_argument("--upstream", default="")
    parser.add_argument("--tests-passed", action="store_true")
    parser.add_argument("--evidence-required", action="store_true")
    args = parser.parse_args()
    if args.mode == "verify":
        print(json.dumps(verify_incident_evidence(args.path), sort_keys=True))
        return
    report = annotate_report(
        args.report, args.event, args.upstream, args.tests_passed,
        args.evidence_required, args.path if args.evidence_required else "",
    )
    execution = report["execution"]
    summary = Path("GITHUB_STEP_SUMMARY")
    import os
    summary_path = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary_path:
        with open(summary_path, "a", encoding="utf-8") as handle:
            handle.write("## Guardian outcome\n")
            handle.write(f"- Workflow execution: **{execution['execution_status']}**\n")
            handle.write(f"- Repair lifecycle: **{report['repair_lifecycle_status']}**\n")
            handle.write("- A green workflow does not imply a completed repair.\n")
    print(json.dumps({
        "execution_status": execution["execution_status"],
        "repair_lifecycle_status": report["repair_lifecycle_status"],
    }, sort_keys=True))


if __name__ == "__main__":
    main()
