"""Collect spaced, isolated shadow snapshots without Telegram or paper orders."""
import json
import os
import time
from datetime import datetime, timezone

from run_shadow_cycle import run_shadow_cycle


def run_shadow_series(
    cycles=3,
    interval_seconds=300,
    cycle_runner=run_shadow_cycle,
    output_path="shadow_series.json",
):
    if isinstance(cycles, bool) or not isinstance(cycles, int) or cycles < 1 or cycles > 6:
        raise ValueError("cycles must be an integer from 1 to 6")
    if (
        isinstance(interval_seconds, bool)
        or not isinstance(interval_seconds, (int, float))
        or interval_seconds < 0
        or interval_seconds > 900
    ):
        raise ValueError("interval_seconds must be between 0 and 900")

    started = datetime.now(timezone.utc).isoformat()
    snapshots = []

    for index in range(cycles):
        snapshot_path = f"shadow_cycle_{index + 1}.json"
        snapshot = cycle_runner(output_path=snapshot_path)
        snapshots.append(snapshot)
        print(f"Completed shadow snapshot {index + 1}/{cycles}")
        if index + 1 < cycles and interval_seconds:
            time.sleep(interval_seconds)

    summary = {
        "mode": "SHADOW_READ_ONLY_SERIES",
        "started_at": started,
        "completed_at": datetime.now(timezone.utc).isoformat(),
        "cycle_count": len(snapshots),
        "interval_seconds": interval_seconds,
        "markets": {},
        "snapshots": snapshots,
    }

    markets = sorted({
        market
        for snapshot in snapshots
        for market in snapshot.get("markets", {})
    })
    for market in markets:
        market_rows = [
            snapshot.get("markets", {}).get(market, {})
            for snapshot in snapshots
        ]
        statuses = {}
        rejection_reasons = {}
        unique_opportunities = set()
        opportunity_records_seen = 0
        for snapshot_index, snapshot in enumerate(snapshots):
            for opportunity_index, opportunity in enumerate(snapshot.get("opportunity_audit", [])):
                if opportunity.get("market") != market:
                    continue
                opportunity_records_seen += 1
                opportunity_id = opportunity.get("opportunity_id")
                if not opportunity_id:
                    opportunity_id = "|".join(str(opportunity.get(field, "")) for field in (
                        "market", "direction", "signal_candle_time"
                    ))
                if opportunity_id.strip("|"):
                    unique_opportunities.add(opportunity_id)
                else:
                    unique_opportunities.add(f"snapshot:{snapshot_index}:record:{opportunity_index}")
                for event in opportunity.get("events", []):
                    status = str(event.get("status", "UNKNOWN"))
                    statuses[status] = statuses.get(status, 0) + 1
                    reason = event.get("reason")
                    if reason and status.startswith("REJECTED_"):
                        rejection_reasons[reason] = rejection_reasons.get(reason, 0) + 1

        summary["markets"][market] = {
            "data_ok_cycles": sum(row.get("data_status") == "OK" for row in market_rows),
            "analysis_ok_cycles": sum(row.get("analysis_status") == "OK" for row in market_rows),
            "candidate_cycles": sum(bool(row.get("candidate_signal")) for row in market_rows),
            "unique_directional_opportunities": len(unique_opportunities),
            "opportunity_records_seen_across_snapshots": opportunity_records_seen,
            "audit_status_counts": statuses,
            "rejection_reason_counts": rejection_reasons,
        }

    destination = os.path.abspath(output_path)
    os.makedirs(os.path.dirname(destination), exist_ok=True)
    temporary = destination + ".tmp"
    with open(temporary, "w", encoding="utf-8") as handle:
        json.dump(summary, handle, ensure_ascii=False, indent=2, allow_nan=False)
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(temporary, destination)

    print(json.dumps({
        "mode": summary["mode"],
        "cycle_count": summary["cycle_count"],
        "markets": summary["markets"],
        "output": destination,
    }, ensure_ascii=False, indent=2))
    return summary


if __name__ == "__main__":
    run_shadow_series()
