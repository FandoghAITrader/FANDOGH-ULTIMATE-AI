"""Sanitized diagnostic for the PAPER daily-loss guard.

Never emits prices, position sizes, balances, PnL amounts, or raw trade payloads.
"""
import json
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

from daily_loss_guard import DailyPaperLossGuard
from paper_metrics import PaperMetrics


def diagnose_records(records, now=None):
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    now = now.astimezone(timezone.utc)

    items = []
    counts = Counter()
    for record in records if isinstance(records, list) else []:
        if not isinstance(record, dict):
            continue
        if record.get("mode") != "PAPER_ONLY" or record.get("status") != "CLOSED":
            continue

        raw_closed_at = record.get("closed_at")
        parsed = DailyPaperLossGuard._timestamp(raw_closed_at)
        if raw_closed_at is None:
            timestamp_state = "MISSING"
            category = "MISSING_CLOSED_AT"
        elif parsed is None:
            timestamp_state = "INVALID"
            category = "INVALID_CLOSED_AT"
        else:
            timestamp_state = "VALID"
            if parsed.date() != now.date():
                category = "HISTORICAL_CLOSED_TRADE"
            else:
                net = PaperMetrics.trade_net_metrics(record)
                gross_r = PaperMetrics.trade_r_multiple(record)
                position = record.get("position_size")
                risk_amount = (
                    DailyPaperLossGuard._number(position.get("estimated_stop_loss"))
                    if isinstance(position, dict) else None
                )
                if net is not None or (
                    gross_r is not None and risk_amount is not None and risk_amount > 0
                ):
                    category = "MEASURABLE_TODAY"
                elif gross_r is None:
                    category = "GROSS_R_NOT_MEASURABLE"
                else:
                    category = "RISK_AMOUNT_NOT_MEASURABLE"

        counts[category] += 1
        items.append({
            "record_id": record.get("id"),
            "market": str(record.get("market") or "UNKNOWN")[:40],
            "timeframe": str(record.get("timeframe") or "UNKNOWN")[:12],
            "direction": str(record.get("direction") or "UNKNOWN")[:12],
            "result": str(record.get("result") or "UNKNOWN")[:20],
            "evaluation_status": str(record.get("evaluation_status") or "UNKNOWN")[:40],
            "closed_at_state": timestamp_state,
            "closed_date_utc": parsed.date().isoformat() if parsed else None,
            "category": category,
            "gross_r_available": PaperMetrics.trade_r_multiple(record) is not None,
            "net_metrics_available": PaperMetrics.trade_net_metrics(record) is not None,
            "position_size_present": isinstance(record.get("position_size"), dict),
            "estimated_stop_loss_present": (
                isinstance(record.get("position_size"), dict)
                and DailyPaperLossGuard._number(
                    record["position_size"].get("estimated_stop_loss")
                ) is not None
            ),
            "cost_model_present": isinstance(record.get("cost_model"), dict),
        })

    guard = DailyPaperLossGuard.evaluate(
        records,
        account_balance=1000.0,
        limit_percent=2.0,
        now=now,
    )
    return {
        "generated_at_utc": now.isoformat(),
        "scope": "metadata-only diagnostic; no trade state is modified",
        "summary": dict(sorted(counts.items())),
        "guard": {
            "blocked": guard.get("blocked"),
            "reason": guard.get("reason"),
            "unmeasured_trades": guard.get("unmeasured_trades"),
            "measured_trades": guard.get("measured_trades"),
            "daily_pnl_available": guard.get("daily_pnl") is not None,
        },
        "closed_paper_records": items,
    }


def main():
    source = Path("performance.json")
    if not source.is_file():
        raise SystemExit("Restored performance state not found")
    records = json.loads(source.read_text(encoding="utf-8"))
    report = diagnose_records(records)
    Path("daily_loss_guard_diagnostic.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False) + "\\n",
        encoding="utf-8",
    )
    print("Daily PAPER loss guard diagnostic summary:")
    print(json.dumps({"summary": report["summary"], "guard": report["guard"]}, ensure_ascii=False))


if __name__ == "__main__":
    main()
