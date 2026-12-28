"""Read-only integrity audit for archived Toobit low-timeframe candles."""
import argparse
import csv
import json
import math
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

FEEDS = {
    "BTC_USDT_PERPETUAL": {"symbol": "BTC-SWAP-USDT", "intervals": {"5m": 300_000, "15m": 900_000}},
    "XAU_USDT_PERPETUAL": {"symbol": "XAU-SWAP-USDT", "intervals": {"5m": 300_000, "15m": 900_000}},
}
FIELDS = ("time", "open", "high", "low", "close", "volume")
REQUIRED_BACKTEST_DAYS = 90
MILLISECONDS_PER_DAY = 86_400_000


def _utc(timestamp_ms):
    return datetime.fromtimestamp(timestamp_ms / 1000, timezone.utc).isoformat()


def _coverage_days(unique_timestamps, interval_ms):
    """Return inclusive observed candle coverage in days."""
    if not unique_timestamps:
        return 0.0
    duration_ms = unique_timestamps[-1] - unique_timestamps[0] + interval_ms
    return round(duration_ms / MILLISECONDS_PER_DAY, 6)


def audit_feed(root, market_key, interval, interval_ms, now_ms=None):
    """Audit every CSV partition for schema, candle validity, duplicates and gaps."""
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

    status = (
        "ISSUES_FOUND" if errors or duplicate_count or gaps
        else "EMPTY" if not timestamps
        else "INTEGRITY_OK"
    )
    coverage_days = _coverage_days(unique, interval_ms)
    backtest_ready = (
        status == "INTEGRITY_OK" and coverage_days >= REQUIRED_BACKTEST_DAYS
    )
    return {
        "market": market_key,
        "symbol": FEEDS[market_key]["symbol"],
        "interval": interval,
        "status": status,
        "file_count": len(files),
        "row_count": len(timestamps),
        "unique_candle_count": len(unique),
        "coverage_days": coverage_days,
        "required_backtest_days": REQUIRED_BACKTEST_DAYS,
        "days_remaining_for_backtest": round(
            max(0.0, REQUIRED_BACKTEST_DAYS - coverage_days), 6
        ),
        "backtest_ready": backtest_ready,
        "duplicate_count": duplicate_count,
        "gap_count": len(gaps),
        "missing_candle_count_between_rows": missing_count,
        "first_candle_utc": _utc(unique[0]) if unique else None,
        "last_candle_utc": _utc(unique[-1]) if unique else None,
        "partitions": partition_rows,
        "gaps": gaps[:100],
        "errors": errors[:100],
        "truncated_details": len(gaps) > 100 or len(errors) > 100,
    }


def audit_archive(root="data/market_history", now_ms=None):
    reports = [
        audit_feed(root, market_key, interval, interval_ms, now_ms)
        for market_key, config in FEEDS.items()
        for interval, interval_ms in config["intervals"].items()
    ]
    clean = all(report["status"] == "INTEGRITY_OK" for report in reports)
    backtest_ready = all(report["backtest_ready"] for report in reports)
    return {
        "audit": "TOOBIT_ARCHIVE_INTEGRITY",
        "read_only": True,
        "overall_status": "INTEGRITY_OK" if clean else "ISSUES_FOUND",
        "backtest_readiness": "READY" if backtest_ready else "COLLECTING_HISTORY",
        "backtest_ready": backtest_ready,
        "required_backtest_days": REQUIRED_BACKTEST_DAYS,
        "feeds": reports,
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
        "backtest_ready": report["backtest_ready"],
        "feeds": [
            {
                "market": feed["market"],
                "interval": feed["interval"],
                "status": feed["status"],
                "rows": feed["row_count"],
                "coverage_days": feed["coverage_days"],
                "days_remaining_for_backtest": feed["days_remaining_for_backtest"],
                "backtest_ready": feed["backtest_ready"],
                "gaps": feed["gap_count"],
                "duplicates": feed["duplicate_count"],
                "errors": len(feed["errors"]),
            }
            for feed in report["feeds"]
        ],
    }, ensure_ascii=False, indent=2))
    if report["overall_status"] != "INTEGRITY_OK":
        raise SystemExit(1)


if __name__ == "__main__":
    main()
