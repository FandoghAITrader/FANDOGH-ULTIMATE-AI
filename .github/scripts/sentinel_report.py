"""Read-only GitHub Actions health collector for FANDOGH SENTINEL X."""
from __future__ import annotations

import io
import json
import os
import sys
import urllib.error
import urllib.request
import zipfile
from datetime import datetime, timezone
from urllib.parse import urlparse

ROOT = "https://api.github.com"
WATCHED = {
    "FANDOGH ULTIMATE AI": 15 * 60,
    # The new dual-horizon signal workflow is monitored independently by cron identity.
    "FANDOGH Best PAPER Signal 1H": 80 * 60,
    "FANDOGH Best PAPER Signal 4H": 5 * 60 * 60,
    "FANDOGH SENTINEL X": 20 * 60,
    "FANDOGH Execution Watchdog": 30 * 60,
    # The five-minute PAPER cadence watchdog is itself a critical dependency.
    # Allow 12 minutes for normal queue jitter, then mark the supervisor degraded.
    "FANDOGH PAPER Schedule Watchdog": 12 * 60,
    "FANDOGH Failure Triage": 30 * 60,
    "Toobit Perpetual Order Book Archive": 15 * 60,
    "Toobit Low-Timeframe Candle Archive": 30 * 60,
    "Toobit Archive Integrity Audit": 26 * 60 * 60,
}
SCHEDULED_SIGNAL_COMPONENTS = {
    "FANDOGH Best PAPER Signal 1H": (
        ".github/workflows/four_hour_best_paper_signal.yml", "37 * * * *"
    ),
    "FANDOGH Best PAPER Signal 4H": (
        ".github/workflows/four_hour_best_paper_signal.yml", "17 */4 * * *"
    ),
}
WORKFLOW_EVENTS = {
    "FANDOGH Best PAPER Signal 1H": {"schedule"},
    "FANDOGH Best PAPER Signal 4H": {"schedule"},
    # These entries are schedule heartbeats only. Manual recovery is tracked
    # separately by build_collection_checks and cannot hide a missed schedule.
    "Toobit Perpetual Order Book Archive": {"schedule"},
    "Toobit Low-Timeframe Candle Archive": {"schedule"},
    "Toobit Archive Integrity Audit": {"schedule", "workflow_run"},
}
COLLECTION_WATCHED = {
    "Toobit Perpetual Order Book Collection": (
        "Toobit Perpetual Order Book Archive",
        WATCHED["Toobit Perpetual Order Book Archive"],
    ),
    "Toobit Low-Timeframe Candle Collection": (
        "Toobit Low-Timeframe Candle Archive",
        WATCHED["Toobit Low-Timeframe Candle Archive"],
    ),
}
COLLECTION_EVENTS = {"schedule", "workflow_dispatch"}
USER_AGENT = "FANDOGH-SENTINEL-X"


def github_get(path: str, token: str):
    request = urllib.request.Request(
        ROOT + path,
        headers={
            "Accept": "application/vnd.github+json",
            "Authorization": f"Bearer {token}",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": USER_AGENT,
        },
    )
    with urllib.request.urlopen(request, timeout=20) as response:
        return json.loads(response.read().decode("utf-8"))



def fetch_workflow_runs(repository: str, token: str):
    """Fetch the latest run window independently for every monitored workflow.

    The repository-wide Actions endpoint can let high-volume workflows evict
    low-frequency 4H evidence. Workflow-scoped endpoints keep each monitored
    workflow's 100-run window independent. API or schema failures raise rather
    than silently producing a partial health report.
    """
    workflows = []
    page = 1
    while page <= 10:
        data = github_get(
            f"/repos/{repository}/actions/workflows?per_page=100&page={page}", token
        )
        page_items = data.get("workflows") if isinstance(data, dict) else None
        if not isinstance(page_items, list):
            raise ValueError("GitHub workflow listing response is invalid")
        workflows.extend(item for item in page_items if isinstance(item, dict))
        if len(page_items) < 100:
            break
        page += 1
    else:
        raise RuntimeError("GitHub workflow listing exceeded the safe pagination limit")

    required_names = set(WATCHED) - set(SCHEDULED_SIGNAL_COMPONENTS)
    required_paths = {
        source_path
        for source_path, _cron in SCHEDULED_SIGNAL_COMPONENTS.values()
    }
    selected = {}
    for workflow in workflows:
        workflow_id = workflow.get("id")
        if not isinstance(workflow_id, int) or isinstance(workflow_id, bool) or workflow_id <= 0:
            continue
        name = workflow.get("name")
        path = workflow.get("path")
        keys = []
        if isinstance(name, str) and name in required_names:
            keys.append(name)
        if isinstance(path, str) and path in required_paths:
            keys.append(path)
        for key in keys:
            previous = selected.get(key)
            if previous is not None and previous != workflow_id:
                raise RuntimeError(f"Ambiguous GitHub Actions workflow identity: {key}")
            selected[key] = workflow_id

    runs = []
    for workflow_id in sorted(set(selected.values())):
        data = github_get(
            f"/repos/{repository}/actions/workflows/{workflow_id}/runs"
            "?branch=main&per_page=100",
            token,
        )
        workflow_runs = data.get("workflow_runs") if isinstance(data, dict) else None
        if not isinstance(workflow_runs, list):
            raise ValueError(f"GitHub run listing response is invalid for workflow {workflow_id}")
        runs.extend(run for run in workflow_runs if isinstance(run, dict))

    # A workflow can be selected by more than one monitored identity. Keep
    # each Actions run once so incident and notification processing stays stable.
    unique = {}
    for run in runs:
        run_id = run.get("id")
        if isinstance(run_id, int) and not isinstance(run_id, bool) and run_id > 0:
            unique[run_id] = run
    return list(unique.values())

def fetch_orderbook_quality_report(repository: str, run_id: int, token: str):
    """Read the order-book quality artifact; workflow success alone is insufficient."""
    artifacts = github_get(
        f"/repos/{repository}/actions/runs/{run_id}/artifacts?per_page=100", token
    ).get("artifacts", [])
    artifact = next(
        (item for item in artifacts
         if item.get("name") == "toobit-orderbook-quality-report"
         and not item.get("expired")),
        None,
    )
    if not artifact or not artifact.get("archive_download_url"):
        return None
    request = urllib.request.Request(
        artifact["archive_download_url"],
        headers={"Authorization": f"Bearer {token}", "User-Agent": USER_AGENT},
    )
    # Artifact downloads may redirect to a separate storage host. Use the
    # credential-stripping redirect handler and bound both archive and JSON size.
    with _open_artifact_download(request, timeout=30) as response:
        payload = response.read(5 * 1024 * 1024 + 1)
    if len(payload) > 5 * 1024 * 1024:
        return None
    with zipfile.ZipFile(io.BytesIO(payload)) as archive:
        candidates = [
            name for name in archive.namelist()
            if name.rsplit("/", 1)[-1] == "orderbook_archive_quality_report.json"
        ]
        if len(candidates) != 1:
            return None
        if archive.getinfo(candidates[0]).file_size > 1024 * 1024:
            return None
        return json.loads(archive.read(candidates[0]).decode("utf-8"))


class _StripAuthorizationOnCrossHostRedirect(urllib.request.HTTPRedirectHandler):
    """Do not forward GitHub bearer credentials to artifact storage hosts."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        redirected = super().redirect_request(req, fp, code, msg, headers, newurl)
        if redirected is None:
            return None
        source = urlparse(req.full_url)
        destination = urlparse(newurl)
        if (source.scheme, source.netloc) != (destination.scheme, destination.netloc):
            redirected.remove_header("Authorization")
            redirected.unredirected_hdrs.pop("Authorization", None)
        return redirected


def _open_artifact_download(request, timeout=20):
    opener = urllib.request.build_opener(_StripAuthorizationOnCrossHostRedirect)
    return opener.open(request, timeout=timeout)


def fetch_previous_notification_state(runs, repository, token, current_run_id=None):
    """Load dedupe state from the newest completed Sentinel report artifact."""
    candidates = sorted(
        (
            run for run in runs
            if run.get("name") == "FANDOGH SENTINEL X"
            and run.get("head_branch") == "main"
            and run.get("event") in {"schedule", "push", "workflow_dispatch"}
            and run.get("status") == "completed"
            and run.get("id") != current_run_id
        ),
        key=lambda run: parse_time(run.get("created_at")) or datetime.min.replace(tzinfo=timezone.utc),
        reverse=True,
    )
    for run in candidates[:20]:
        try:
            artifacts = github_get(
                f"/repos/{repository}/actions/runs/{run['id']}/artifacts?per_page=100",
                token,
            ).get("artifacts", [])
            artifact = next(
                (
                    item for item in artifacts
                    if item.get("name") == "fandogh-sentinel-x-health"
                    and not item.get("expired")
                    and item.get("archive_download_url")
                ),
                None,
            )
            if artifact is None:
                continue
            request = urllib.request.Request(
                artifact["archive_download_url"],
                headers={"Authorization": f"Bearer {token}", "User-Agent": USER_AGENT},
            )
            with _open_artifact_download(request, timeout=20) as response:
                payload = response.read(5 * 1024 * 1024 + 1)
            if len(payload) > 5 * 1024 * 1024:
                continue
            with zipfile.ZipFile(io.BytesIO(payload)) as archive:
                names = [
                    name for name in archive.namelist()
                    if name.rsplit("/", 1)[-1] == "sentinel_health_report.json"
                ]
                if len(names) != 1:
                    continue
                if archive.getinfo(names[0]).file_size > 1024 * 1024:
                    continue
                previous_report = json.loads(archive.read(names[0]).decode("utf-8"))
            notification = previous_report.get("notification")
            if not isinstance(notification, dict):
                continue
            delivered = notification.get("delivered_fingerprints", [])
            if isinstance(delivered, list):
                safe_ids = [
                    value for value in delivered
                    if isinstance(value, str) and len(value) == 20
                ]
                return safe_ids[-1000:], run.get("id")
        except (
            urllib.error.URLError, OSError, ValueError, zipfile.BadZipFile,
            KeyError, TypeError,
        ):
            continue
    return [], None


def apply_orderbook_quality(checks, report):
    """Downgrade the actual collection check when its coverage artifact is weak."""
    item = next(
        (check for check in checks
         if check.get("name") == "Toobit Perpetual Order Book Collection"),
        None,
    )
    if item is None:
        return checks
    if not isinstance(report, dict):
        if item.get("status") == "healthy":
            item["status"] = "degraded"
        item["detail"] += "; quality artifact unavailable, coverage not verified"
        return checks
    overall = report.get("overall_status")
    markets = report.get("markets") or []
    both_regular = (
        len(markets) >= 2
        and all(
            market.get("status") == "FRESH_AND_REGULAR"
            and market.get("cadence_ok") is True
            and market.get("freshness_ok") is True
            for market in markets
            if market.get("market") in {"BTC", "XAU"}
        )
        and {market.get("market") for market in markets} >= {"BTC", "XAU"}
    )
    if overall == "INTEGRITY_ERROR":
        item["status"] = "failed"
        item["severity"] = "critical"
    elif overall != "INTEGRITY_OK_FRESH_REGULAR" or not both_regular:
        if item.get("status") == "healthy":
            item["status"] = "degraded"
    units = sorted({
        str(market.get("depth_quantity_unit") or "unknown")
        for market in markets
        if market.get("market") in {"BTC", "XAU"}
    })
    item["detail"] += (
        f"; archive_quality={overall or 'unknown'}; "
        f"btc_xau_regular={both_regular}; "
        f"depth_quantity_units={','.join(units) if units else 'unknown'}"
    )
    return checks


def parse_time(value):
    if not value:
        return None
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00")).astimezone(timezone.utc)
    except (TypeError, ValueError):
        return None


def build_checks(runs, now=None):
    """Build one freshness-aware component check per allowlisted workflow."""
    now = now or datetime.now(timezone.utc)
    checks = []
    for name, max_age in WATCHED.items():
        signal_schedule = SCHEDULED_SIGNAL_COMPONENTS.get(name)
        if signal_schedule:
            source_workflow, expected_cron = signal_schedule
            candidates = [
                run for run in runs
                # GitHub's Actions API exposes the custom run-name in
                # both "name" and "display_title" when the workflow sets run-name.
                # Match the stable workflow path instead of that mutable display name.
                if run.get("path") == source_workflow
                and run.get("head_branch") == "main"
                and run.get("event") == "schedule"
                and expected_cron in str(run.get("display_title") or run.get("name") or "")
            ]
        else:
            candidates = [
                run for run in runs
                if run.get("name") == name
                and run.get("head_branch") == "main"
                and run.get("event") in WORKFLOW_EVENTS.get(name, {"schedule"})
            ]
        latest = max(
            candidates,
            key=lambda run: parse_time(run.get("created_at")) or datetime.min.replace(tzinfo=timezone.utc),
            default=None,
        )
        if latest is None:
            checks.append({
                "name": name, "status": "unknown", "severity": "high",
                "detail": "No scheduled main-branch run found in the observed Actions window.",
                "max_age_seconds": max_age,
            })
            continue
        created = parse_time(latest.get("created_at"))
        age = max(0, int((now - created).total_seconds())) if created else None
        status = "unknown"
        conclusion = latest.get("conclusion")
        if latest.get("status") == "completed":
            if conclusion == "success":
                status = "healthy"
            elif conclusion in {"failure", "timed_out", "action_required", "startup_failure"}:
                status = "failed"
            elif conclusion in {"cancelled", "skipped", "neutral", "stale"}:
                # A cancelled/skipped run is not proof of a component failure.
                status = "degraded"
        elif latest.get("status") in {"queued", "in_progress"}:
            status = "degraded"
        checks.append({
            "name": name,
            "status": status,
            "severity": "critical" if status == "failed" and name == "FANDOGH ULTIMATE AI" else "high",
            "observed_at": created.isoformat() if created else None,
            "max_age_seconds": max_age,
            "detail": (
                f"latest qualifying run event={latest.get('event')}, "
                f"status={latest.get('status')}, "
                f"conclusion={conclusion}, age_seconds={age}, "
                f"run_id={latest.get('id')}"
            ),
            "evidence_ref": latest.get("html_url") or "",
            "run_id": latest.get("id"),
        })
    return checks


def build_collection_checks(runs, now=None):
    """Track actual data collection separately from the scheduled heartbeat."""
    now = now or datetime.now(timezone.utc)
    checks = []
    for display_name, (workflow_name, max_age) in COLLECTION_WATCHED.items():
        candidates = [
            run for run in runs
            if isinstance(run, dict)
            and run.get("name") == workflow_name
            and run.get("head_branch") == "main"
            and run.get("event") in COLLECTION_EVENTS
        ]
        latest = max(
            candidates,
            key=lambda run: parse_time(run.get("created_at")) or datetime.min.replace(tzinfo=timezone.utc),
            default=None,
        )
        if latest is None:
            checks.append({
                "name": display_name,
                "status": "unknown",
                "severity": "critical" if "Order Book" in display_name else "high",
                "detail": "No scheduled or manual main-branch collection run found.",
                "max_age_seconds": max_age,
            })
            continue
        created = parse_time(latest.get("created_at"))
        age = max(0, int((now - created).total_seconds())) if created else None
        conclusion = latest.get("conclusion")
        status = "unknown"
        if latest.get("status") == "completed":
            if conclusion == "success":
                status = "healthy"
            elif conclusion in {"failure", "timed_out", "action_required", "startup_failure"}:
                status = "failed"
            elif conclusion in {"cancelled", "skipped", "neutral", "stale"}:
                status = "degraded"
        elif latest.get("status") in {"queued", "in_progress"}:
            status = "degraded"
        checks.append({
            "name": display_name,
            "status": status,
            "severity": "critical" if status == "failed" and "Order Book" in display_name else "high",
            "observed_at": created.isoformat() if created else None,
            "max_age_seconds": max_age,
            "detail": (
                f"latest collection run workflow={workflow_name}, "
                f"event={latest.get('event')}, status={latest.get('status')}, "
                f"conclusion={conclusion}, age_seconds={age}, run_id={latest.get('id')}"
            ),
            "evidence_ref": latest.get("html_url") or "",
            "run_id": latest.get("id"),
        })
    return checks


def build_incidents(checks):
    """Create one auditable incident per failed Actions run.

    When the same failed archive run appears in both the schedule-heartbeat
    and collection-freshness views, prefer the collection record so its
    quality-artifact evidence is retained without duplicate alerts.
    """
    incidents = []
    seen_run_ids = set()
    ordered_checks = sorted(
        (check for check in checks if isinstance(check, dict)),
        key=lambda check: 0 if "Collection" in str(check.get("name") or "") else 1,
    )
    for check in ordered_checks:
        if check.get("status") != "failed":
            continue
        run_id = check.get("run_id")
        if not isinstance(run_id, int) or isinstance(run_id, bool) or run_id <= 0:
            continue
        if run_id in seen_run_ids:
            continue
        evidence_ref = check.get("evidence_ref")
        parsed_evidence = urlparse(evidence_ref) if isinstance(evidence_ref, str) else None
        expected_path = (
            f"/{os.environ.get('GITHUB_REPOSITORY', '').strip('/')}/actions/runs/{run_id}"
        )
        if (
            parsed_evidence is None
            or parsed_evidence.scheme != "https"
            or parsed_evidence.hostname != "github.com"
            or parsed_evidence.path.rstrip("/") != expected_path
        ):
            continue
        seen_run_ids.add(run_id)
        incidents.append({
            "component": str(check.get("name") or "unknown")[:160],
            "severity": str(check.get("severity") or "high")[:24],
            "code": "workflow_failed",
            "detail": str(check.get("detail") or "Completed workflow run failed")[:500],
            "run_id": run_id,
            "evidence_ref": evidence_ref[:1000],
        })
    return incidents

def render_markdown(report):
    health = report["health"]
    lines = [
        "# FANDOGH SENTINEL X — Operational Health",
        "",
        f"**Overall:** {health['overall'].upper()}",
        f"**Components:** {health['component_count']} | "
        f"Healthy: {health['counts']['healthy']} | "
        f"Degraded: {health['counts']['degraded']} | "
        f"Failed: {health['counts']['failed']} | "
        f"Unknown: {health['counts']['unknown']}",
        "",
        "| Component | Status | Stale | Evidence |",
        "|---|---|---:|---|",
    ]
    for item in health["components"]:
        evidence = f"[run]({item['evidence_ref']})" if item["evidence_ref"] else "—"
        lines.append(
            f"| {item['name']} | {item['status'].upper()} | "
            f"{'yes' if item['stale'] else 'no'} | {evidence} |"
        )
        if item["detail"]:
            lines.append(f"  - {item['detail']}")
    lines.extend([
        "",
        f"**Incidents deduplicated:** {report['incident_count']}",
        "",
        "",
        f"**Telegram alert delivery:** {report.get('notification', {}).get('status', 'not_run')} | "
        f"sent: {report.get('notification', {}).get('sent_count', 0)} | "
        f"duplicates suppressed: {report.get('notification', {}).get('duplicate_count', 0)} | "
        f"failed: {report.get('notification', {}).get('failed_count', 0)}",
        "",
        "> Read-only supervisor. This report does not dispatch workflows, modify PAPER state, "
        "access exchange order endpoints, ingest Spot data, or merge code.",
    ])
    return "\n".join(lines) + "\n"


def main():
    token = os.environ.get("GITHUB_TOKEN")
    repository = os.environ.get("GITHUB_REPOSITORY")
    if not token or not repository or "/" not in repository:
        raise RuntimeError("GITHUB_TOKEN and GITHUB_REPOSITORY are required")
    runs = fetch_workflow_runs(repository, token)
    checks = build_checks(runs) + build_collection_checks(runs)
    orderbook_check = next(
        (item for item in checks
         if item.get("name") == "Toobit Perpetual Order Book Collection"),
        None,
    )
    if orderbook_check and orderbook_check.get("run_id"):
        try:
            quality = fetch_orderbook_quality_report(
                repository, orderbook_check["run_id"], token
            )
        except (urllib.error.URLError, OSError, ValueError, zipfile.BadZipFile, KeyError):
            quality = None
        apply_orderbook_quality(checks, quality)
    from watchdog_supervisor import build_supervisor_report
    incidents = build_incidents(checks)
    report = build_supervisor_report(checks, incidents)
    current_run_id = os.environ.get("GITHUB_RUN_ID")
    try:
        current_run_id = int(current_run_id) if current_run_id else None
    except (TypeError, ValueError):
        current_run_id = None
    previous_fingerprints, state_source_run_id = fetch_previous_notification_state(
        runs, repository, token, current_run_id=current_run_id
    )
    from sentinel_telegram import deliver_incidents
    event_name = os.environ.get("GITHUB_EVENT_NAME", "")
    event_ref = os.environ.get("GITHUB_REF", "")
    notifications_enabled = (
        event_name in {"schedule", "workflow_dispatch", "push"}
        and event_ref == "refs/heads/main"
    )
    notification = deliver_incidents(
        incidents,
        repository,
        already_sent=previous_fingerprints,
        enabled=notifications_enabled,
    )
    notification["state_source_run_id"] = state_source_run_id
    report["notification"] = notification
    markdown = render_markdown(report)
    summary_path = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary_path:
        with open(summary_path, "a", encoding="utf-8") as handle:
            handle.write(markdown)
    output_path = os.environ.get("SENTINEL_REPORT_PATH", "sentinel_health_report.json")
    with open(output_path, "w", encoding="utf-8") as handle:
        json.dump(report, handle, ensure_ascii=False, indent=2)
    print(markdown)
    print(f"Sentinel overall status: {report['health']['overall']}")
    print(f"Sentinel incident count: {report['incident_count']}")


if __name__ == "__main__":
    try:
        main()
    except (KeyError, RuntimeError, urllib.error.URLError, OSError, ValueError) as error:
        print("FANDOGH SENTINEL X failed: " + type(error).__name__, file=sys.stderr)
        raise
