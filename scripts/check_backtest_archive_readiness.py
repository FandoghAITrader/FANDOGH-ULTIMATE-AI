"""Gate a PAPER walk-forward run on fresh, contiguous Toobit Futures auxiliary history."""
import argparse
import json
import math
from pathlib import Path

try:
    from audit_market_history_archive import (
        audit_archive,
        required_auxiliary_coverage_days,
    )
except ImportError:
    from scripts.audit_market_history_archive import (
        audit_archive,
        required_auxiliary_coverage_days,
    )


MARKET_KEYS = {
    "BTC/USD": "BTC_USDT_PERPETUAL",
    "XAU/USD": "XAU_USDT_PERPETUAL",
}
AUXILIARY_TIMEFRAMES = {
    "1h": ("5m", "15m"),
    "4h": ("15m",),
}


def evaluate_archive_readiness(report, market, timeframe, days):
    if not isinstance(report, dict) or not isinstance(report.get("feeds"), list):
        raise ValueError("archive report must contain a feed list")
    if market not in ("ALL", *MARKET_KEYS):
        raise ValueError("unsupported market")
    if timeframe not in ("1h", "4h", "ALL"):
        raise ValueError("unsupported timeframe")
    if isinstance(days, bool) or not isinstance(days, int) or days <= 0:
        raise ValueError("days must be a positive integer")

    evaluations = (
        (("1h", days, AUXILIARY_TIMEFRAMES["1h"]),
         ("4h", days, AUXILIARY_TIMEFRAMES["4h"]))
        if timeframe == "ALL"
        else ((timeframe, days, AUXILIARY_TIMEFRAMES[timeframe]),)
    )
    selected_markets = (
        tuple(MARKET_KEYS.values()) if market == "ALL"
        else (MARKET_KEYS[market],)
    )
    feed_lookup = {}
    for item in report["feeds"]:
        if not isinstance(item, dict):
            continue
        key = (item.get("market"), item.get("interval"))
        if key in feed_lookup:
            raise ValueError(f"duplicate archive feed entry: {key}")
        feed_lookup[key] = item

    checks = []
    failures = []
    for selected_timeframe, target_days, intervals in evaluations:
        for market_key in selected_markets:
            for interval in intervals:
                required_days = required_auxiliary_coverage_days(
                    target_days, selected_timeframe, interval
                )
                feed = feed_lookup.get((market_key, interval))
                status = feed.get("status") if feed else "MISSING"
                freshness = feed.get("freshness_status") if feed else "MISSING"
                try:
                    coverage = float(feed.get("coverage_days")) if feed else None
                except (TypeError, ValueError, OverflowError):
                    coverage = None
                coverage_valid = (
                    coverage is not None
                    and math.isfinite(coverage)
                    and coverage >= 0
                )
                ready = (
                    feed is not None
                    and status == "INTEGRITY_OK"
                    and freshness == "FRESH"
                    and coverage_valid
                    and coverage >= required_days
                )
                check = {
                    "market": market_key,
                    "timeframe": selected_timeframe,
                    "interval": interval,
                    "required_coverage_days": round(required_days, 6),
                    "available_coverage_days": (
                        round(coverage, 6) if coverage_valid else None
                    ),
                    "coverage_valid": coverage_valid,
                    "feed_status": status,
                    "freshness_status": freshness,
                    "ready": ready,
                }
                checks.append(check)
                if not ready:
                    coverage_label = (
                        f"{coverage:.3f}" if coverage_valid else "INVALID"
                    )
                    failures.append(
                        f"{market_key}/{interval} for {selected_timeframe}/{target_days}d "
                        f"is not ready (status={status}, freshness={freshness}, "
                        f"coverage={coverage_label}/{required_days:.3f}d)"
                    )

    all_feeds_healthy = all(
        check["feed_status"] == "INTEGRITY_OK"
        and check["freshness_status"] == "FRESH"
        and check["coverage_valid"]
        for check in checks
    )
    status = (
        "READY" if not failures
        else "WAITING_FOR_HISTORY" if all_feeds_healthy
        else "BLOCKED"
    )
    return {
        "status": status,
        "ready": not failures,
        "deferred": status == "WAITING_FOR_HISTORY",
        "market": market,
        "timeframe": timeframe,
        "days": days,
        "checks": checks,
        "failures": failures,
        "safety": {
            "read_only": True,
            "paper_only": True,
            "exchange_order_submission": False,
        },
    }


def readiness_exit_code(readiness):
    """Return 2 only for healthy-but-insufficient history; hard faults stay 1."""
    if not isinstance(readiness, dict):
        return 1
    if readiness.get("ready") is True:
        return 0
    if readiness.get("status") == "WAITING_FOR_HISTORY":
        return 2
    return 1


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--market", choices=("ALL", *MARKET_KEYS), required=True)
    parser.add_argument("--timeframe", choices=("1h", "4h", "ALL"), required=True)
    parser.add_argument("--days", type=int, required=True)
    parser.add_argument("--root", default="data/market_history")
    parser.add_argument("--output", default="archive_integrity_report.json")
    args = parser.parse_args()

    report = audit_archive(args.root)
    Path(args.output).write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    readiness = evaluate_archive_readiness(
        report, args.market, args.timeframe, args.days
    )
    print(json.dumps(readiness, ensure_ascii=False, indent=2))
    return readiness_exit_code(readiness)


if __name__ == "__main__":
    raise SystemExit(main())
