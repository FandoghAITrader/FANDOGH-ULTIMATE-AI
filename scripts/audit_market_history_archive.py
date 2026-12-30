"""Read-only integrity, freshness, and target-specific coverage audit for Toobit Futures."""
import argparse
import csv
import json
import math
from datetime import datetime, timezone
from pathlib import Path

FEEDS = {
    "BTC_USDT_PERPETUAL": {"symbol": "BTC-SWAP-USDT", "intervals": {"5m": 300_000, "15m": 900_000}},
    "XAU_USDT_PERPETUAL": {"symbol": "XAU-SWAP-USDT", "intervals": {"5m": 300_000, "15m": 900_000}},
}
FIELDS = ("time", "open", "high", "low", "close", "volume")
REQUIRED_BACKTEST_DAYS = 90
LIFECYCLE_INTERVALS = {"1m": 60_000}
MILLISECONDS_PER_DAY = 86_400_000
SIGNAL_INTERVALS = {"1h": 3_600_000, "4h": 14_400_000}
WARMUP_CANDLES = 250
LOW_TIMEFRAME_CONTEXT_CANDLES = 60
MAX_STALENESS_INTERVALS = 12

# These targets reflect the production pipeline's actual auxiliary-history
# request: 250 main-timeframe warmup candles, then 60 completed lower-timeframe
# context candles before the first eligible signal.
BACKTEST_TARGETS = {
    "1h_16d": {"days": 16, "main_timeframe": "1h", "auxiliary_timeframes": ("5m", "15m")},
    "4h_60d": {"days": 60, "main_timeframe": "4h", "auxiliary_timeframes": ("15m",)},
    "1h_90d": {"days": 90, "main_timeframe": "1h", "auxiliary_timeframes": ("5m", "15m")},
    "4h_90d": {"days": 90, "main_timeframe": "4h", "auxiliary_timeframes": ("15m",)},
}


def _utc(timestamp_ms):
    return datetime.fromtimestamp(timestamp_ms / 1000, timezone.utc).isoformat()


def _coverage_days(unique_timestamps, interval_ms):
    """Return inclusive observed candle coverage in days."""
    if not unique_timestamps:
        return 0.0
    duration_ms = unique_timestamps[-1] - unique_timestamps[0] + interval_ms
    return round(duration_ms / MILLISECONDS_PER_DAY, 6)


def required_auxiliary_coverage_days(target_days, main_timeframe, auxiliary_timeframe):
    """Calculate lower-timeframe coverage after main warmup and context."""
    if main_timeframe not in SIGNAL_INTERVALS:
        raise ValueError("Unsupported main signal timeframe")
    auxiliary_interval = {
        "5m": 300_000,
        "15m": 900_000,
    }.get(auxiliary_timeframe)
    if auxiliary_interval is None:
        raise ValueError("Unsupported auxiliary timeframe")
    if isinstance(target_days, bool) or not isinstance(target_days, (int, float)) or target_days <= 0:
        raise ValueError("target_days must be positive")
    required_start_offset = (
        (WARMUP_CANDLES + 1) * SIGNAL_INTERVALS[main_timeframe]
        - LOW_TIMEFRAME_CONTEXT_CANDLES * auxiliary_interval
    )
    return round(max(0.0, float(target_days) - required_start_offset / MILLISECONDS_PER_DAY), 6)


def audit_feed(root, market_key, interval, interval_ms, now_ms=None):
    """Audit every CSV partition for schema, candle validity, duplicates, gaps and freshness."""
    root = Path(root)
    directory = root / market_key / interval
    files = sorted(directory.glob("*.csv")) if directory.exists() else []
    timestamps = []
    errors = []
    partition_rows = []
    now_ms = now_ms if now_ms is not None else int(datetime.now(timezone.utc).timestamp() * 1000)

    for path in files:
        file_count = 0
        try:
            with path.open("r", newline="", encoding="utf-8") as handle:
                reader = csv.DictReader(handle)
                if tuple(reader.fieldnames or ()) != FIELDS:
                    errors.append({"file": path.name, "error": "INVALID_HEADER"})
                    continue
                for line_number, row in enumerate(reader, start=2):
                    try:
                        timestamp = int(row["time"])
                        values = [float(row[key]) for key in FIELDS[1:]]
                        if not all(math.isfinite(value) for value in values):
                            raise ValueError("NON_FINITE_OHLCV")
                        open_price, high, low, close, volume = values
                        if (
                            timestamp <= 0 or timestamp % interval_ms != 0
                            or min(open_price, high, low, close) <= 0
                            or volume < 0 or high < low
                            or high < max(open_price, close)
                            or low > min(open_price, close)
                        ):
                            raise ValueError("INVALID_OHLCV")
                        if timestamp + interval_ms > now_ms:
                            raise ValueError("UNFINISHED_CANDLE")
                        day = datetime.fromtimestamp(timestamp / 1000, timezone.utc).strftime("%Y-%m-%d")
                        if path.stem != day:
                            raise ValueError("WRONG_UTC_PARTITION")
                        timestamps.append(timestamp)
                        file_count += 1
                    except (KeyError, TypeError, ValueError, OverflowError) as error:
                        errors.append({
                            "file": path.name,
                            "line": line_number,
                            "error": str(error) or "MALFORMED_ROW",
                        })
        except (OSError, UnicodeError, csv.Error) as error:
            errors.append({"file": path.name, "error": f"READ_ERROR:{type(error).__name__}"})
        partition_rows.append({"file": path.name, "rows": file_count})

    timestamps.sort()
    unique = sorted(set(timestamps))
    duplicate_count = len(timestamps) - len(unique)
    gaps = []
    missing_count = 0
    for previous, current in zip(unique, unique[1:]):
        delta = current - previous
        if delta != interval_ms:
            missing = max(0, delta // interval_ms - 1) if delta % interval_ms == 0 else None
            gaps.append({
                "after_utc": _utc(previous),
                "before_utc": _utc(current),
                "interval_steps": delta / interval_ms,
                "missing_candles": missing,
            })
            if missing is not None:
                missing_count += missing

    integrity_status = (
        "ISSUES_FOUND" if errors or duplicate_count or gaps
        else "EMPTY" if not timestamps
        else "INTEGRITY_OK"
    )
    coverage_days = _coverage_days(unique, interval_ms)
    last_closed_ms = unique[-1] + interval_ms if unique else None
    staleness_ms = max(0, now_ms - last_closed_ms) if last_closed_ms is not None else None
    freshness_limit_ms = interval_ms * MAX_STALENESS_INTERVALS
    freshness_status = (
        "UNKNOWN" if last_closed_ms is None
        else "STALE" if staleness_ms > freshness_limit_ms
        else "FRESH"
    )
    status = "STALE" if integrity_status == "INTEGRITY_OK" and freshness_status == "STALE" else integrity_status

    return {
        "market": market_key,
        "symbol": FEEDS[market_key]["symbol"],
        "interval": interval,
        "status": status,
        "integrity_status": integrity_status,
        "freshness_status": freshness_status,
        "staleness_minutes": round(staleness_ms / 60_000, 3) if staleness_ms is not None else None,
        "freshness_limit_minutes": round(freshness_limit_ms / 60_000, 3),
        "file_count": len(files),
        "row_count": len(timestamps),
        "unique_candle_count": len(unique),
        "duplicate_count": duplicate_count,
        "gap_count": len(gaps),
        "missing_candle_count_between_rows": missing_count,
        "coverage_days": coverage_days,
        "first_candle_utc": _utc(unique[0]) if unique else None,
        "last_candle_utc": _utc(unique[-1]) if unique else None,
        "last_closed_candle_utc": _utc(last_closed_ms) if last_closed_ms is not None else None,
        "partitions": partition_rows,
        "gaps": gaps[:100],
        "errors": errors[:100],
        "truncated_details": len(gaps) > 100 or len(errors) > 100,
    }


def _readiness_projection(feed, required_days):
    """Estimate remaining uninterrupted collection time; never project unhealthy feeds."""
    if (
        feed.get("status") != "INTEGRITY_OK"
        or feed.get("freshness_status") != "FRESH"
        or not feed.get("last_closed_candle_utc")
    ):
        return {
            "additional_contiguous_collection_days": None,
            "estimated_ready_at_utc": None,
            "estimate_status": "BLOCKED_UNHEALTHY_OR_MISSING_FEED",
        }
    remaining = max(0.0, required_days - float(feed["coverage_days"]))
    last_closed = datetime.fromisoformat(feed["last_closed_candle_utc"])
    estimated_ms = int((last_closed.timestamp() + remaining * 86_400) * 1000)
    return {
        "additional_contiguous_collection_days": round(remaining, 6),
        "estimated_ready_at_utc": _utc(estimated_ms),
        "estimate_status": "READY" if remaining == 0 else "CONDITIONAL_ON_CONTIGUOUS_COLLECTION",
    }


def _target_readiness(feed_lookup):
    targets = {}
    for target_name, target in BACKTEST_TARGETS.items():
        market_results = {}
        for market_key in FEEDS:
            auxiliary = {}
            for interval in target["auxiliary_timeframes"]:
                feed = feed_lookup[(market_key, interval)]
                required_days = required_auxiliary_coverage_days(
                    target["days"], target["main_timeframe"], interval
                )
                ready = (
                    feed["status"] == "INTEGRITY_OK"
                    and feed["freshness_status"] == "FRESH"
                    and feed["coverage_days"] >= required_days
                )
                projection = _readiness_projection(feed, required_days)
                auxiliary[interval] = {
                    "required_coverage_days": required_days,
                    "available_coverage_days": feed["coverage_days"],
                    "additional_contiguous_collection_days": projection["additional_contiguous_collection_days"],
                    "estimated_ready_at_utc": projection["estimated_ready_at_utc"],
                    "estimate_status": projection["estimate_status"],
                    "feed_status": feed["status"],
                    "freshness_status": feed["freshness_status"],
                    "ready": ready,
                }
            market_ready = all(item["ready"] for item in auxiliary.values())
            projected_dates = [
                datetime.fromisoformat(item["estimated_ready_at_utc"])
                for item in auxiliary.values()
                if item["estimated_ready_at_utc"] is not None
            ]
            market_results[market_key] = {
                "auxiliary_archive_ready": market_ready,
                "estimated_ready_at_utc": (
                    max(projected_dates).isoformat() if len(projected_dates) == len(auxiliary) else None
                ),
                "feeds": auxiliary,
            }
        target_ready = all(
            item["auxiliary_archive_ready"] for item in market_results.values()
        )
        market_dates = [
            datetime.fromisoformat(item["estimated_ready_at_utc"])
            for item in market_results.values()
            if item["estimated_ready_at_utc"] is not None
        ]
        targets[target_name] = {
            "days": target["days"],
            "main_timeframe": target["main_timeframe"],
            "auxiliary_archive_ready": target_ready,
            "estimated_ready_at_utc": (
                max(market_dates).isoformat() if len(market_dates) == len(market_results) else None
            ),
            "estimate_note": "Conditional projection assumes uninterrupted contiguous Toobit Futures archive collection; it is not a guarantee or a backtest pass.",
            "markets": market_results,
            "limitation": "Auxiliary archive readiness only; main-timeframe API history and funding completeness are checked by the production backtest itself.",
        }
    return targets


def audit_archive(root="data/market_history", now_ms=None):
    reports = [
        audit_feed(root, market_key, interval, interval_ms, now_ms)
        for market_key, config in FEEDS.items()
        for interval, interval_ms in config["intervals"].items()
    ]
    feed_lookup = {(item["market"], item["interval"]): item for item in reports}
    clean = all(report["status"] == "INTEGRITY_OK" for report in reports)
    lifecycle_reports = [
        audit_feed(root, market_key, interval, interval_ms, now_ms)
        for market_key in FEEDS
        for interval, interval_ms in LIFECYCLE_INTERVALS.items()
    ]
    lifecycle_clean = all(
        report["status"] == "INTEGRITY_OK" for report in lifecycle_reports
    )
    targets = _target_readiness(feed_lookup)
    ready_targets = [name for name, result in targets.items() if result["auxiliary_archive_ready"]]
    all_targets_ready = len(ready_targets) == len(targets)
    return {
        "audit": "TOOBIT_ARCHIVE_INTEGRITY",
        "read_only": True,
        "overall_status": "INTEGRITY_OK" if clean else "ISSUES_FOUND",
        "backtest_readiness": (
            "ALL_TARGET_AUXILIARY_ARCHIVES_READY" if all_targets_ready
            else "SOME_TARGET_AUXILIARY_ARCHIVES_READY" if ready_targets
            else "COLLECTING_HISTORY"
        ),
        "backtest_ready": bool(ready_targets),
        "all_targets_ready": all_targets_ready,
        "ready_targets": ready_targets,
        "targets": targets,
        "reference_full_history_days": REQUIRED_BACKTEST_DAYS,
        "max_staleness_intervals": MAX_STALENESS_INTERVALS,
        "feeds": reports,
        "lifecycle_archive_status": (
            "INTEGRITY_OK" if lifecycle_clean
            else "COLLECTING_LIFECYCLE_HISTORY"
            if all(item["status"] == "EMPTY" for item in lifecycle_reports)
            else "ISSUES_FOUND"
        ),
        "lifecycle_feeds": lifecycle_reports,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", default="data/market_history")
    parser.add_argument("--output", default="archive_integrity_report.json")
    args = parser.parse_args()
    report = audit_archive(args.root)
    Path(args.output).write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    print(json.dumps({
        "output": args.output,
        "overall_status": report["overall_status"],
        "backtest_readiness": report["backtest_readiness"],
        "ready_targets": report["ready_targets"],
        "feeds": [
            {
                "market": feed["market"],
                "interval": feed["interval"],
                "status": feed["status"],
                "freshness": feed["freshness_status"],
                "rows": feed["row_count"],
                "coverage_days": feed["coverage_days"],
                "gaps": len(feed["gaps"]),
                "duplicates": feed["duplicate_count"] if "duplicate_count" in feed else None,
                "errors": len(feed["errors"]),
            }
            for feed in report["feeds"]
        ],
    }, ensure_ascii=False, indent=2))
    if report["overall_status"] != "INTEGRITY_OK":
        raise SystemExit(1)


if __name__ == "__main__":
    main()
