"""Finalize the per-run Toobit archive report after publication."""
import json
import os
from datetime import datetime, timezone
from pathlib import Path

report_path = Path("toobit_history_collection_run.json")
if report_path.exists():
    report = json.loads(report_path.read_text(encoding="utf-8"))
else:
    report = {
        "read_only": True, "trading_enabled": False, "feeds": [],
        "collectors": [], "collector_errors": ["diagnostic report missing"],
        "overall_status": "ERROR",
    }
report.setdefault("run", {}).update({
    "run_id": os.getenv("GITHUB_RUN_ID"),
    "run_attempt": os.getenv("GITHUB_RUN_ATTEMPT"),
    "event": os.getenv("GITHUB_EVENT_NAME"),
    "workflow_ref": os.getenv("GITHUB_WORKFLOW_REF"),
    "head_sha": os.getenv("GITHUB_SHA"),
})
outcome = os.getenv("ARCHIVE_PUBLISH_OUTCOME", "unknown").lower()
report["publication"] = {
    "status": "PUBLISHED" if outcome == "success" else "ERROR",
    "workflow_step_outcome": outcome,
}
if outcome != "success":
    report.setdefault("collector_errors", []).append(
        "archive publication outcome: " + outcome
    )
    report["overall_status"] = "ERROR"
if any(feed.get("status") != "ARCHIVED" and feed.get("status") != "NO_NEW_CLOSED_CANDLES"
       for feed in report.get("feeds", [])):
    report["overall_status"] = "ERROR"
report["finished_at_utc"] = datetime.now(timezone.utc).isoformat()
report_path.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
print(json.dumps({
    "overall_status": report["overall_status"],
    "publication": report["publication"]["status"],
    "feeds": len(report.get("feeds", [])),
}))
