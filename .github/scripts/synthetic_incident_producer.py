"""Build a bounded, non-operational Sentinel failure fixture for workflow_run E2E tests."""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path


def build_synthetic_incident_envelope(run_id, repository, server_url, created_at=None):
    if isinstance(run_id, bool) or not isinstance(run_id, int) or run_id <= 0:
        raise ValueError("run_id must be a positive integer")
    repository = str(repository or "").strip("/")
    server_url = str(server_url or "https://github.com").rstrip("/")
    if not repository or not server_url.startswith("https://"):
        raise ValueError("A valid repository and HTTPS server URL are required")
    timestamp = created_at or datetime.now(timezone.utc).isoformat()
    run_url = f"{server_url}/{repository}/actions/runs/{run_id}"
    return {
        "schema_version": 1,
        "incident": {
            "kind": "synthetic_failure_handoff",
            "component": "FANDOGH Sentinel Failure Handoff E2E",
            "run_id": run_id,
            "conclusion": "failure",
            "detail": "Controlled synthetic fixture; no production component failed.",
            "evidence_ref": run_url,
        },
        "run": {
            "id": run_id,
            "name": "FANDOGH Sentinel Failure Handoff E2E",
            "status": "completed",
            "conclusion": "failure",
            "created_at": timestamp,
            "html_url": run_url,
        },
        "jobs": [{
            "id": 1,
            "name": "synthetic-failure",
            "status": "completed",
            "conclusion": "failure",
            "steps": [{
                "name": "Controlled synthetic failure",
                "status": "completed",
                "conclusion": "failure",
            }],
        }],
        "log_excerpt": (
            "Controlled synthetic test signature: GitHub API rate limit exceeded: 429. "
            "No request was sent to GitHub API. token=[REDACTED]"
        ),
    }


def write_synthetic_incident_envelope(path, run_id, repository, server_url, created_at=None):
    target = Path(path).resolve()
    workspace = Path.cwd().resolve()
    if workspace not in target.parents:
        raise ValueError("Synthetic incident output must remain inside workspace")
    payload = build_synthetic_incident_envelope(
        run_id, repository, server_url, created_at
    )
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    if len(encoded.encode("utf-8")) > 100_000:
        raise ValueError("Synthetic incident payload exceeds 100 KB")
    target.write_text(encoded + "\n", encoding="utf-8")
    return payload
