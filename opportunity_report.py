import argparse
import json
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path


def _text(value, limit=240):
    if value is None:
        return ""
    return str(value).strip()[:limit]


def build_report(records, generated_at=None):
    if not isinstance(records, list):
        raise ValueError("Opportunity state must be a JSON list")

    generated_at = generated_at or datetime.now(timezone.utc).isoformat()
    market_counts = Counter()
    timeframe_counts = Counter()
    direction_counts = Counter()
    status_counts = Counter()
    reason_counts = Counter()
    event_status_counts = Counter()
    by_market_status = defaultdict(Counter)
    by_market_timeframe_status = defaultdict(lambda: defaultdict(Counter))
    by_market_timeframe_reasons = defaultdict(lambda: defaultdict(Counter))
    samples = []
    replay_status_counts = Counter()
    replay_outcome_counts = Counter()
    replay_by_market = defaultdict(Counter)
    replay_plan_count = 0
    replay_finalized_count = 0
    total_events = 0
    total_occurrences = 0

    normalized = []
    for record in records:
        if not isinstance(record, dict):
            continue
        market = _text(record.get("market"), 40) or "UNKNOWN"
        timeframe = _text(record.get("timeframe"), 12).lower() or "UNKNOWN"
        direction = _text(record.get("direction"), 12) or "UNKNOWN"
        status = _text(record.get("latest_status"), 80) or "UNKNOWN"
        reason = _text(record.get("latest_reason"), 240) or "No reason recorded"
        events = record.get("events", [])
        if not isinstance(events, list):
            events = []

        market_counts[market] += 1
        timeframe_counts[timeframe] += 1
        direction_counts[direction] += 1
        status_counts[status] += 1
        by_market_status[market][status] += 1
        by_market_timeframe_status[market][timeframe][status] += 1
        by_market_timeframe_reasons[market][timeframe][reason] += 1
        reason_counts[reason] += 1

        occurrence_count = 0
        for event in events:
            if not isinstance(event, dict):
                continue
            event_status = _text(event.get("status"), 80) or "UNKNOWN"
            event_status_counts[event_status] += 1
            raw_occurrences = event.get("occurrences", 1)
            try:
                parsed_occurrences = int(raw_occurrences)
            except (TypeError, ValueError, OverflowError):
                parsed_occurrences = 1
            if isinstance(raw_occurrences, bool) or parsed_occurrences < 1:
                parsed_occurrences = 1
            occurrence_count += parsed_occurrences
            total_events += 1
        total_occurrences += occurrence_count

        replay_plan = record.get("replay_plan")
        replay_result = record.get("replay_result")
        replay_status = _text(record.get("replay_status"), 60) or (
            "PLAN_RECORDED" if isinstance(replay_plan, dict) else "NOT_ELIGIBLE"
        )
        replay_outcome = (
            _text(replay_result.get("outcome"), 40)
            if isinstance(replay_result, dict) else ""
        )
        replay_status_counts[replay_status] += 1
        replay_by_market[market][replay_status] += 1
        if isinstance(replay_plan, dict):
            replay_plan_count += 1
        if isinstance(replay_result, dict):
            replay_finalized_count += 1
            replay_outcome_counts[replay_outcome or "UNKNOWN"] += 1

        normalized.append({
            "market": market,
            "timeframe": timeframe,
            "direction": direction,
            "status": status,
            "reason": reason,
            "updated_at": _text(record.get("updated_at"), 80),
            "event_count": len([e for e in events if isinstance(e, dict)]),
            "occurrences": occurrence_count,
            "replay_status": replay_status,
            "replay_outcome": replay_outcome,
            "replay_candles_examined": (
                replay_result.get("candles_examined")
                if isinstance(replay_result, dict) else len(record.get("replay_candles", []))
                if isinstance(record.get("replay_candles"), list) else 0
            ),
        })

    normalized.sort(key=lambda item: item["updated_at"], reverse=True)
    for item in normalized[:25]:
        samples.append(item)

    return {
        "generated_at": generated_at,
        "scope": "all persisted live opportunity records; no market re-analysis",
        "summary": {
            "unique_opportunities": len(normalized),
            "lifecycle_events": total_events,
            "collapsed_observations": total_occurrences,
            "markets": dict(sorted(market_counts.items())),
            "timeframes": dict(sorted(timeframe_counts.items())),
            "market_timeframe_breakdown": {
                market: {
                    timeframe: dict(sorted(statuses.items()))
                    for timeframe, statuses in sorted(timeframes.items())
                }
                for market, timeframes in sorted(by_market_timeframe_status.items())
            },
            "market_timeframe_top_reasons": {
                market: {
                    timeframe: [
                        {"reason": reason, "count": count}
                        for reason, count in reasons.most_common(10)
                    ]
                    for timeframe, reasons in sorted(timeframes.items())
                }
                for market, timeframes in sorted(by_market_timeframe_reasons.items())
            },
            "directions": dict(sorted(direction_counts.items())),
            "latest_statuses": dict(sorted(status_counts.items())),
            "event_statuses": dict(sorted(event_status_counts.items())),
            "rejected_opportunity_replay": {
                "plans_recorded": replay_plan_count,
                "finalized_replays": replay_finalized_count,
                "statuses": dict(sorted(replay_status_counts.items())),
                "outcomes": dict(sorted(replay_outcome_counts.items())),
                "market_statuses": {
                    market: dict(sorted(counts.items()))
                    for market, counts in sorted(replay_by_market.items())
                },
                "interpretation": "Counterfactual OHLC diagnostics only; not fills or realized PnL.",
            },
            "top_latest_reasons": [
                {"reason": reason, "count": count}
                for reason, count in reason_counts.most_common(15)
            ],
            "market_status_breakdown": {
                market: dict(sorted(counts.items()))
                for market, counts in sorted(by_market_status.items())
            },
        },
        "most_recent_opportunities": samples,
    }


def main():
    parser = argparse.ArgumentParser(description="Summarize persisted FANDOGH opportunity audit")
    parser.add_argument("--input", default="opportunities.json")
    parser.add_argument("--output", default="opportunity_report.json")
    args = parser.parse_args()

    source = Path(args.input)
    if not source.is_file():
        raise SystemExit(f"Opportunity audit file not found: {source}")
    try:
        records = json.loads(source.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise SystemExit("Opportunity audit file is unreadable or invalid") from exc

    report = build_report(records)
    Path(args.output).write_text(
        json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
        encoding="utf-8",
    )
    summary = report["summary"]
    print(
        "Opportunity report generated: "
        f"{summary['unique_opportunities']} unique opportunities, "
        f"{summary['lifecycle_events']} lifecycle events."
    )


if __name__ == "__main__":
    main()
