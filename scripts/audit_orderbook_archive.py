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
RECENT_WINDOW_MS = 6 * 60 * 60 * 1000
SHORT_WINDOW_MS = 30 * 60 * 1000


def _gap_metrics(timestamps):
    gaps = [right - left for left, right in zip(timestamps, timestamps[1:])]
    median_gap = statistics.median(gaps) if gaps else None
    max_gap = max(gaps) if gaps else None
    return gaps, median_gap, max_gap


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
    gaps, median_gap, max_gap = _gap_metrics(timestamps)
    latest_age = now_ms - timestamps[-1] if timestamps else None
    freshness_ok = latest_age is not None and 0 <= latest_age <= MAX_FRESH_AGE_MS

    # Lifetime metrics remain visible for historical research. Operational
    # cadence is judged only on a rolling window so old outages do not poison
    # health forever after a sustained recovery.
    window_start_ms = now_ms - RECENT_WINDOW_MS
    recent_timestamps = [timestamp for timestamp in timestamps if timestamp >= window_start_ms]
    recent_gaps, recent_median_gap, recent_max_gap = _gap_metrics(recent_timestamps)
    recent_coverage_minutes = (
        (recent_timestamps[-1] - recent_timestamps[0]) / 60000.0
        if len(recent_timestamps) >= 2 else 0.0
    )
    recent_window_complete = (
        len(recent_timestamps) >= 3
        and recent_timestamps[0] <= window_start_ms + MAX_SINGLE_GAP_MS
        and recent_timestamps[-1] >= now_ms - MAX_FRESH_AGE_MS
    )
    recent_cadence_ok = (
        recent_window_complete
        and recent_median_gap is not None
        and recent_max_gap is not None
        and recent_median_gap <= MAX_MEDIAN_GAP_MS
        and recent_max_gap <= MAX_SINGLE_GAP_MS
    )

    # A shorter diagnostic window makes recovery visible before the six-hour
    # operational window has fully rolled over. It is intentionally diagnostic
    # only and does not relax or replace the six-hour status gate.
    short_window_start_ms = now_ms - SHORT_WINDOW_MS
    short_timestamps = [
        timestamp for timestamp in timestamps if timestamp >= short_window_start_ms
    ]
    short_gaps, short_median_gap, short_max_gap = _gap_metrics(short_timestamps)
    short_coverage_minutes = (
        (short_timestamps[-1] - short_timestamps[0]) / 60000.0
        if len(short_timestamps) >= 2 else 0.0
    )
    short_window_complete = (
        len(short_timestamps) >= 3
        and short_timestamps[0] <= short_window_start_ms + MAX_SINGLE_GAP_MS
        and short_timestamps[-1] >= now_ms - MAX_FRESH_AGE_MS
    )
    short_cadence_ok = (
        short_window_complete
        and short_median_gap is not None
        and short_max_gap is not None
        and short_median_gap <= MAX_MEDIAN_GAP_MS
        and short_max_gap <= MAX_SINGLE_GAP_MS
    )

    if errors:
        status = "INTEGRITY_ERROR"
    elif not timestamps:
        status = "NO_DATA"
    elif not freshness_ok:
        status = "STALE"
    elif not recent_window_complete:
        status = "WARMING_UP"
    elif not recent_cadence_ok:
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
        # Backward-compatible lifetime statistics.
        "median_observed_gap_minutes": round(median_gap / 60000, 3) if median_gap is not None else None,
        "max_observed_gap_minutes": round(max_gap / 60000, 3) if max_gap is not None else None,
        "gaps_over_15m": sum(gap > MAX_SINGLE_GAP_MS for gap in gaps),
        "lifetime_cadence_ok": bool(gaps) and median_gap <= MAX_MEDIAN_GAP_MS and max_gap <= MAX_SINGLE_GAP_MS,
        # Rolling operational health statistics.
        "recent_window_hours": RECENT_WINDOW_MS / 3600000,
        "recent_snapshot_count": len(recent_timestamps),
        "recent_window_coverage_minutes": round(recent_coverage_minutes, 3),
        "recent_window_complete": recent_window_complete,
        "recent_median_gap_minutes": round(recent_median_gap / 60000, 3) if recent_median_gap is not None else None,
        "recent_max_gap_minutes": round(recent_max_gap / 60000, 3) if recent_max_gap is not None else None,
        "recent_gaps_over_15m": sum(gap > MAX_SINGLE_GAP_MS for gap in recent_gaps),
        "cadence_ok": recent_cadence_ok,
        # Short-window recovery diagnostics; never used to override status.
        "short_window_minutes": SHORT_WINDOW_MS / 60000,
        "short_snapshot_count": len(short_timestamps),
        "short_window_coverage_minutes": round(short_coverage_minutes, 3),
        "short_window_complete": short_window_complete,
        "short_median_gap_minutes": round(short_median_gap / 60000, 3) if short_median_gap is not None else None,
        "short_max_gap_minutes": round(short_max_gap / 60000, 3) if short_max_gap is not None else None,
        "short_gaps_over_15m": sum(gap > MAX_SINGLE_GAP_MS for gap in short_gaps),
        "short_cadence_ok": short_cadence_ok,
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
    elif any(item["status"] in ("NO_DATA", "STALE", "SPARSE", "WARMING_UP") for item in markets):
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
        "recent_cadence_window_hours": RECENT_WINDOW_MS / 3600000,
        "short_cadence_window_minutes": SHORT_WINDOW_MS / 60000,
        "markets": markets,
        "interpretation": "Rolling operational cadence and lifetime historical coverage are reported separately. Coverage and archive integrity only; not continuous order-book data, fills, market impact, or profitability.",
    }


def render_quality_summary(report):
    """Render a concise GitHub Actions summary without changing audit pass/fail semantics."""
    lines = [
        "## Toobit USDT Perpetual Order-Book Archive",
        "",
        f'**Coverage status:** {report["overall_status"]}',
        "",
        "| Market | Status | 30m samples | 30m max gap (min) | 6h samples | 6h median gap (min) | 6h max gap (min) | Latest age (min) | Lifetime samples | Lifetime max gap (min) |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for item in report["markets"]:
        recent_median = item["recent_median_gap_minutes"]
        recent_max = item["recent_max_gap_minutes"]
        age = item["latest_age_minutes"]
        lifetime_max = item["max_observed_gap_minutes"]
        lines.append(
            f'| {item["market"]} | {item["status"]} | {item["short_snapshot_count"]} '
            f'| {item["short_max_gap_minutes"] if item["short_max_gap_minutes"] is not None else "n/a"} '
            f'| {item["recent_snapshot_count"]} '
            f'| {recent_median if recent_median is not None else "n/a"} '
            f'| {recent_max if recent_max is not None else "n/a"} '
            f'| {age if age is not None else "n/a"} '
            f'| {item["snapshot_count"]} '
            f'| {lifetime_max if lifetime_max is not None else "n/a"} |'
        )
    lines.extend([
        "",
        "A successful workflow means collection and audit commands executed. It does **not** mean sampling coverage is complete.",
        "Recent cadence is evaluated over a rolling six-hour window; lifetime gap statistics remain visible and are never erased.",
        "The rolling 30-minute diagnostic window shows short-term recovery but never overrides the six-hour health status.",
        "Order-book depth impact and execution-fill claims remain disabled while quantity units are unverified.",
    ])
    if report["overall_status"] == "INCOMPLETE_OR_STALE_COVERAGE":
        lines.extend([
            "",
            "**Warning:** snapshots are missing, stale, warming up, or too sparse for reliable historical order-book research.",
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
