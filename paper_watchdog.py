"""Monitor delayed GitHub Actions PAPER cycles and request guarded recovery.

The GitHub scheduler is best-effort; this watchdog requests the dedicated
execution watchdog when scheduled workflows are stale. It never reads or writes
trading state, dispatches market collectors directly, or places orders.
"""
import json
import math
import os
import time
from datetime import datetime, timezone
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen


DEFAULT_STALE_AFTER_SECONDS = 20 * 60
SCHEDULE_CADENCE_WINDOW_SECONDS = 6 * 60 * 60
MAX_SCHEDULE_GAP_SECONDS = 15 * 60
ALERT_BUCKET_SECONDS = 30 * 60
GITHUB_API = "https://api.github.com"


def _request_json(url, token, method="GET", payload=None):
    data = None if payload is None else json.dumps(payload).encode("utf-8")
    request = Request(
        url,
        data=data,
        method=method,
        headers={
            "Accept": "application/vnd.github+json",
            "Authorization": f"Bearer {token}",
            "X-GitHub-Api-Version": "2022-11-28",
            "Content-Type": "application/json",
            "User-Agent": "FANDOGH-PAPER-WATCHDOG",
        },
    )
    with urlopen(request, timeout=20) as response:
        raw = response.read()
        return json.loads(raw.decode("utf-8")) if raw else None


def evaluate_schedule_health(runs, now=None, stale_after_seconds=DEFAULT_STALE_AFTER_SECONDS):
    """Detect overdue successes and missed scheduled-run intervals."""
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    now = now.astimezone(timezone.utc)
    if not isinstance(runs, list):
        raise ValueError("GitHub workflow runs response must be a list")

    def parse_time(value):
        if not isinstance(value, str) or not value:
            return None
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=timezone.utc)
            return parsed.astimezone(timezone.utc)
        except (TypeError, ValueError, OverflowError):
            return None

    scheduled = [item for item in runs if isinstance(item, dict) and item.get("event") == "schedule"]
    scheduled.sort(key=lambda item: str(item.get("created_at") or ""), reverse=True)
    window_start = now.timestamp() - SCHEDULE_CADENCE_WINDOW_SECONDS
    observed = []
    predecessor = None
    for item in scheduled:
        timestamp = parse_time(item.get("created_at"))
        if timestamp is None or timestamp.timestamp() > now.timestamp() + 60:
            continue
        if timestamp.timestamp() < window_start:
            if predecessor is None or timestamp > predecessor[0]:
                predecessor = (timestamp, item)
            continue
        observed.append((timestamp, item))
    # Keep the immediately preceding scheduled run so a long gap crossing
    # the six-hour window boundary is not silently discarded.
    if predecessor is not None:
        observed.append(predecessor)
    observed.sort(key=lambda pair: pair[0])

    cadence_gaps = []
    for (left_time, _), (right_time, _) in zip(observed, observed[1:]):
        gap_seconds = (right_time - left_time).total_seconds()
        if gap_seconds > MAX_SCHEDULE_GAP_SECONDS:
            cadence_gaps.append({
                "from_at": left_time.isoformat(),
                "to_at": right_time.isoformat(),
                "gap_minutes": round(gap_seconds / 60.0, 2),
                "from_epoch": int(left_time.timestamp()),
            })

    latest = scheduled[0] if scheduled else None
    latest_created = parse_time(latest.get("created_at")) if latest else None
    successes = [item for item in scheduled if item.get("status") == "completed" and item.get("conclusion") == "success"]
    latest_success = successes[0] if successes else None
    success_time = parse_time(latest_success.get("created_at")) if latest_success else None
    age_seconds = (now - success_time).total_seconds() if success_time is not None else math.inf

    if cadence_gaps:
        import hashlib
        first_gap = cadence_gaps[0]
        bucket = int(now.timestamp() // ALERT_BUCKET_SECONDS)
        digest = hashlib.sha256(f"{first_gap['from_epoch']}:{bucket}".encode("utf-8")).hexdigest()[:12]
        return {
            "stale": True,
            "reason": "missed scheduled-run interval",
            "last_success_id": latest_success.get("id") if latest_success else None,
            "last_success_at": success_time.isoformat() if success_time else None,
            "age_seconds": age_seconds,
            "cadence_gap_count": len(cadence_gaps),
            "cadence_gaps": cadence_gaps,
            "max_cadence_gap_minutes": max(gap["gap_minutes"] for gap in cadence_gaps),
            "alert_key": f"paper-watchdog-cadence-{digest}",
        }

    if latest and latest.get("status") == "in_progress" and latest_created is not None and (now - latest_created).total_seconds() <= stale_after_seconds:
        return {"stale": False, "reason": "scheduled run is currently in progress", "cadence_gap_count": 0}
    if age_seconds <= stale_after_seconds:
        return {
            "stale": False,
            "reason": "recent successful scheduled cycle",
            "last_success_id": latest_success.get("id"),
            "age_seconds": age_seconds,
            "cadence_gap_count": 0,
        }

    bucket = int(now.timestamp() // ALERT_BUCKET_SECONDS)
    success_id = str(latest_success.get("id")) if latest_success else "none"
    return {
        "stale": True,
        "reason": "no recent successful scheduled cycle",
        "last_success_id": latest_success.get("id") if latest_success else None,
        "last_success_at": success_time.isoformat() if success_time is not None else None,
        "age_seconds": age_seconds,
        "cadence_gap_count": 0,
        "cadence_gaps": [],
        "alert_key": f"paper-watchdog-alert-{success_id}-{bucket}",
    }


def evaluate_monitored_workflows(workflows, now=None, stale_after_seconds=DEFAULT_STALE_AFTER_SECONDS):
    """Evaluate independently scheduled workflows; healthy feeds cannot mask stale ones."""
    if not isinstance(workflows, dict) or not workflows:
        raise ValueError("At least one named workflow is required")
    results = {
        name: evaluate_schedule_health(runs, now=now, stale_after_seconds=stale_after_seconds)
        for name, runs in workflows.items()
    }
    stale = {name: result for name, result in results.items() if result["stale"]}
    if not stale:
        return {"stale": False, "results": results}
    import hashlib
    keys = sorted(f"{name}:{result['alert_key']}" for name, result in stale.items())
    digest = hashlib.sha256("|".join(keys).encode("utf-8")).hexdigest()[:16]
    return {"stale": True, "results": results, "stale_workflows": stale,
            "alert_key": f"fandogh-watchdog-{digest}"}


def artifact_exists(repository, token, artifact_name):
    # Seven-day retention can exceed 1,000 artifacts (the old ten-page cap).
    # Continue until GitHub returns a short page; bound the loop defensively.
    for page in range(1, 1001):
        query = urlencode({"per_page": 100, "page": page})
        payload = _request_json(
            f"{GITHUB_API}/repos/{repository}/actions/artifacts?{query}",
            token,
        )
        if not isinstance(payload, dict) or not isinstance(payload.get("artifacts"), list):
            raise RuntimeError("GitHub returned an invalid artifacts response")
        artifacts = payload["artifacts"]
        if any(
            isinstance(item, dict)
            and item.get("name") == artifact_name
            and not item.get("expired", False)
            for item in artifacts
        ):
            return True
        if len(artifacts) < 100:
            return False
    raise RuntimeError("Watchdog artifact lookup exceeded its safety page limit")


def send_telegram_alert(token, chat_id, message):
    payload = urlencode({
        "chat_id": chat_id,
        "text": message,
        "disable_web_page_preview": "true",
    }).encode("utf-8")
    request = Request(
        f"https://api.telegram.org/bot{token}/sendMessage",
        data=payload,
        method="POST",
        headers={"Content-Type": "application/x-www-form-urlencoded"},
    )
    with urlopen(request, timeout=20) as response:
        result = json.loads(response.read().decode("utf-8"))
    if not isinstance(result, dict) or result.get("ok") is not True:
        raise RuntimeError("Telegram did not confirm watchdog alert delivery")



def should_send_alert(repository, token, alert_key):
    """Return whether to send; fail open if deduplication cannot be verified.

    Watchdog alerts are operationally important. When GitHub's artifact API is
    unavailable, send rather than silently suppress; this trades possible
    duplicates for avoiding a lost alert.
    """
    try:
        return not artifact_exists(repository, token, alert_key)
    except (HTTPError, URLError, TimeoutError, OSError, ValueError, RuntimeError) as exc:
        warning = (
            "Watchdog deduplication lookup failed; sending alert anyway "
            f"to avoid losing the notification ({type(exc).__name__})."
        )
        print(f"::warning::{warning}")
        print(warning)
        return True


def should_dispatch_recovery(repository, token, recovery_key):
    """Fail closed if recovery deduplication state cannot be verified."""
    try:
        return not artifact_exists(repository, token, recovery_key)
    except (HTTPError, URLError, TimeoutError, OSError, ValueError, RuntimeError) as exc:
        warning = (
            "Recovery deduplication lookup failed; skipping dispatch until "
            f"GitHub state can be verified ({type(exc).__name__})."
        )
        print(f"::warning::{warning}")
        print(warning)
        return False


def dispatch_execution_watchdog(repository, token):
    """Request the guarded execution watchdog to inspect and recover stale jobs."""
    _request_json(
        f"{GITHUB_API}/repos/{repository}/actions/workflows/execution-watchdog.yml/dispatches",
        token,
        method="POST",
        payload={"ref": "main"},
    )


def main():
    repository = os.environ.get("GITHUB_REPOSITORY", "").strip()
    github_token = os.environ.get("GH_TOKEN", "").strip()
    telegram_token = os.environ.get("BOT_TOKEN", "").strip()
    chat_id = os.environ.get("CHAT_ID", "").strip()
    if not all((repository, github_token, telegram_token, chat_id)):
        raise RuntimeError("Watchdog requires repository, GitHub token, BOT_TOKEN, and CHAT_ID")

    query = urlencode({"event": "schedule", "per_page": 100})
    monitored_workflows = {
        "PAPER analysis": "run.yml",
        "Toobit Order Book archive": "archive-toobit-orderbook.yml",
        "Toobit candle/mark archive": "archive-toobit-history.yml",
    }
    workflow_runs = {}
    for label, workflow_file in monitored_workflows.items():
        payload = _request_json(
            f"{GITHUB_API}/repos/{repository}/actions/workflows/{workflow_file}/runs?{query}",
            github_token,
        )
        if not isinstance(payload, dict) or not isinstance(payload.get("workflow_runs"), list):
            raise RuntimeError(f"GitHub returned invalid workflow runs for {label}")
        workflow_runs[label] = payload["workflow_runs"]
    health = evaluate_monitored_workflows(workflow_runs)

    output_path = os.environ.get("GITHUB_OUTPUT")
    if not health["stale"]:
        for label, result in health["results"].items():
            print(f"{label} healthy: {result.get('reason')}")
        if output_path:
            with open(output_path, "a", encoding="utf-8") as output:
                output.write("alert=false\n")
        return

    alert_key = health["alert_key"]
    recovery_key = "paper-watchdog-recovery-" + alert_key

    # Recovery and notification use independent durable deduplication state.
    if should_dispatch_recovery(repository, github_token, recovery_key):
        try:
            dispatch_execution_watchdog(repository, github_token)
            with open(".paper-watchdog-recovery", "w", encoding="utf-8") as marker:
                marker.write(recovery_key + "\n")
            if output_path:
                with open(output_path, "a", encoding="utf-8") as output:
                    output.write("recovery=true\n")
                    output.write("recovery_artifact_name=" + recovery_key + "\n")
            print("Requested guarded execution-watchdog recovery check.")
        except (HTTPError, URLError, TimeoutError, OSError, ValueError, RuntimeError) as exc:
            warning = (
                "Could not dispatch guarded execution-watchdog recovery check "
                f"({type(exc).__name__}); recovery remains eligible for retry."
            )
            print(f"::warning::{warning}")
            print(warning)
    else:
        print("Recovery already dispatched or deduplication unavailable: " + recovery_key)

    already_alerted = not should_send_alert(repository, github_token, alert_key)
    if already_alerted:
        print(f"Watchdog alert already sent for this stale window: {alert_key}")
        if output_path:
            with open(output_path, "a", encoding="utf-8") as output:
                output.write("alert=false\n")
    else:
        overdue_lines = []
        for label, result in health["stale_workflows"].items():
            age_minutes = (
                "never" if not math.isfinite(result["age_seconds"])
                else f"{result['age_seconds'] / 60:.0f} minutes"
            )
            last_success = result.get("last_success_at") or "no successful scheduled run found"
            if result.get("cadence_gap_count", 0):
                overdue_lines.append(
                    f"- {label}: {result['cadence_gap_count']} schedule gap(s) over "
                    f"15 minutes; maximum {result['max_cadence_gap_minutes']:.1f} minutes; "
                    f"last success {last_success}; elapsed {age_minutes}"
                )
            else:
                overdue_lines.append(f"- {label}: last success {last_success}; elapsed {age_minutes}")
        message = (
            "🚨 FANDOGH ULTIMATE AI — PAPER WATCHDOG\n"
            "Scheduled workflow health issue:\n"
            + "\n".join(overdue_lines)
            + "\nNo trade was placed by this watchdog. Check GitHub Actions."
        )
        send_telegram_alert(telegram_token, chat_id, message)

        marker_path = ".paper-watchdog-alert"
        with open(marker_path, "w", encoding="utf-8") as marker:
            marker.write(alert_key + "\n")
        if output_path:
            with open(output_path, "a", encoding="utf-8") as output:
                output.write("alert=true\n")
                output.write(f"artifact_name={alert_key}\n")
        print(f"Sent one watchdog alert for stale scheduled cycle: {alert_key}")


if __name__ == "__main__":
    main()
