"""Read-only GitHub Actions watchdog for the FANDOGH PAPER scan workflow."""
import json
import os
import re
import sys
import time
import zipfile
import zlib
from io import BytesIO
from datetime import datetime, timedelta, timezone
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from watchdog_intelligence import diagnose_failure, assess_operational_risk, collect_independent_incidents, is_expected_synthetic_failure
from sentinel_report import apply_orderbook_quality, build_checks, build_collection_checks, fetch_orderbook_quality_report
from watchdog_supervisor import build_supervisor_report

WORKFLOW_NAME = "FANDOGH ULTIMATE AI"
HEARTBEAT_WORKFLOW_NAMES = {
    WORKFLOW_NAME,
    "FANDOGH SENTINEL X",
    "Toobit Low-Timeframe Candle Archive",
    "Toobit Perpetual Order Book Archive",
}
WORKFLOW_FILE = "run.yml"
ARCHIVE_WORKFLOW_NAME = "Toobit Low-Timeframe Candle Archive"
ARCHIVE_WORKFLOW_FILE = "archive-toobit-history.yml"
ARCHIVE_STALE_AFTER = timedelta(minutes=35)
ARCHIVE_RECOVERY_COOLDOWN = timedelta(minutes=10)
ORDERBOOK_WORKFLOW_NAME = "Toobit Perpetual Order Book Archive"
ORDERBOOK_WORKFLOW_FILE = "archive-toobit-orderbook.yml"
ORDERBOOK_STALE_AFTER = timedelta(minutes=8)
ORDERBOOK_RECOVERY_COOLDOWN = timedelta(minutes=5)
ALERT_TITLE = "[WATCHDOG] FANDOGH scheduled scans need attention"
ACTIONABLE_FAILURE_CONCLUSIONS = {"failure", "timed_out", "action_required"}
MAX_LOG_JOBS = 20
MAX_LOG_ARCHIVE_BYTES = 4_000_000
MAX_TOTAL_LOG_ARCHIVE_BYTES = 12_000_000
MAX_TOTAL_LOG_BYTES = 250_000
MAX_LOG_FILES = 40
MAX_LOG_FILE_BYTES = 32_000


def is_actionable_workflow_failure(run):
    """Exclude controlled Sentinel E2E failures; retain real actionable failures."""
    return (
        isinstance(run, dict)
        and not is_expected_synthetic_failure(run)
        and run.get("status") == "completed"
        and run.get("conclusion") in ACTIONABLE_FAILURE_CONCLUSIONS
    )

STALE_AFTER = timedelta(minutes=20)
API_ROOT = "https://api.github.com"
TELEGRAM_DELIVERY_MARKER = "<!-- fandogh-telegram-alert-delivered -->"


def parse_timestamp(value):
    if not value:
        return None
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None


def _workflow_runs(payload):
    """Normalize untrusted Actions API payloads to a list of run objects."""
    if not isinstance(payload, dict):
        return []
    runs = payload.get("workflow_runs")
    if not isinstance(runs, list):
        return []
    return [run for run in runs if isinstance(run, dict)]


def should_ignore_workflow_run_event(event_payload):
    """Ignore only unrelated or non-main workflow completions, not their trigger type.

    Push and manual completions may trigger a health scan, but they must never
    be treated as scheduled heartbeats by the schedule-specific evaluators.
    """
    if not isinstance(event_payload, dict):
        return True
    event_run = event_payload.get("workflow_run", {})
    if not isinstance(event_run, dict):
        return True
    return (
        event_run.get("name") not in HEARTBEAT_WORKFLOW_NAMES
        or event_run.get("head_branch", "main") != "main"
    )


def scheduled_runs_with_event(scheduled_runs, event_name, event_payload):
    """Include the triggering scheduled run without trusting event delivery order."""
    runs = [run for run in scheduled_runs if isinstance(run, dict)] if isinstance(scheduled_runs, list) else []
    event_payload = event_payload if isinstance(event_payload, dict) else {}
    if event_name != "workflow_run":
        return runs

    event_run = event_payload.get("workflow_run", {})
    if not isinstance(event_run, dict):
        return runs
    if (
        event_run.get("name") != WORKFLOW_NAME
        or event_run.get("event") != "schedule"
    ):
        return runs

    event_id = event_run.get("id")
    if event_id is not None:
        runs = [item for item in runs if item.get("id") != event_id]
    runs.append(event_run)
    return runs


def evaluate_event(event_name, event_payload, scheduled_runs, now=None):
    """Return incident details for the newest scheduled run, or None if healthy."""
    now = now or datetime.now(timezone.utc)
    event_payload = event_payload if isinstance(event_payload, dict) else {}
    if event_name == "workflow_run":
        run = event_payload.get("workflow_run", {})
        if not isinstance(run, dict):
            return None
        if (
            run.get("name") not in HEARTBEAT_WORKFLOW_NAMES
            or run.get("event") != "schedule"
            or run.get("head_branch", "main") != "main"
            or run.get("conclusion") == "cancelled"
        ):
            return None

    scheduled_runs = scheduled_runs_with_event(scheduled_runs, event_name, event_payload)

    candidates = [
        item for item in (scheduled_runs if isinstance(scheduled_runs, list) else [])
        if isinstance(item, dict) and item.get("name") == WORKFLOW_NAME
        and item.get("event") == "schedule"
        and item.get("head_branch", "main") == "main"
        and item.get("conclusion") != "cancelled"
    ]
    candidates.sort(
        key=lambda item: parse_timestamp(item.get("created_at"))
        or datetime.min.replace(tzinfo=timezone.utc),
        reverse=True,
    )
    latest = candidates[0] if candidates else None
    if latest is None:
        repo = os.getenv("GITHUB_REPOSITORY", "FandoghAITrader/FANDOGH-ULTIMATE-AI")
        return {
            "kind": "missing_schedule", "run_id": None, "created_at": None,
            "conclusion": "no scheduled runs found",
            "url": f"https://github.com/{repo}/actions/workflows/{WORKFLOW_FILE}",
            "detail": "هیچ اجرای زمان‌بندی‌شده‌ای برای چرخه PAPER پیدا نشد.",
        }

    created = parse_timestamp(latest.get("created_at"))
    age = now - created if created else None
    conclusion = latest.get("conclusion") or latest.get("status") or "unknown"
    status = latest.get("status")
    if status == "completed" and conclusion != "success":
        detail, kind = "آخرین اجرای زمان‌بندی‌شده ناموفق بوده است.", "failed_run"
    elif status in {"queued", "in_progress"}:
        if age is not None and age <= STALE_AFTER:
            return None
        detail, kind = (
            "اجرای زمان‌بندی‌شده بیش از ۲۰ دقیقه در صف یا حالت اجرا مانده است؛ احتمال گیرکردن اجرا وجود دارد.",
            "stalled_run",
        )
    elif age is None or age > STALE_AFTER:
        detail, kind = "از آخرین اجرای زمان‌بندی‌شده بیش از ۲۰ دقیقه گذشته است.", "stale_schedule"
    else:
        return None
    return {
        "kind": kind, "run_id": latest.get("id"),
        "created_at": latest.get("created_at"), "conclusion": conclusion,
        "url": latest.get("html_url") or "", "detail": detail,
    }

def evaluate_archive_health(archive_runs, now=None):
    """Detect failed or stale scheduled Toobit candle archive heartbeats independently."""
    now = now or datetime.now(timezone.utc)
    candidates = [
        item for item in (archive_runs if isinstance(archive_runs, list) else [])
        if isinstance(item, dict) and item.get("name") == ARCHIVE_WORKFLOW_NAME
        and item.get("event") == "schedule"
        and item.get("head_branch", "main") == "main"
        and item.get("conclusion") != "cancelled"
    ]
    candidates.sort(key=lambda item: parse_timestamp(item.get("created_at")) or datetime.min.replace(tzinfo=timezone.utc), reverse=True)
    latest = candidates[0] if candidates else None
    repo = os.getenv("GITHUB_REPOSITORY", "FandoghAITrader/FANDOGH-ULTIMATE-AI")
    if latest is None:
        return {"kind": "archive_missing_schedule", "run_id": None, "created_at": None,
                "conclusion": "no scheduled archive runs found",
                "url": f"https://github.com/{repo}/actions/workflows/{ARCHIVE_WORKFLOW_FILE}",
                "detail": "هیچ اجرای زمان‌بندی‌شده‌ای برای آرشیو کندل‌های Toobit پیدا نشد."}
    created = parse_timestamp(latest.get("created_at"))
    age = now - created if created else None
    conclusion = latest.get("conclusion") or latest.get("status") or "unknown"
    if latest.get("status") == "completed" and conclusion != "success":
        kind, detail = "archive_failed_run", "آخرین اجرای زمان‌بندی‌شدهٔ آرشیو کندل‌های Toobit ناموفق بوده است."
    elif age is None or age > ARCHIVE_STALE_AFTER:
        kind, detail = "archive_stale_schedule", "از آخرین اجرای زمان‌بندی‌شدهٔ آرشیو کندل‌های Toobit بیش از ۳۵ دقیقه گذشته است."
    else:
        return None
    return {"kind": kind, "run_id": latest.get("id"), "created_at": latest.get("created_at"),
            "conclusion": conclusion,
            "url": latest.get("html_url") or f"https://github.com/{repo}/actions/workflows/{ARCHIVE_WORKFLOW_FILE}",
            "detail": detail}

PAPER_RECOVERY_COOLDOWN = timedelta(minutes=20)


def should_dispatch_paper_recovery(incident, all_runs, now=None):
    """Permit one stale-only PAPER workflow dispatch, with active-run and cooldown guards."""
    now = now or datetime.now(timezone.utc)
    if not isinstance(incident, dict) or incident.get("kind") != "stale_schedule":
        return False
    incident_run_id = incident.get("run_id")
    if not isinstance(incident_run_id, int) or isinstance(incident_run_id, bool) or incident_run_id <= 0:
        return False
    runs = [
        item for item in (all_runs if isinstance(all_runs, list) else [])
        if isinstance(item, dict)
        and item.get("name") == WORKFLOW_NAME
        and item.get("head_branch", "main") == "main"
        and item.get("event") in {"schedule", "workflow_dispatch", "push"}
    ]
    if any(item.get("status") in {"queued", "in_progress"} for item in runs):
        return False
    scheduled = [item for item in runs if item.get("event") == "schedule"]
    scheduled.sort(
        key=lambda item: parse_timestamp(item.get("created_at"))
        or datetime.min.replace(tzinfo=timezone.utc),
        reverse=True,
    )
    latest_scheduled = scheduled[0] if scheduled else None
    if latest_scheduled is None or latest_scheduled.get("id") != incident_run_id:
        return False
    if latest_scheduled.get("status") != "completed" or latest_scheduled.get("conclusion") != "success":
        return False
    scheduled_at = parse_timestamp(latest_scheduled.get("created_at"))
    if scheduled_at is None or now - scheduled_at <= STALE_AFTER:
        return False
    runs.sort(
        key=lambda item: parse_timestamp(item.get("created_at"))
        or datetime.min.replace(tzinfo=timezone.utc),
        reverse=True,
    )
    latest_any = runs[0] if runs else None
    if latest_any is not None:
        latest_at = parse_timestamp(latest_any.get("created_at"))
        if latest_at is None or now - latest_at < PAPER_RECOVERY_COOLDOWN:
            return False
    return True


def should_dispatch_archive_recovery(runs, now=None):
    """Throttle recovery; manual success does not count as a scheduled heartbeat."""
    now = now or datetime.now(timezone.utc)
    candidates = [
        item for item in (runs if isinstance(runs, list) else [])
        if isinstance(item, dict) and item.get("name") == ARCHIVE_WORKFLOW_NAME
        and item.get("event") in {"schedule", "workflow_dispatch", "push"}
        and item.get("head_branch", "main") == "main"
    ]
    candidates.sort(
        key=lambda item: parse_timestamp(item.get("created_at"))
        or datetime.min.replace(tzinfo=timezone.utc),
        reverse=True,
    )
    latest = candidates[0] if candidates else None
    if latest is None:
        return True
    if latest.get("status") in {"queued", "in_progress"}:
        return False
    created = parse_timestamp(latest.get("created_at"))
    if created is None:
        return True
    age = now - created
    if latest.get("conclusion") == "success" and age <= ARCHIVE_STALE_AFTER:
        return False
    return age >= ARCHIVE_RECOVERY_COOLDOWN


def evaluate_orderbook_archive_health(archive_runs, now=None):
    """Detect missing, failed, or stale scheduled Toobit perpetual depth heartbeats."""
    now = now or datetime.now(timezone.utc)
    candidates = [
        item for item in (archive_runs if isinstance(archive_runs, list) else [])
        if isinstance(item, dict) and item.get("name") == ORDERBOOK_WORKFLOW_NAME
        and item.get("event") == "schedule"
        and item.get("head_branch", "main") == "main"
        and item.get("conclusion") != "cancelled"
    ]
    candidates.sort(
        key=lambda item: parse_timestamp(item.get("created_at"))
        or datetime.min.replace(tzinfo=timezone.utc),
        reverse=True,
    )
    latest = candidates[0] if candidates else None
    repo = os.getenv("GITHUB_REPOSITORY", "FandoghAITrader/FANDOGH-ULTIMATE-AI")
    if latest is None:
        return {
            "kind": "orderbook_missing_schedule", "run_id": None,
            "created_at": None, "conclusion": "no scheduled order-book runs found",
            "url": f"https://github.com/{repo}/actions/workflows/{ORDERBOOK_WORKFLOW_FILE}",
            "detail": "هیچ اجرای زمان‌بندی‌شده‌ای برای آرشیو دفتر سفارش Futures توبیت پیدا نشد.",
        }
    created = parse_timestamp(latest.get("created_at"))
    age = now - created if created else None
    conclusion = latest.get("conclusion") or latest.get("status") or "unknown"
    if latest.get("status") == "completed" and conclusion != "success":
        kind, detail = "orderbook_failed_run", "آخرین اجرای زمان‌بندی‌شدهٔ آرشیو دفتر سفارش Futures توبیت ناموفق بوده است."
    elif age is None or age > ORDERBOOK_STALE_AFTER:
        kind, detail = "orderbook_stale_schedule", "از آخرین اجرای زمان‌بندی‌شدهٔ آرشیو دفتر سفارش Futures توبیت بیش از ۸ دقیقه گذشته است."
    else:
        return None
    return {
        "kind": kind, "run_id": latest.get("id"),
        "created_at": latest.get("created_at"), "conclusion": conclusion,
        "url": latest.get("html_url") or f"https://github.com/{repo}/actions/workflows/{ORDERBOOK_WORKFLOW_FILE}",
        "detail": detail,
    }


def should_dispatch_orderbook_recovery(runs, now=None):
    """Throttle recovery dispatches and never overlap an active collector run."""
    now = now or datetime.now(timezone.utc)
    candidates = [
        item for item in (runs if isinstance(runs, list) else [])
        if isinstance(item, dict) and item.get("name") == ORDERBOOK_WORKFLOW_NAME
        and item.get("event") in {"schedule", "workflow_dispatch", "push"}
        and item.get("head_branch", "main") == "main"
    ]
    candidates.sort(
        key=lambda item: parse_timestamp(item.get("created_at"))
        or datetime.min.replace(tzinfo=timezone.utc),
        reverse=True,
    )
    latest = candidates[0] if candidates else None
    if latest is None:
        return True
    if latest.get("status") in {"queued", "in_progress"}:
        return False
    created = parse_timestamp(latest.get("created_at"))
    if created is None:
        return True
    age = now - created
    if latest.get("conclusion") == "success" and age <= ORDERBOOK_STALE_AFTER:
        return False
    return age >= ORDERBOOK_RECOVERY_COOLDOWN



SAFE_RETRY_ARCHIVE_WORKFLOWS = {
    ARCHIVE_WORKFLOW_NAME,
    ORDERBOOK_WORKFLOW_NAME,
}
SAFE_RETRY_MAX_ATTEMPTS = 2
SAFE_RETRY_MAX_AGE = timedelta(minutes=15)


def eligible_archive_retry(run, now=None):
    """Allow one bounded retry only for scheduled, read-only archive workflows."""
    now = now or datetime.now(timezone.utc)
    if not isinstance(run, dict):
        return False
    if run.get("name") not in SAFE_RETRY_ARCHIVE_WORKFLOWS:
        return False
    if run.get("event") != "schedule" or run.get("head_branch") != "main":
        return False
    run_id = run.get("id")
    if not isinstance(run_id, int) or isinstance(run_id, bool) or run_id <= 0:
        return False
    if run.get("status") != "completed":
        return False
    if run.get("conclusion") not in {"failure", "timed_out"}:
        return False
    attempt = run.get("run_attempt")
    if not isinstance(attempt, int) or isinstance(attempt, bool):
        return False
    if attempt != 1 or attempt >= SAFE_RETRY_MAX_ATTEMPTS:
        return False
    created = parse_timestamp(run.get("created_at"))
    if created is None:
        return False
    age = now - created
    return timedelta(0) <= age <= SAFE_RETRY_MAX_AGE


def maybe_retry_archive_run(run, token, repo, now=None):
    """Retry a failed scheduled archive run once; never retry trading workflows."""
    if not eligible_archive_retry(run, now=now):
        return False
    run_id = run.get("id")
    if not isinstance(run_id, int) or isinstance(run_id, bool) or run_id <= 0:
        return False
    api_request(
        "POST",
        f"/repos/{repo}/actions/runs/{run_id}/rerun-failed-jobs",
        token,
    )
    print(
        "FANDOGH watchdog: requested one bounded retry for read-only archive "
        f"workflow {run.get('name')} run {run_id}."
    )
    return True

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
    """Fetch failed-job logs under strict download, file-count and aggregate byte caps."""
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
        if not isinstance(job, dict) or job.get("conclusion") not in ACTIONABLE_FAILURE_CONCLUSIONS:
            continue
        job_id = job.get("id")
        if not isinstance(job_id, int) or isinstance(job_id, bool) or job_id <= 0:
            continue
        request = Request(
            API_ROOT + "/repos/" + repo + "/actions/jobs/" + str(job_id) + "/logs",
            headers={
                "Accept": "application/vnd.github+json",
                "Authorization": "Bearer " + token,
                "X-GitHub-Api-Version": "2022-11-28",
                "User-Agent": "FANDOGH-execution-watchdog",
            },
        )
        failed_step_labels = _failed_step_labels(job)
        if not failed_step_labels:
            continue
        attempted_jobs += 1
        try:
            remaining_archive_bytes = MAX_TOTAL_LOG_ARCHIVE_BYTES - total_archive_bytes
            read_limit = min(MAX_LOG_ARCHIVE_BYTES, remaining_archive_bytes)
            with urlopen(request, timeout=20) as response:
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

def build_repair_evidence_envelope(incident, run, jobs=(), log_excerpt=''):
    """Build a bounded, machine-readable handoff for the guarded repair workflow."""
    if not isinstance(incident, dict) or not isinstance(run, dict):
        return None
    if run.get("status") != "completed" or run.get("conclusion") not in ACTIONABLE_FAILURE_CONCLUSIONS:
        return None
    run_id = run.get("id")
    if not isinstance(run_id, int) or isinstance(run_id, bool) or run_id <= 0:
        return None
    if not isinstance(jobs, (list, tuple)):
        return None
    jobs = list(jobs)
    incident_run_id = incident.get("run_id")
    if incident_run_id is not None and (
        not isinstance(incident_run_id, int)
        or isinstance(incident_run_id, bool)
        or incident_run_id != run_id
    ):
        return None
    safe_jobs = []
    jobs = jobs if isinstance(jobs, list) else []
    for job in jobs[:20]:
        if not isinstance(job, dict):
            continue
        safe_steps = []
        steps = job.get("steps")
        steps = steps if isinstance(steps, list) else []
        for step in steps[:10]:
            if isinstance(step, dict):
                safe_steps.append({
                    "name": str(step.get("name") or "")[:120],
                    "status": str(step.get("status") or "")[:40],
                    "conclusion": str(step.get("conclusion") or "")[:40],
                })
        safe_jobs.append({
            "name": str(job.get("name") or "")[:120],
            "status": str(job.get("status") or "")[:40],
            "conclusion": str(job.get("conclusion") or "")[:40],
            "steps": safe_steps,
        })
    return {
        "schema_version": 1,
        "incident": {
            "kind": str(incident.get("kind") or "workflow_failure")[:100],
            "run_id": run_id,
            "conclusion": run.get("conclusion"),
            "detail": str(incident.get("detail") or "")[:2000],
            "diagnosis": incident.get("diagnosis") if isinstance(incident.get("diagnosis"), dict) else {},
        },
        "run": {
            "id": run_id,
            "name": str(run.get("name") or incident.get("workflow_name") or "")[:200],
            "status": run.get("status"),
            "conclusion": run.get("conclusion"),
            "created_at": run.get("created_at"),
            "html_url": run.get("html_url") or incident.get("url") or "",
        },
        "jobs": safe_jobs,
        "log_excerpt": redact_log_excerpt(log_excerpt),
    }


def write_repair_evidence_envelope(incidents, recent_runs, output_path="sentinel-incident.json"):
    """Write only an actionable, run-backed incident; omit the file when healthy."""
    recent_runs = recent_runs if isinstance(recent_runs, list) else []
    incidents = incidents if isinstance(incidents, list) else []
    run_by_id = {
        item.get("id"): item for item in recent_runs
        if isinstance(item, dict)
        and isinstance(item.get("id"), int)
        and not isinstance(item.get("id"), bool)
        and item.get("id") > 0
    }
    candidate = next((
        item for item in incidents
        if isinstance(item, dict)
        and isinstance(item.get("run_id"), int)
        and not isinstance(item.get("run_id"), bool)
        and item.get("run_id") > 0
        and item.get("run_id") in run_by_id
        and item.get("conclusion") in ACTIONABLE_FAILURE_CONCLUSIONS
    ), None)
    if candidate is None:
        return False
    run = run_by_id[candidate["run_id"]]
    jobs = candidate.get("_evidence_jobs") or []
    log_excerpt = candidate.get("_evidence_log_excerpt") or ""
    envelope = build_repair_evidence_envelope(candidate, run, jobs, log_excerpt)
    if envelope is None:
        return False
    with open(output_path, "w", encoding="utf-8") as handle:
        json.dump(envelope, handle, ensure_ascii=False, indent=2)
    return True


def api_request(method, path, token, payload=None):
    body = json.dumps(payload).encode("utf-8") if payload is not None else None
    request = Request(
        API_ROOT + path, data=body, method=method,
        headers={
            "Accept": "application/vnd.github+json",
            "Authorization": "Bearer " + token,
            "X-GitHub-Api-Version": "2022-11-28",
            "Content-Type": "application/json",
            "User-Agent": "FANDOGH-execution-watchdog",
        },
    )
    with urlopen(request, timeout=15) as response:
        raw = response.read()
    return json.loads(raw.decode("utf-8")) if raw else {}


PR_SECURITY_GATE_WORKFLOW = "FANDOGH Pull Request Security Gate"
PR_SECURITY_GATE_MAX_RECONCILIATIONS = 5


def is_superseded_pr_security_gate_failure(repo, run, log_excerpt, token):
    """Ignore an old PR gate failure only after that PR's current head passed the same gate."""
    if (
        not isinstance(run, dict)
        or run.get("name") != PR_SECURITY_GATE_WORKFLOW
        or run.get("status") != "completed"
        or run.get("conclusion") not in ACTIONABLE_FAILURE_CONCLUSIONS
        or not isinstance(log_excerpt, str)
    ):
        return False

    pr_match = re.search(r"(?m)^\s*PR_NUMBER:\s*(\d+)\s*$", log_excerpt)
    sha_match = re.search(r"(?m)^\s*PR_HEAD_SHA:\s*([0-9a-f]{40})\s*$", log_excerpt, re.IGNORECASE)
    if not pr_match or not sha_match:
        return False

    pr_number = int(pr_match.group(1))
    failed_head_sha = sha_match.group(1).lower()
    try:
        pull_request = api_request(
            "GET", f"/repos/{repo}/pulls/{pr_number}", token
        )
        current_head_sha = (
            pull_request.get("head", {}).get("sha")
            if isinstance(pull_request, dict)
            and isinstance(pull_request.get("head"), dict)
            else None
        )
        if (
            not isinstance(current_head_sha, str)
            or not re.fullmatch(r"[0-9a-f]{40}", current_head_sha, re.IGNORECASE)
            or current_head_sha.lower() == failed_head_sha
        ):
            return False

        query = urlencode({
            "check_name": PR_SECURITY_GATE_WORKFLOW,
            "per_page": 100,
        })
        check_data = api_request(
            "GET",
            f"/repos/{repo}/commits/{current_head_sha}/check-runs?{query}",
            token,
        )
        check_runs = check_data.get("check_runs", []) if isinstance(check_data, dict) else []
        if not isinstance(check_runs, list):
            return False
        expected_external_id = (
            f"fandogh-pr-security:{pr_number}:{current_head_sha}"
        )
        return any(
            isinstance(check, dict)
            and check.get("name") == PR_SECURITY_GATE_WORKFLOW
            and isinstance(check.get("head_sha"), str)
            and check.get("head_sha").lower() == current_head_sha.lower()
            and check.get("external_id") == expected_external_id
            and check.get("status") == "completed"
            and check.get("conclusion") == "success"
            for check in check_runs
        )
    except (HTTPError, URLError, OSError, ValueError, TypeError, KeyError):
        # Reconciliation is fail-closed: unavailable evidence never suppresses a failure.
        return False


def reconcile_superseded_pr_security_gate_failures(repo, runs, token):
    """Mark only PR gate failures whose newer exact PR head has a successful gate check."""
    reconciled = []
    attempts = 0
    for run in runs if isinstance(runs, list) else []:
        if attempts >= PR_SECURITY_GATE_MAX_RECONCILIATIONS:
            break
        if not is_actionable_workflow_failure(run) or run.get("name") != PR_SECURITY_GATE_WORKFLOW:
            continue
        run_id = run.get("id")
        if not isinstance(run_id, int) or isinstance(run_id, bool) or run_id <= 0:
            continue
        attempts += 1
        try:
            jobs_data = api_request(
                "GET", f"/repos/{repo}/actions/runs/{run_id}/jobs?per_page=100", token
            )
            jobs = jobs_data.get("jobs", []) if isinstance(jobs_data, dict) else []
            excerpt = fetch_failed_job_log_excerpt(
                repo, jobs if isinstance(jobs, list) else [], token
            )
            if is_superseded_pr_security_gate_failure(repo, run, excerpt, token):
                run["_superseded_pr_security_gate"] = True
                reconciled.append(run_id)
        except (HTTPError, URLError, OSError, ValueError, TypeError, KeyError):
            # Preserve the incident whenever reconciliation evidence is incomplete.
            continue
    return reconciled


def telegram_send(message, token, chat_id):
    """Send a Telegram alert with bounded retries for transient transport/API failures."""
    if not token or not chat_id:
        raise RuntimeError("Telegram watchdog credentials are not configured")
    body = urlencode({"chat_id": chat_id, "text": message}).encode("utf-8")
    request = Request(
        "https://api.telegram.org/bot" + token + "/sendMessage",
        data=body, method="POST",
        headers={"Content-Type": "application/x-www-form-urlencoded"},
    )
    retryable_http_statuses = {429, 500, 502, 503, 504}
    for attempt in range(3):
        try:
            with urlopen(request, timeout=15) as response:
                result = json.loads(response.read().decode("utf-8"))
            if result.get("ok") is not True:
                raise RuntimeError("Telegram rejected watchdog notification")
            return
        except HTTPError as error:
            if error.code not in retryable_http_statuses or attempt == 2:
                raise
            retry_after = error.headers.get("Retry-After") if error.headers else None
            try:
                delay = min(max(float(retry_after), 0.0), 5.0) if retry_after else 0.5 * (attempt + 1)
            except (TypeError, ValueError):
                delay = 0.5 * (attempt + 1)
            time.sleep(delay)
        except (URLError, TimeoutError, ConnectionError):
            if attempt == 2:
                raise
            time.sleep(0.5 * (attempt + 1))



def build_sentinel_health_report(recent_runs, incidents, token, repo, now=None):
    """Connect SENTINEL X evidence aggregation to the live execution watchdog."""
    checks = build_checks(recent_runs, now=now) + build_collection_checks(recent_runs, now=now)
    orderbook = next(
        (item for item in checks
         if item.get("name") == "Toobit Perpetual Order Book Collection"),
        None,
    )
    if orderbook and orderbook.get("run_id"):
        try:
            quality = fetch_orderbook_quality_report(
                repo, orderbook["run_id"], token
            )
        except (HTTPError, URLError, OSError, ValueError, KeyError, zipfile.BadZipFile):
            quality = None
        apply_orderbook_quality(checks, quality)
    return build_supervisor_report(checks, incidents, now=now)


def sentinel_health_markdown(report):
    """Compact status section shared by the GitHub incident and Telegram alert."""
    health = report["health"]
    lines = [
        "## FANDOGH SENTINEL X — Supervisory health",
        f"- Overall: **{health['overall'].upper()}**",
        (
            f"- Components: {health['component_count']} | "
            f"Healthy {health['counts']['healthy']} | "
            f"Degraded {health['counts']['degraded']} | "
            f"Failed {health['counts']['failed']} | "
            f"Unknown {health['counts']['unknown']}"
        ),
    ]
    for item in health["components"]:
        lines.append(
            f"- {item['name']}: **{item['status'].upper()}** — "
            f"{item['detail'] or 'No additional detail'}"
        )
    lines.extend([
        f"- Independent incidents: {report['incident_count']}",
        "- Sentinel is supervisory/read-only; it does not execute repairs or merge PRs.",
    ])
    return "\n".join(lines)

def issue_body(incident, incidents=None, risk=None, sentinel_report=None):
    """Render a complete incident ledger plus evidence-based diagnosis."""
    items = incidents or [incident]
    lines = ["FANDOGH ULTIMATE AI PAPER execution watchdog report.", ""]
    if sentinel_report:
        lines.extend([sentinel_health_markdown(sentinel_report), ""])
    for item in items:
        lines.extend([
            f"## {item['kind']}",
            f"- Last run: {item.get('created_at') or 'not found'}",
            f"- Conclusion: {item.get('conclusion', 'unknown')}",
            f"- Run ID: {item.get('run_id') or 'n/a'}",
            f"- Details: {item.get('detail', 'No detail available.')}",
            f"- Actions: {item.get('url', '')}",
        ])
        diagnosis = item.get("diagnosis")
        if diagnosis:
            lines.extend([
                f"- Diagnosis: {diagnosis['category']} (heuristic confidence: {diagnosis['confidence']})",
                f"- Evidence: {', '.join(diagnosis['evidence']) or 'No explicit log evidence'}",
                f"- Suggested safe action: {diagnosis['recommended_action']}",
            ])
        lines.append("")
    if risk:
        lines.extend([
            "## Operational risk (6-hour window)",
            f"- Level: {risk['level']} | heuristic score: {risk['score']}/100",
            f"- Failure trend: {risk['failure_trend']} (recent 3h: {risk['recent_3h_failures']}, prior 3h: {risk['prior_3h_failures']})",
            f"- Runs observed: {risk['runs_observed']} | completed: {risk['completed_runs']} | failures: {risk['failed_runs']}",
            f"- Repeated workflows: {risk['repeated_workflows'] or 'none'}",
            f"- Note: {risk['description']}",
            "",
        ])
    lines.append(
        "Read-only monitor: it does not dispatch the trading workflow, change PAPER records, or place exchange orders. "
        "Safe recovery dispatch is restricted to the allowlisted read-only Toobit order-book archive workflow. "
        "Source-code repairs remain test-gated and are prepared for review rather than silently merged."
    )
    return "\n".join(lines)


def telegram_alert_delivered(body, incident_kind=None):
    """Whether this specific incident notification was confirmed by Telegram."""
    body = body if isinstance(body, str) else ""
    if not incident_kind:
        return TELEGRAM_DELIVERY_MARKER in body
    typed_marker = f"<!-- fandogh-telegram-alert-delivered:{incident_kind} -->"
    if typed_marker in body:
        return True
    # Legacy marker confirms only the incident type already recorded in the issue.
    return TELEGRAM_DELIVERY_MARKER in body and f"- Type: {incident_kind}" in body


def find_open_alert(repo, token):
    issues = api_request("GET", f"/repos/{repo}/issues?state=open&per_page=100", token)
    if not isinstance(issues, list):
        return None
    return next(
        (item for item in issues if isinstance(item, dict)
         and not item.get("pull_request")
         and item.get("title") == ALERT_TITLE),
        None,
    )


def build_orderbook_archive_run_queries():
    """Build separate scheduled-heartbeat and all-event recovery API queries."""
    heartbeat = urlencode({
        "event": "schedule",
        "branch": "main",
        "per_page": 20,
    })
    recovery = urlencode({
        "branch": "main",
        "per_page": 20,
    })
    return heartbeat, recovery


def main():
    token = os.environ["GITHUB_TOKEN"]
    repo = os.environ["GITHUB_REPOSITORY"]
    event_name = os.environ.get("GITHUB_EVENT_NAME", "")
    with open(os.environ["GITHUB_EVENT_PATH"], encoding="utf-8") as handle:
        payload = json.load(handle)

    payload = payload if isinstance(payload, dict) else {}
    if event_name == "workflow_run":
        if should_ignore_workflow_run_event(payload):
            print("FANDOGH watchdog: unrelated or non-main workflow event ignored.")
            return
        event_run = payload["workflow_run"]
        if event_run.get("event") != "schedule":
            print(
                "FANDOGH watchdog: non-scheduled completion accepted as a health-scan trigger; "
                "it does not count as a scheduled heartbeat."
            )

    # Always inspect the newest scheduled run from GitHub's API. workflow_run
    # events can arrive out of order, so an older success must not close a
    # newer incident and an older failure must not reopen a recovered alert.
    query = urlencode({"event": "schedule", "branch": "main", "per_page": 20})
    data = api_request(
        "GET", f"/repos/{repo}/actions/workflows/{WORKFLOW_FILE}/runs?{query}", token
    )
    scheduled_runs = scheduled_runs_with_event(
        _workflow_runs(data), event_name, payload
    )
    primary_incident = evaluate_event("schedule", {}, scheduled_runs)
    # PAPER recovery is deliberately stale-only. Never retry failed runs or overlap
    # an active/manual run; a recent dispatch also acts as a durable cooldown marker.
    paper_recovery_data = api_request(
        "GET", f"/repos/{repo}/actions/workflows/{WORKFLOW_FILE}/runs?{urlencode({'branch': 'main', 'per_page': 20})}", token
    )
    paper_recovery_runs = _workflow_runs(paper_recovery_data)
    if should_dispatch_paper_recovery(primary_incident, paper_recovery_runs):
        api_request(
            "POST", f"/repos/{repo}/actions/workflows/{WORKFLOW_FILE}/dispatches",
            token, {"ref": "main"},
        )
        print("FANDOGH watchdog: dispatched one guarded stale PAPER recovery cycle.")
    elif primary_incident and primary_incident.get("kind") == "stale_schedule":
        print("FANDOGH watchdog: stale PAPER recovery suppressed by active-run, cooldown, or freshness guard.")
    archive_query = urlencode({"event": "schedule", "branch": "main", "per_page": 20})
    archive_data = api_request(
        "GET", f"/repos/{repo}/actions/workflows/{ARCHIVE_WORKFLOW_FILE}/runs?{archive_query}", token
    )
    archive_runs = _workflow_runs(archive_data)
    archive_recovery_query = urlencode({"branch": "main", "per_page": 20})
    archive_recovery_data = api_request(
        "GET", f"/repos/{repo}/actions/workflows/{ARCHIVE_WORKFLOW_FILE}/runs?{archive_recovery_query}", token
    )
    archive_recovery_runs = _workflow_runs(archive_recovery_data)
    archive_incident = evaluate_archive_health(archive_runs)
    latest_archive_run = max(
        (item for item in archive_runs
         if item.get("name") == ARCHIVE_WORKFLOW_NAME
         and item.get("event") == "schedule"
         and item.get("head_branch", "main") == "main"),
        key=lambda item: parse_timestamp(item.get("created_at")) or datetime.min.replace(tzinfo=timezone.utc),
        default=None,
    )
    archive_retry_requested = bool(
        latest_archive_run and maybe_retry_archive_run(latest_archive_run, token, repo)
    )
    if archive_retry_requested:
        print("FANDOGH watchdog: archive retry requested; awaiting workflow_run confirmation.")
    elif archive_incident and should_dispatch_archive_recovery(archive_recovery_runs):
        api_request(
            "POST",
            f"/repos/{repo}/actions/workflows/{ARCHIVE_WORKFLOW_FILE}/dispatches",
            token,
            {"ref": "main"},
        )
        print("FANDOGH watchdog: dispatched read-only Toobit low-timeframe candle archive recovery.")
    # Keep scheduled heartbeat and all-event recovery history independent.
    orderbook_query, orderbook_recovery_query = build_orderbook_archive_run_queries()
    orderbook_data = api_request(
        "GET",
        f"/repos/{repo}/actions/workflows/{ORDERBOOK_WORKFLOW_FILE}/runs?{orderbook_query}",
        token,
    )
    orderbook_runs = _workflow_runs(orderbook_data)
    orderbook_recovery_data = api_request(
        "GET",
        f"/repos/{repo}/actions/workflows/{ORDERBOOK_WORKFLOW_FILE}/runs?{orderbook_recovery_query}",
        token,
    )
    orderbook_recovery_runs = _workflow_runs(orderbook_recovery_data)
    orderbook_incident = evaluate_orderbook_archive_health(orderbook_runs)
    latest_orderbook_run = max(
        (item for item in orderbook_runs
         if item.get("name") == ORDERBOOK_WORKFLOW_NAME
         and item.get("event") == "schedule"
         and item.get("head_branch", "main") == "main"),
        key=lambda item: parse_timestamp(item.get("created_at")) or datetime.min.replace(tzinfo=timezone.utc),
        default=None,
    )
    if latest_orderbook_run and maybe_retry_archive_run(latest_orderbook_run, token, repo):
        print("FANDOGH watchdog: order-book retry requested; awaiting workflow_run confirmation.")
    if orderbook_incident and should_dispatch_orderbook_recovery(
        orderbook_recovery_runs
    ):
        api_request(
            "POST",
            f"/repos/{repo}/actions/workflows/{ORDERBOOK_WORKFLOW_FILE}/dispatches",
            token,
            {"ref": "main"},
        )
        print("FANDOGH watchdog: dispatched read-only Toobit perpetual order-book recovery.")
    incidents = collect_independent_incidents([
        primary_incident, archive_incident, orderbook_incident
    ])

    recent_data = api_request(
        "GET", f"/repos/{repo}/actions/runs?branch=main&per_page=50", token
    )
    recent_runs = _workflow_runs(recent_data)
    superseded_security_runs = reconcile_superseded_pr_security_gate_failures(
        repo, recent_runs, token
    )
    if superseded_security_runs:
        print(
            "FANDOGH watchdog: ignored superseded PR security-gate failures "
            f"after exact newer-head checks passed: {superseded_security_runs}"
        )
    risk = assess_operational_risk(recent_runs)

    # Include other failed workflows independently, not only the three heartbeat monitors.
    known_run_ids = {item.get("run_id") for item in incidents}
    for run in recent_runs:
        run_created = parse_timestamp(run.get("created_at"))
        run_is_recent = run_created is not None and timedelta(0) <= datetime.now(timezone.utc) - run_created <= timedelta(hours=6)
        if (run_is_recent
                and run.get("status") == "completed"
                and is_actionable_workflow_failure(run)
                and not run.get("_superseded_pr_security_gate")
                and run.get("id") not in known_run_ids
                and run.get("head_branch", "main") == "main"):
            incidents.append({
                "kind": "workflow_failure",
                "workflow_name": run.get("name", "unknown workflow"),
                "run_id": run.get("id"),
                "created_at": run.get("created_at"),
                "conclusion": run.get("conclusion", "unknown"),
                "url": run.get("html_url", ""),
                "detail": f"Workflow failed: {run.get('name', 'unknown workflow')}.",
            })
            known_run_ids.add(run.get("id"))
        if len(incidents) >= 10:
            break

    incidents = collect_independent_incidents(incidents)
    # A high operational-risk score is an early warning, not a trading signal.
    if risk["level"] == "high" and not any(item["kind"] == "operational_risk_high" for item in incidents):
        incidents.append({
            "kind": "operational_risk_high", "run_id": None,
            "created_at": None, "conclusion": "risk threshold exceeded",
            "url": f"https://github.com/{repo}/actions",
            "detail": f"Operational risk is high: {risk['failed_runs']} failed runs in the last six hours.",
        })
    elif risk["level"] == "watch" and risk["failure_trend"] == "increasing" and risk["recent_3h_failures"] >= 2:
        incidents.append({
            "kind": "operational_risk_rising", "run_id": None,
            "created_at": None, "conclusion": "failure trend rising",
            "url": f"https://github.com/{repo}/actions",
            "detail": f"Early warning: {risk['recent_3h_failures']} failures in the latest three hours versus {risk['prior_3h_failures']} in the previous three hours.",
        })

    # Diagnose all incidents after collecting the independent event ledger.
    for item in incidents:
        if item.get("diagnosis"):
            continue
        run_id = item.get("run_id")
        if run_id:
            try:
                jobs_data = api_request(
                    "GET", f"/repos/{repo}/actions/runs/{run_id}/jobs?per_page=100", token
                )
                raw_jobs = jobs_data.get("jobs", []) if isinstance(jobs_data, dict) else []
                item["_evidence_jobs"] = raw_jobs if isinstance(raw_jobs, list) else []
                item["_evidence_log_excerpt"] = fetch_failed_job_log_excerpt(
                    repo, item["_evidence_jobs"], token
                )
                item["diagnosis"] = diagnose_failure(
                    {"name": item.get("workflow_name") or item.get("kind", ""), "conclusion": item.get("conclusion", "")},
                    item["_evidence_jobs"],
                    item["_evidence_log_excerpt"],
                )
            except (HTTPError, URLError, OSError, ValueError):
                item["_evidence_jobs"] = []
                item["_evidence_log_excerpt"] = ""
                item["diagnosis"] = diagnose_failure(
                    {"name": item.get("kind", ""), "conclusion": item.get("conclusion", "")}
                )

    # Publish a bounded artifact only for a real failed run; the downstream
    # repair workflow revalidates the run and never treats metadata as raw logs.
    evidence_written = write_repair_evidence_envelope(incidents, recent_runs)
    print("FANDOGH watchdog: repair evidence artifact " + ("prepared." if evidence_written else "not applicable."))
    incident = next((item for item in incidents if "failed_run" in item["kind"]),
                    incidents[0] if incidents else None)
    alert_key = "+".join(sorted(f"{item['kind']}:{item.get('run_id') or 'none'}" for item in incidents)) or "recovered"

    existing = find_open_alert(repo, token)
    if incident is None:
        if existing:
            # Do not mark the incident recovered until Telegram confirms delivery.
            telegram_send(
                "✅ فندق: چرخه زمان‌بندی‌شده PAPER دوباره سالم اجرا شده است. هشدار قبلی بسته شد.",
                os.getenv("BOT_TOKEN"), os.getenv("CHAT_ID"),
            )
            api_request(
                "PATCH", f"/repos/{repo}/issues/{existing['number']}", token,
                {"state": "closed", "state_reason": "completed"},
            )
        print("FANDOGH watchdog: no active incident.")
        return

    # Rebuild with the full observed run window after collecting independent failures.
    sentinel_report = build_sentinel_health_report(
        recent_runs, incidents, token, repo
    )
    body = issue_body(incident, incidents, risk, sentinel_report)
    if existing:
        if not telegram_alert_delivered(existing.get("body"), alert_key):
            # Retry a previously failed Telegram delivery instead of suppressing it.
            message = (
                "🚨 هشدار سلامت فندق آلتیمیت\n"
                f"تعداد رخدادهای مستقل: {len(incidents)}\n"
                + "\n".join(f"- {item['kind']}: {item['detail']}" for item in incidents)
                + f"\nریسک عملیاتی ۶ ساعت اخیر: {risk['level']} ({risk['failed_runs']} خطا)\n"
                + f"جزئیات: {existing.get('html_url') or incident['url']}"
            )
            telegram_send(message, os.getenv("BOT_TOKEN"), os.getenv("CHAT_ID"))
        body += "\n\n" + f"<!-- fandogh-telegram-alert-delivered:{alert_key} -->"
        api_request(
            "PATCH", f"/repos/{repo}/issues/{existing['number']}", token, {"body": body}
        )
        print("FANDOGH watchdog: incident updated; Telegram delivery confirmed.")
        return

    issue = api_request(
        "POST", f"/repos/{repo}/issues", token,
        {"title": ALERT_TITLE, "body": body},
    )
    message = (
        "🚨 هشدار سلامت فندق آلتیمیت\n"
        f"تعداد رخدادهای مستقل: {len(incidents)}\n"
        + "\n".join(f"- {item['kind']}: {item['detail']}" for item in incidents)
        + f"\nریسک عملیاتی ۶ ساعت اخیر: {risk['level']} ({risk['failed_runs']} خطا)\n"
        + f"جزئیات: {issue.get('html_url') or incident['url']}"
    )
    telegram_send(message, os.getenv("BOT_TOKEN"), os.getenv("CHAT_ID"))
    api_request(
        "PATCH", f"/repos/{repo}/issues/{issue['number']}", token,
        {"body": body + "\n\n" + f"<!-- fandogh-telegram-alert-delivered:{alert_key} -->"},
    )
    print("FANDOGH watchdog: incident opened and Telegram alert sent.")


if __name__ == "__main__":
    try:
        main()
    except (KeyError, ValueError, RuntimeError, HTTPError, URLError, OSError) as error:
        print("FANDOGH watchdog failed: " + type(error).__name__, file=sys.stderr)
        raise
