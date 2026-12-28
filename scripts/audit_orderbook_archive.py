"""Read-only quality and cadence audit for archived Toobit perpetual order books."""
import argparse
import csv
import json
import os
import statistics
from datetime import datetime, timezone
from pathlib import Path
import sys

# Running this file by path sets sys.path[0] to scripts/, not the repository root.
REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
if str(REPOSITORY_ROOT) not in sys.path:
    sys.path.insert(0, str(REPOSITORY_ROOT))

from orderbook_archive_loader import MARKETS, REQUIRED_FIELDS, _validate_row

ARCHIVE_ROOT = Path("data/order_book_history")
EXPECTED_INTERVAL_MS = 5 * 60 * 1000
MAX_FRESH_AGE_MS = 15 * 60 * 1000
MAX_MEDIAN_GAP_MS = 10 * 60 * 1000
MAX_SINGLE_GAP_MS = 15 * 60 * 1000


def audit_market(root, market, now_ms=None):
    if market not in MARKETS:
        raise ValueError(f"Unsupported market: {market}")
    market_key, symbol = MARKETS[market]
    now_ms = int(now_ms if now_ms is not None else datetime.now(timezone.utc).timestamp() * 1000)
    folder = Path(root) / market_key / "5m"
    files = sorted(folder.glob("*.csv")) if folder.exists() else []
    rows_by_time = {}
    errors = []

    for path in files:
        try:
            with path.open("r", newline="", encoding="utf-8") as handle:
                reader = csv.DictReader(handle)
                if not reader.fieldnames or not REQUIRED_FIELDS.issubset(reader.fieldnames):
                    errors.append({"file": path.name, "error": "INVALID_OR_MISSING_HEADER"})
                    continue
                for line_number, row in enumerate(reader, start=2):
                    try:
                        validated = _validate_row(row, market, symbol, path.stem)
                        timestamp = validated["timestamp_ms"]
                        if timestamp > now_ms + 5000:
                            raise ValueError("FUTURE_SNAPSHOT")
                        previous = rows_by_time.get(timestamp)
                        if previous is not None:
                            if (
                                previous["best_bid"] != validated["best_bid"]
                                or previous["best_ask"] != validated["best_ask"]
                            ):
                                raise ValueError("CONFLICTING_DUPLICATE_TIMESTAMP")
                            continue
                        rows_by_time[timestamp] = validated
                    except (KeyError, TypeError, ValueError, OverflowError) as error:
                        errors.append({
                            "file": path.name,
                            "line": line_number,
                            "error": str(error) or "MALFORMED_ROW",
                        })
        except OSError as error:
            errors.append({"file": path.name, "error": f"READ_ERROR:{type(error).__name__}"})

    timestamps = sorted(rows_by_time)
    gaps = [right - left for left, right in zip(timestamps, timestamps[1:])]
    latest_age = now_ms - timestamps[-1] if timestamps else None
    median_gap = statistics.median(gaps) if gaps else None
    max_gap = max(gaps) if gaps else None
    cadence_ok = bool(gaps) and median_gap <= MAX_MEDIAN_GAP_MS and max_gap <= MAX_SINGLE_GAP_MS
    freshness_ok = latest_age is not None and 0 <= latest_age <= MAX_FRESH_AGE_MS

    if errors:
        status = "INTEGRITY_ERROR"
    elif not timestamps:
        status = "NO_DATA"
    elif not freshness_ok:
        status = "STALE"
    elif not cadence_ok:
        status = "SPARSE"
    else:
        status = "FRESH_AND_REGULAR"

    return {
        "market": market,
        "symbol": symbol,
        "source": "TOOBIT_USDT_PERPETUAL_ORDER_BOOK_ARCHIVE",
        "status": status,
        "snapshot_count": len(timestamps),
        "partition_files": len(files),
        "first_snapshot_utc": datetime.fromtimestamp(timestamps[0] / 1000, timezone.utc).isoformat() if timestamps else None,
        "last_snapshot_utc": datetime.fromtimestamp(timestamps[-1] / 1000, timezone.utc).isoformat() if timestamps else None,
        "latest_age_minutes": round(latest_age / 60000, 3) if latest_age is not None else None,
        "expected_interval_minutes": EXPECTED_INTERVAL_MS / 60000,
        "median_observed_gap_minutes": round(median_gap / 60000, 3) if median_gap is not None else None,
        "max_observed_gap_minutes": round(max_gap / 60000, 3) if max_gap is not None else None,
        "gaps_over_15m": sum(gap > MAX_SINGLE_GAP_MS for gap in gaps),
        "cadence_ok": cadence_ok,
        "freshness_ok": freshness_ok,
        "integrity_errors": errors,
        "depth_quantity_unit": "UNVERIFIED_BY_PUBLIC_SPEC",
        "depth_impact_estimation_allowed": False,
        "execution_fill_claim": False,
    }


def audit_archive(root=ARCHIVE_ROOT, now_ms=None):
    markets = [audit_market(root, market, now_ms=now_ms) for market in MARKETS]
    if any(item["integrity_errors"] for item in markets):
        overall = "INTEGRITY_ERROR"
    elif any(item["status"] in ("NO_DATA", "STALE", "SPARSE") for item in markets):
        overall = "INCOMPLETE_OR_STALE_COVERAGE"
    else:
        overall = "INTEGRITY_OK_FRESH_REGULAR"
    return {
        "overall_status": overall,
        "archive": "TOOBIT_USDT_PERPETUAL_ORDER_BOOK",
        "schedule_target_minutes": 5,
        "freshness_limit_minutes": 15,
        "median_gap_limit_minutes": 10,
        "maximum_gap_limit_minutes": 15,
        "markets": markets,
        "interpretation": "Coverage and archive integrity only; not continuous order-book data, fills, market impact, or profitability.",
    }


def render_quality_summary(report):
    """Render a concise GitHub Actions summary without changing audit pass/fail semantics."""
    lines = [
        "## Toobit USDT Perpetual Order-Book Archive",
        "",
        f'**Coverage status:** {report["overall_status"]}',
        "",
        "| Market | Status | Snapshots | Median gap (min) | Max gap (min) | Latest age (min) |",
        "|---|---:|---:|---:|---:|---:|",
    ]
    for item in report["markets"]:
        median = item["median_observed_gap_minutes"]
        maximum = item["max_observed_gap_minutes"]
        age = item["latest_age_minutes"]
        lines.append(
            f'| {item["market"]} | {item["status"]} | {item["snapshot_count"]} '
            f'| {median if median is not None else "n/a"} '
            f'| {maximum if maximum is not None else "n/a"} '
            f'| {age if age is not None else "n/a"} |'
        )
    lines.extend([
        "",
        "A successful workflow means collection and audit commands executed. It does **not** mean sampling coverage is complete.",
        "Order-book depth impact and execution-fill claims remain disabled while quantity units are unverified.",
    ])
    if report["overall_status"] == "INCOMPLETE_OR_STALE_COVERAGE":
        lines.extend([
            "",
            "**Warning:** snapshots are missing, stale, or too sparse for reliable historical order-book research.",
        ])
    elif report["overall_status"] == "INTEGRITY_ERROR":
        lines.extend([
            "",
            "**Error:** archive integrity checks found malformed or conflicting records.",
        ])
    return "\n".join(lines) + "\n"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", default=str(ARCHIVE_ROOT))
    parser.add_argument("--output", default="orderbook_archive_quality_report.json")
    args = parser.parse_args()
    report = audit_archive(args.root)
    Path(args.output).write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps(report, indent=2, sort_keys=True))

    summary = render_quality_summary(report)
    summary_path = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary_path:
        with Path(summary_path).open("a", encoding="utf-8") as handle:
            handle.write(summary)
    if report["overall_status"] == "INCOMPLETE_OR_STALE_COVERAGE":
        print("::warning title=Order-book coverage incomplete::Snapshots are stale or too sparse for reliable historical order-book research.")
    if report["overall_status"] == "INTEGRITY_ERROR":
        raise SystemExit(1)


if __name__ == "__main__":
    main()
