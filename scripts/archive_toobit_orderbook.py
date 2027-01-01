"""Read-only archive of Toobit USDT perpetual order-book snapshots."""
import csv
import json
import math
import os
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import requests

BASE_URL = "https://api.toobit.com/quote/v1/depth"
REQUEST_TIMEOUT = (3.05, 5.0)
MAX_RETRY_DELAY_SECONDS = 3.0
BOOK_LIMIT = 20
MAX_AGE_SECONDS = 120.0
SAMPLES_PER_RUN = 6
SAMPLE_INTERVAL_SECONDS = 30.0
ROOT = Path("data/order_book_history")
MARKETS = {
    "BTC_USDT_PERPETUAL": ("BTC/USD", "BTC-SWAP-USDT"),
    "XAU_USDT_PERPETUAL": ("XAU/USD", "XAU-SWAP-USDT"),
}
FIELDS = [
    "timestamp_ms", "timestamp_utc", "market", "symbol",
    "best_bid", "best_ask", "mid_price", "spread_bps",
    "bid_levels_json", "ask_levels_json", "quantity_unit",
]
QUANTITY_UNIT = "UNVERIFIED_BY_PUBLIC_SPEC"


def _number(value, label):
    if isinstance(value, bool) or value is None:
        raise ValueError(f"Invalid {label}")
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError) as error:
        raise ValueError(f"Invalid {label}") from error
    if not math.isfinite(number) or number <= 0:
        raise ValueError(f"Invalid {label}")
    return number


def normalize_snapshot(payload, market, symbol, now_ms, max_age_seconds=MAX_AGE_SECONDS):
    """Validate exchange timestamp, exact perpetual contract and ordered depth."""
    expected = next((configured for _, (name, configured) in MARKETS.items() if name == market), None)
    if expected is None:
        raise ValueError("Unsupported market")
    if symbol != expected:
        raise ValueError("Order-book contract does not match market")
    if not isinstance(payload, dict):
        raise ValueError("Invalid Toobit depth response")
    try:
        timestamp = int(float(payload.get("t")))
    except (TypeError, ValueError, OverflowError) as error:
        raise ValueError("Invalid order-book timestamp") from error
    if timestamp <= 0:
        raise ValueError("Invalid order-book timestamp")
    age_seconds = (int(now_ms) - timestamp) / 1000.0
    if age_seconds < -5.0:
        raise ValueError("Toobit order-book timestamp is in the future")
    if age_seconds > float(max_age_seconds):
        raise ValueError(f"Stale Toobit order-book snapshot: {age_seconds:.1f}s")

    def parse_levels(raw, side):
        if not isinstance(raw, list) or len(raw) < 5:
            raise ValueError(f"Insufficient {side} depth levels")
        levels = []
        for level in raw[:BOOK_LIMIT]:
            if not isinstance(level, (list, tuple)) or len(level) < 2:
                raise ValueError(f"Malformed {side} depth level")
            levels.append([
                _number(level[0], f"{side} price"),
                _number(level[1], f"{side} quantity"),
            ])
        return levels

    bids = parse_levels(payload.get("b"), "bid")
    asks = parse_levels(payload.get("a"), "ask")
    if any(bids[i][0] < bids[i + 1][0] for i in range(len(bids) - 1)):
        raise ValueError("Bid levels are not sorted high-to-low")
    if any(asks[i][0] > asks[i + 1][0] for i in range(len(asks) - 1)):
        raise ValueError("Ask levels are not sorted low-to-high")
    best_bid, best_ask = bids[0][0], asks[0][0]
    if best_bid >= best_ask:
        raise ValueError("Invalid or crossed Toobit order book")
    mid = (best_bid + best_ask) / 2.0
    utc = datetime.fromtimestamp(timestamp / 1000.0, tz=timezone.utc)
    return {
        "timestamp_ms": timestamp,
        "timestamp_utc": utc.isoformat(),
        "market": market,
        "symbol": symbol,
        "best_bid": best_bid,
        "best_ask": best_ask,
        "mid_price": mid,
        "spread_bps": (best_ask - best_bid) / mid * 10_000.0,
        "bid_levels_json": json.dumps(bids, separators=(",", ":")),
        "ask_levels_json": json.dumps(asks, separators=(",", ":")),
        "quantity_unit": QUANTITY_UNIT,
    }


TRANSIENT_HTTP_STATUSES = {408, 425, 429, 500, 502, 503, 504}


def fetch_snapshot(
    session, market, symbol, now_ms, max_attempts=3,
    retry_delay_seconds=1.0, sleep_fn=time.sleep,
):
    """Fetch a fresh perpetual book, retrying only transient transport/API failures."""
    if isinstance(max_attempts, bool) or int(max_attempts) < 1:
        raise ValueError("max_attempts must be a positive integer")
    if isinstance(retry_delay_seconds, bool) or float(retry_delay_seconds) < 0:
        raise ValueError("retry_delay_seconds must be non-negative")

    for attempt in range(int(max_attempts)):
        try:
            response = session.get(
                BASE_URL,
                params={"symbol": symbol, "limit": BOOK_LIMIT},
                timeout=REQUEST_TIMEOUT,
            )
            try:
                response.raise_for_status()
            except requests.HTTPError:
                status = getattr(getattr(response, "status_code", None), "__int__", lambda: None)()
                if status not in TRANSIENT_HTTP_STATUSES or attempt + 1 >= int(max_attempts):
                    raise
                retry_after = None
                try:
                    retry_after = float(response.headers.get("Retry-After", ""))
                except (TypeError, ValueError):
                    pass
                delay = retry_after if retry_after is not None else float(retry_delay_seconds) * (2 ** attempt)
                sleep_fn(min(max(delay, 0.0), MAX_RETRY_DELAY_SECONDS))
                continue
            return normalize_snapshot(response.json(), market, symbol, now_ms)
        except (requests.Timeout, requests.ConnectionError):
            if attempt + 1 >= int(max_attempts):
                raise
            delay = min(float(retry_delay_seconds) * (2 ** attempt), MAX_RETRY_DELAY_SECONDS)
            sleep_fn(delay)
    raise RuntimeError("Order-book fetch exhausted retry attempts")


def append_snapshot(root, snapshot):
    """Idempotently append a validated snapshot to a UTC daily partition."""
    timestamp = int(snapshot["timestamp_ms"])
    day = datetime.fromtimestamp(timestamp / 1000.0, tz=timezone.utc).strftime("%Y-%m-%d")
    market_key = next(
        key for key, (market, symbol) in MARKETS.items()
        if market == snapshot["market"] and symbol == snapshot["symbol"]
    )
    path = Path(root) / market_key / "5m" / f"{day}.csv"
    path.parent.mkdir(parents=True, exist_ok=True)
    existing = {}
    if path.exists():
        with path.open("r", newline="", encoding="utf-8") as handle:
            reader = csv.DictReader(handle)
            if tuple(reader.fieldnames or ()) != tuple(FIELDS):
                raise ValueError(f"Invalid order-book archive header: {path}")
            for row in reader:
                row_timestamp = int(row["timestamp_ms"])
                previous_row = existing.get(row_timestamp)
                if previous_row is not None:
                    for field in FIELDS:
                        if field in ("best_bid", "best_ask", "mid_price", "spread_bps"):
                            same = math.isclose(
                                float(previous_row[field]), float(row[field]),
                                rel_tol=1e-10, abs_tol=1e-10,
                            )
                        else:
                            same = str(previous_row[field]) == str(row[field])
                        if not same:
                            raise ValueError(
                                "Conflicting duplicate order-book rows at identical exchange timestamp"
                            )
                existing[row_timestamp] = row
    previous = existing.get(timestamp)
    if previous is not None:
        for field in FIELDS:
            if field in ("best_bid", "best_ask", "mid_price", "spread_bps"):
                same = math.isclose(
                    float(previous[field]), float(snapshot[field]),
                    rel_tol=1e-10, abs_tol=1e-10,
                )
            else:
                same = str(previous[field]) == str(snapshot[field])
            if not same:
                raise ValueError(
                    "Conflicting order-book snapshot at identical exchange timestamp"
                )
        return {"status": "ALREADY_ARCHIVED", "path": str(path), "added": 0}
    existing[timestamp] = snapshot
    temporary = path.with_suffix(".csv.tmp")
    with temporary.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=FIELDS)
        writer.writeheader()
        for key in sorted(existing):
            writer.writerow(existing[key])
    temporary.replace(path)
    return {"status": "ARCHIVED", "path": str(path), "added": 1}



def collect_snapshots(
    session, root=ROOT, sample_count=1, interval_seconds=0,
    sleep_fn=time.sleep, clock_fn=None,
):
    """Collect bounded fresh read-only depth samples per market per scheduled run."""
    if isinstance(sample_count, bool) or int(sample_count) < 1:
        raise ValueError("sample_count must be a positive integer")
    if isinstance(interval_seconds, bool) or float(interval_seconds) < 0:
        raise ValueError("interval_seconds must be non-negative")
    results, errors = [], []
    for sample_index in range(int(sample_count)):
        for market, symbol in MARKETS.values():
            try:
                now_ms = int(clock_fn() if clock_fn is not None else
                             datetime.now(tz=timezone.utc).timestamp() * 1000)
                snapshot = fetch_snapshot(session, market, symbol, now_ms)
                result = append_snapshot(root, snapshot)
                result.update({
                    "market": market, "symbol": symbol,
                    "timestamp_utc": snapshot["timestamp_utc"],
                    "spread_bps": round(snapshot["spread_bps"], 6),
                    "quantity_unit": QUANTITY_UNIT,
                    "sample_index": sample_index + 1,
                })
                results.append(result)
                print(json.dumps(result, sort_keys=True))
            except Exception as error:
                message = {"market": market, "symbol": symbol,
                           "sample_index": sample_index + 1,
                           "status": "ERROR", "error": str(error)}
                errors.append(message)
                print(json.dumps(message, sort_keys=True), file=sys.stderr)
        if sample_index < int(sample_count) - 1:
            sleep_fn(float(interval_seconds))
    return results, errors


def main():
    collector_started_at = datetime.now(timezone.utc)
    results, errors = [], []
    try:
        session = requests.Session()
        session.headers.update({"User-Agent": "FANDOGH-ULTIMATE-AI/2.1"})
        results, errors = collect_snapshots(
            session,
            sample_count=SAMPLES_PER_RUN,
            interval_seconds=SAMPLE_INTERVAL_SECONDS,
        )
    except Exception as error:
        # Distinguish collector-wide failures (session setup, orchestration,
        # filesystem, or unexpected exceptions) from per-market fetch errors.
        errors.append({
            "scope": "collector",
            "status": "ERROR",
            "error_type": type(error).__name__,
            "error": str(error),
        })
        raise
    finally:
        # Keep run-level timing and per-snapshot timestamps together so a
        # missing interval can be attributed to scheduler delay vs fetch errors.
        report = {
            "archive": "TOOBIT_USDT_PERPETUAL_ORDER_BOOK",
            "read_only": True,
            "run_id": os.environ.get("GITHUB_RUN_ID"),
            "run_attempt": os.environ.get("GITHUB_RUN_ATTEMPT"),
            "event_name": os.environ.get("GITHUB_EVENT_NAME"),
            "workflow_ref": os.environ.get("GITHUB_WORKFLOW_REF"),
            "head_sha": os.environ.get("GITHUB_SHA"),
            "collector_started_at": collector_started_at.isoformat(),
            "collector_finished_at": datetime.now(timezone.utc).isoformat(),
            "samples_per_market_target": SAMPLES_PER_RUN,
            "sample_interval_seconds": SAMPLE_INTERVAL_SECONDS,
            "sample_cadence": "BOUNDED_30_SECOND_SAMPLES",
            "snapshots_archived": len(results),
            "feeds_failed": len(errors),
            "quantity_unit": QUANTITY_UNIT,
            "results": results,
            "errors": errors,
        }
        Path("orderbook_collection_run.json").write_text(
            json.dumps(report, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
    print(json.dumps({
        "archive": "TOOBIT_USDT_PERPETUAL_ORDER_BOOK",
        "read_only": True, "samples_per_market_target": SAMPLES_PER_RUN,
        "sample_interval_seconds": SAMPLE_INTERVAL_SECONDS,
        "sample_cadence": "BOUNDED_30_SECOND_SAMPLES",
        "snapshots_archived": len(results),
        "feeds_failed": len(errors), "quantity_unit": QUANTITY_UNIT,
        "run_report": "orderbook_collection_run.json",
    }, sort_keys=True))
    if errors:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
