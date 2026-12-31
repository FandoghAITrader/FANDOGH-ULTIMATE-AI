"""Read-only failure triage: turn recent failed main-branch Actions runs into repair-ready issues."""
import json
import os
import re
import zipfile
import zlib
from io import BytesIO
import sys
from datetime import datetime, timedelta, timezone
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from watchdog_intelligence import diagnose_failure, is_expected_synthetic_failure

API_ROOT = "https://api.github.com"
LOOKBACK = timedelta(hours=24)
FAILED_CONCLUSIONS = {"failure", "timed_out", "action_required"}
MAX_RUNS = 50
MAX_LOG_JOBS = 20
MAX_LOG_ARCHIVE_BYTES = 4_000_000
MAX_TOTAL_LOG_ARCHIVE_BYTES = 12_000_000
MAX_TOTAL_LOG_BYTES = 250_000
MAX_LOG_FILES = 40
MAX_LOG_FILE_BYTES = 32_000


def api_request(method, path, token, payload=None):
    body = json.dumps(payload).encode("utf-8") if payload is not None else None
    request = Request(
        API_ROOT + path,
        data=body,
        method=method,
        headers={
            "Accept": "application/vnd.github+json",
            "Authorization": "Bearer " + token,
            "X-GitHub-Api-Version": "2022-11-28",
            "Content-Type": "application/json",
            "User-Agent": "FANDOGH-failure-triage",
        },
    )
    with urlopen(request, timeout=20) as response:
        raw = response.read()
    return json.loads(raw.decode("utf-8")) if raw else {}


def parse_timestamp(value):
    if not value:
        return None
    try:
        stamp = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    return stamp.replace(tzinfo=timezone.utc) if stamp.tzinfo is None else stamp


def select_failed_runs(runs, now=None):
    """Select recent completed failures on main; ignore PR/manual/feature runs."""
    now = now or datetime.now(timezone.utc)
    selected = []
    runs = runs if isinstance(runs, list) else []
    for run in runs:
        if not isinstance(run, dict):
            continue
        run_id = run.get("id")
        if not isinstance(run_id, int) or isinstance(run_id, bool) or run_id <= 0:
            continue
        if run.get("head_branch") != "main" or is_expected_synthetic_failure(run):
            continue
        if run.get("status") != "completed":
            continue
        if run.get("conclusion") not in FAILED_CONCLUSIONS:
            continue
        created = parse_timestamp(run.get("created_at"))
        if created is None or created > now or now - created > LOOKBACK:
            continue
        selected.append(run)
    selected.sort(key=lambda item: parse_timestamp(item.get("created_at")), reverse=True)
    return selected



def is_expected_security_review_block(run, log_excerpt):
    """Recognize only a complete, log-proven manual security-review policy block."""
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
        changed_files = report.get("changed_files")
        valid_paths = (
            isinstance(changed_files, list)
            and bool(changed_files)
            and all(
                isinstance(path, str) and path and path == path.strip()
                and not path.startswith("/")
                and "\\\\" not in path
                and ".." not in path.split("/")
                for path in changed_files
            )
        )
        reasons = report.get("reasons")
        valid_reasons = (
            isinstance(reasons, list)
            and bool(reasons)
            and valid_paths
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


def failed_job_summary(jobs_payload):
    """Normalize untrusted API data; malformed jobs/steps are ignored safely."""
    if not isinstance(jobs_payload, dict):
        return []
    raw_jobs = jobs_payload.get("jobs")
    if not isinstance(raw_jobs, list):
        return []
    summaries = []
    for job in raw_jobs[:20]:
        if not isinstance(job, dict) or job.get("conclusion") not in FAILED_CONCLUSIONS:
            continue
        raw_steps = job.get("steps")
        steps = raw_steps if isinstance(raw_steps, list) else []
        safe_steps = [step for step in steps[:50] if isinstance(step, dict)]
        failed_steps = [
            str(step.get("name") or "Unnamed step")[:200]
            for step in safe_steps
            if step.get("conclusion") in FAILED_CONCLUSIONS
        ]
        summaries.append({
            "id": job.get("id") if isinstance(job.get("id"), int) and not isinstance(job.get("id"), bool) else None,
            "name": str(job.get("name") or "Unnamed job")[:200],
            "url": str(job.get("html_url") or "")[:1000],
            "conclusion": job.get("conclusion", "unknown"),
            "failed_steps": failed_steps,
            "steps": [
                {"name": str(step.get("name") or "Unnamed step")[:200],
                 "conclusion": step.get("conclusion", "unknown")}
                for step in safe_steps
            ],
        })
    return summaries

def redact_log_excerpt(value):
    """Bound diagnostic logs and redact common credential/token shapes."""
    text = str(value or "")[-50_000:]
    patterns = (
        # Authorization headers, including quoted values.
        (r"(?i)(authorization\s*:\s*(?:bearer|token)\s+)[\"']?[^\s\"']+[\"']?", r"\1[REDACTED]"),
        # Key/value and JSON-style secrets; consume complete quoted values, including spaces.
        (r'''(?i)((?:token|api[_-]?key|secret|password|client[_-]?secret|access[_-]?token|refresh[_-]?token|bot[_-]?token|private[_-]?key)\s*["']?\s*[:=]\s*)(?:"[^"]*"|'[^']*'|[^\s,;&]+)''', r"\1[REDACTED]"),
        (r"\b(?:gh[pousr]_[A-Za-z0-9_]{20,}|github_pat_[A-Za-z0-9_]{20,})\b", "[REDACTED_GITHUB_TOKEN]"),
        (r"\b[0-9]{6,}:[A-Za-z0-9_-]{20,}\b", "[REDACTED_BOT_TOKEN]"),
        (r"\bAKIA[0-9A-Z]{16}\b", "[REDACTED_AWS_ACCESS_KEY]"),
        (r"\bxox[baprs]-[A-Za-z0-9-]{10,}\b", "[REDACTED_SLACK_TOKEN]"),
        (r"\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\b", "[REDACTED_JWT]"),
        (r"-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z ]*PRIVATE KEY-----", "[REDACTED_PRIVATE_KEY]"),
    )
    for pattern, replacement in patterns:
        text = re.sub(pattern, replacement, text)
    return text[-50_000:]

def _normalized_log_name(value):
    """Normalize archive filenames and step labels for conservative matching."""
    return re.sub(r"[^a-z0-9]+", "", str(value or "").lower())


def _failed_step_labels(job):
    """Return labels for failed steps only; never infer causes from successful-step logs."""
    steps = job.get("steps", []) if isinstance(job, dict) else []
    if not isinstance(steps, list):
        return []
    job_conclusion = job.get("conclusion")
    eligible_step_conclusions = {"failure"}
    if job_conclusion == "timed_out":
        eligible_step_conclusions.add("cancelled")
    elif job_conclusion == "action_required":
        eligible_step_conclusions.add("action_required")
    return [
        _normalized_log_name(step.get("name"))
        for step in steps
        if isinstance(step, dict)
        and step.get("conclusion") in eligible_step_conclusions
        and _normalized_log_name(step.get("name"))
    ]


def fetch_failed_job_log_excerpt(repo, jobs, token):
    """Fetch only failed-job logs under strict per-response and aggregate byte caps."""
    excerpts = []
    total_bytes = 0
    total_archive_bytes = 0
    attempted_jobs = 0
    if not isinstance(jobs, list):
        return ""
    # GitHub may return many successful jobs before a failed one. Scan a
    # bounded page, but cap actual log-download attempts independently.
    for job in jobs[:100]:
        if (attempted_jobs >= MAX_LOG_JOBS
                or total_bytes >= MAX_TOTAL_LOG_BYTES
                or total_archive_bytes >= MAX_TOTAL_LOG_ARCHIVE_BYTES):
            break
        if not isinstance(job, dict) or job.get("conclusion") not in FAILED_CONCLUSIONS:
            continue
        job_id = job.get("id")
        if not isinstance(job_id, int) or isinstance(job_id, bool) or job_id <= 0:
            continue
        request = Request(
            API_ROOT + "/repos/" + repo + "/actions/jobs/" + str(job_id) + "/logs",
            headers={"Accept": "application/vnd.github+json",
                     "Authorization": "Bearer " + token,
                     "X-GitHub-Api-Version": "2022-11-28",
                     "User-Agent": "FANDOGH-failure-triage"},
        )
        failed_step_labels = _failed_step_labels(job)
        if not failed_step_labels:
            continue
        attempted_jobs += 1
        try:
            remaining_archive_bytes = MAX_TOTAL_LOG_ARCHIVE_BYTES - total_archive_bytes
            read_limit = min(MAX_LOG_ARCHIVE_BYTES, remaining_archive_bytes)
            with urlopen(request, timeout=15) as response:
                archive_bytes = response.read(read_limit + 1)
            total_archive_bytes += len(archive_bytes)
            if len(archive_bytes) > read_limit:
                break
            if len(archive_bytes) > MAX_LOG_ARCHIVE_BYTES:
                continue
            with zipfile.ZipFile(BytesIO(archive_bytes)) as archive:
                for name in archive.namelist()[:MAX_LOG_FILES]:
                    normalized_name = _normalized_log_name(name.rsplit("/", 1)[-1])
                    if not any(label in normalized_name for label in failed_step_labels):
                        continue
                    remaining = MAX_TOTAL_LOG_BYTES - total_bytes
                    if remaining <= 0:
                        break
                    per_file_limit = min(MAX_LOG_FILE_BYTES, remaining)
                    with archive.open(name) as handle:
                        raw = handle.read(per_file_limit + 1)
                    raw = raw[:per_file_limit]
                    if not raw:
                        continue
                    label = ("FAILED JOB LOG: " + str(job.get("name") or job_id) + "\n").encode("utf-8")
                    chunk = (label + raw)[:remaining]
                    total_bytes += len(chunk)
                    excerpts.append(chunk.decode("utf-8", errors="replace"))
                    if total_bytes >= MAX_TOTAL_LOG_BYTES:
                        break
        except (HTTPError, URLError, OSError, ValueError, RuntimeError,
                EOFError, zipfile.BadZipFile, zlib.error):
            continue
    redacted = redact_log_excerpt("\n".join(excerpts))
    # Bound encoded bytes, not Unicode code points: malformed UTF-8 can expand
    # after replacement decoding and exceed the raw archive byte budget.
    return redacted.encode("utf-8")[:MAX_TOTAL_LOG_BYTES].decode("utf-8", errors="ignore")

def issue_title(run):
    name = run.get("name") or run.get("path") or "GitHub Actions workflow"
    return f"[AUTO-TRIAGE] {name} failed (run {run.get('id', 'unknown')})"


def issue_body(run, jobs, diagnosis=None):
    lines = [
        "## FANDOGH automated failure triage",
        "",
        "A completed GitHub Actions run on the protected default branch failed.",
        "This report is diagnostic only: it does not edit source files, alter PAPER state,",
        "dispatch trading workflows, or place exchange orders.",
        "",
        "### Run evidence",
        f"- Workflow: {run.get('name', 'unknown')}",
        f"- Run ID: {run.get('id', 'unknown')}",
        f"- Event: {run.get('event', 'unknown')}",
        f"- Branch: {run.get('head_branch', 'unknown')}",
        f"- Commit: {run.get('head_sha', 'unknown')}",
        f"- Conclusion: {run.get('conclusion', 'unknown')}",
        f"- Created: {run.get('created_at', 'unknown')}",
        f"- Run logs: {run.get('html_url', 'not available')}",
        "",
        "### Failed jobs and steps",
    ]
    if not jobs:
        lines.append("- GitHub did not return failed job details; inspect the run logs above.")
    for job in jobs:
        lines.append(f"- **{job['name']}** — {job['conclusion']}")
        if job["url"]:
            lines.append(f"  - Job details: {job['url']}")
        if job["failed_steps"]:
            for step in job["failed_steps"]:
                lines.append(f"  - Failed step: {step}")
        else:
            lines.append("  - No failed step metadata was provided.")
    diagnosis = diagnosis or diagnose_failure(run, jobs)
    lines.extend([
        "",
        "### Evidence-based diagnostic hypothesis",
        f"- Category: **{diagnosis['category']}**",
        f"- Heuristic confidence: **{diagnosis['confidence']}** (not a probability)",
        f"- Evidence: {', '.join(diagnosis['evidence']) if diagnosis['evidence'] else 'No specific signature found; manual log review required.'}",
        f"- Recommended next step: {diagnosis['recommended_action']}",
        "- This is a diagnostic hypothesis, not a confirmed root cause.",
        "",
        "### Repair preparation checklist",
        "- [ ] Open the failed job logs and capture the first actionable exception.",
        "- [ ] Identify the smallest source/test/workflow change that addresses the evidence.",
        "- [ ] Add a regression test that fails before the fix and passes after it.",
        "- [ ] Run the focused test, full regression suite, and full project suite.",
        "- [ ] Confirm Toobit USDT Perpetual-only data boundaries and PAPER-only execution remain intact.",
        "- [ ] Submit a Pull Request; do not merge a repair that fails required checks.",
        "",
        "### Safety gate",
        "No automatic source-code patch or merge was attempted. Any repair must remain PAPER-only",
        "and must never enable live orders or Spot market data.",
    ])
    return "\n".join(lines)


def triage_failures(repo, token, now=None):
    query = urlencode({"branch": "main", "per_page": MAX_RUNS})
    payload = api_request(
        "GET", f"/repos/{repo}/actions/runs?{query}", token
    )
    workflow_runs = payload.get("workflow_runs", []) if isinstance(payload, dict) else []
    failed = select_failed_runs(workflow_runs, now=now)
    existing_payload = api_request(
        "GET", f"/repos/{repo}/issues?state=all&per_page=100", token
    )
    existing_items = existing_payload if isinstance(existing_payload, list) else []
    existing_titles = {
        item.get("title") for item in existing_items
        if isinstance(item, dict)
        and isinstance(item.get("title"), str)
        and not item.get("pull_request")
    }
    created = []
    skipped = []
    policy_blocks = []
    for run in failed:
        title = issue_title(run)
        if title in existing_titles:
            skipped.append(run.get("id"))
            continue
        jobs_payload = api_request(
            "GET", f"/repos/{repo}/actions/runs/{run['id']}/jobs?per_page=100", token
        )
        jobs = failed_job_summary(jobs_payload)
        log_excerpt = fetch_failed_job_log_excerpt(repo, jobs, token)
        policy_report = is_expected_security_review_block(run, log_excerpt)
        if policy_report:
            # Keep the required PR check blocked; suppress only the duplicate
            # operational triage issue after complete trusted-log verification.
            policy_blocks.append({
                "run_id": run.get("id"),
                "diff_sha256": policy_report["diff_sha256"],
            })
            continue
        diagnosis = diagnose_failure(run, jobs, log_excerpt)
        issue = api_request(
            "POST", f"/repos/{repo}/issues", token,
            {"title": title, "body": issue_body(run, jobs, diagnosis)},
        )
        issue_url = issue.get("html_url", "") if isinstance(issue, dict) else ""
        created.append({
            "run_id": run.get("id"),
            "workflow": run.get("name", "unknown"),
            "commit": run.get("head_sha", ""),
            "issue_url": issue_url,
            "diagnosis": diagnosis,
            "failed_jobs": jobs,
            "repair_status": "PROPOSAL_ONLY",
        })
        existing_titles.add(title)
    return {
        "selected": len(failed),
        "created": created,
        "already_reported": skipped,
        "policy_blocks": policy_blocks,
    }


def main():
    result = triage_failures(
        os.environ["GITHUB_REPOSITORY"], os.environ["GITHUB_TOKEN"]
    )
    report = {
        "project": "FANDOGH ULTIMATE AI",
        "mode": "READ_ONLY_REPAIR_PREPARATION",
        "selected_failures": result["selected"],
        "prepared": result["created"],
        "already_reported_run_ids": result["already_reported"],
        "verified_security_policy_block_run_ids": [item["run_id"] for item in result["policy_blocks"]],
        "source_changes_created": False,
        "pull_requests_created": False,
        "merges_performed": False,
        "paper_state_mutated": False,
        "exchange_orders_accessed": False,
    }
    with open("repair-preparation-report.json", "w", encoding="utf-8") as report_file:
        json.dump(report, report_file, ensure_ascii=False, indent=2, sort_keys=True)
    summary_path = os.getenv("GITHUB_STEP_SUMMARY")
    if summary_path:
        with open(summary_path, "a", encoding="utf-8") as summary_file:
            summary_file.write("# FANDOGH repair preparation\n\n")
            summary_file.write(
                f"- Recent main-branch failures selected: {result['selected']}\n"
            )
            summary_file.write(
                f"- New diagnostic issues prepared: {len(result['created'])}\n"
            )
            summary_file.write(
                "- Mode: read-only diagnosis; no source patch, PR, merge, PAPER mutation, or exchange order.\n"
            )
            for item in result["created"]:
                summary_file.write(
                    f"- Run {item['run_id']}: **{item['diagnosis']['category']}** "
                    f"({item['diagnosis']['confidence']} heuristic) — {item['issue_url']}\n"
                )
    print(json.dumps(report, ensure_ascii=False, sort_keys=True))


if __name__ == "__main__":
    try:
        main()
    except (KeyError, ValueError, HTTPError, URLError, OSError) as error:
        print("FANDOGH failure triage failed: " + type(error).__name__, file=sys.stderr)
        raise
