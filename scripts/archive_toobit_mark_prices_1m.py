"""Incrementally archive completed Toobit 1m mark-price candles for PAPER funding.

Read-only collector for the two configured USDT perpetual contracts. It stores
mark-price OHLC separately from traded-contract OHLCV and never uses Spot data
or account credentials.
"""
import csv
import json
import math
import os
import time
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

import requests

API_URL = "https://api.toobit.com/quote/v1/markPrice/klines"
ARCHIVE_ROOT = Path(os.environ.get(
    "FANDOGH_MARK_PRICE_HISTORY_DIR", "data/mark_price_history"
))
SYMBOLS = {
    "BTC_USDT_PERPETUAL": "BTC-SWAP-USDT",
    "XAU_USDT_PERPETUAL": "XAU-SWAP-USDT",
}
INTERVAL = "1m"
INTERVAL_MS = 60_000
DAY_MS = 86_400_000
# Keep a rolling 15-day archive, but bootstrap only the newest API-sized
# window. The public endpoint's 2,000-row cap does not expose a complete
# 15-day 1m history in one retrievable range; scheduled runs grow it safely.
BOOTSTRAP_DAYS = 15
PAGE_LIMIT = 2000
MAX_PAGES = 100
FIELDS = ("time", "open", "high", "low", "close")
TIMEOUT_SECONDS = 25


def extract_rows(payload):
    if isinstance(payload, list):
        return payload
    if isinstance(payload, dict):
        for key in ("data", "list", "result", "rows"):
            value = payload.get(key)
            if isinstance(value, list):
                return value
        raise ValueError(
            "Toobit returned an unexpected mark-price object: "
            + json.dumps({
                key: payload.get(key) for key in ("code", "msg", "message")
            })
        )
    raise ValueError("Toobit returned a non-list mark-price payload")


def normalize_rows(rows, symbol, now_ms):
    normalized = {}
    for row in rows:
        if not isinstance(row, dict) or row.get("symbol") != symbol:
            raise ValueError("Invalid Toobit perpetual mark-price row")
        try:
            timestamp = int(row["time"])
            values = [
                float(row["open"]), float(row["high"]),
                float(row["low"]), float(row["close"]),
            ]
        except (KeyError, TypeError, ValueError, OverflowError) as error:
            raise ValueError("Malformed Toobit mark-price candle") from error
        if not all(math.isfinite(value) for value in values):
            raise ValueError("Non-finite Toobit mark-price value")
        open_price, high, low, close = values
        if (
            timestamp <= 0 or timestamp % INTERVAL_MS != 0
            or min(values) <= 0 or high < low
            or high < max(open_price, close)
            or low > min(open_price, close)
        ):
            raise ValueError("Invalid Toobit mark-price OHLC")
        # Never persist an unfinished mark-price candle.
        if timestamp + INTERVAL_MS > now_ms:
            continue
        candle = {
            "time": timestamp,
            "open": format(open_price, ".15g"),
            "high": format(high, ".15g"),
            "low": format(low, ".15g"),
            "close": format(close, ".15g"),
        }
        previous = normalized.get(timestamp)
        if previous is not None and previous != candle:
            raise ValueError(
                f"Conflicting Toobit mark-price rows at identical timestamp: {timestamp}"
            )
        normalized[timestamp] = candle
    return [normalized[key] for key in sorted(normalized)]


def fetch_history(session, symbol, start_ms, end_ms, now_ms):
    """Fetch bounded, non-overlapping 2,000-candle pages."""
    cursor = start_ms
    candles = {}
    empty_pages = []
    for _ in range(MAX_PAGES):
        if cursor > end_ms:
            break
        page_end = min(
            end_ms, cursor + (PAGE_LIMIT - 1) * INTERVAL_MS
        )
        response = session.get(
            API_URL,
            params={
                "symbol": symbol,
                "interval": INTERVAL,
                "from": cursor,
                "to": page_end,
                "limit": PAGE_LIMIT,
            },
            timeout=TIMEOUT_SECONDS,
        )
        response.raise_for_status()
        rows = extract_rows(response.json())
        if not rows:
            empty_pages.append({"start_time": cursor, "end_time": page_end})
            cursor = page_end + INTERVAL_MS
            continue
        page = normalize_rows(rows, symbol, now_ms)
        in_range = [
            candle for candle in page
            if cursor <= candle["time"] <= page_end
        ]
        if not in_range:
            raise RuntimeError(
                f"Toobit mark-price page returned no rows in range: "
                f"{symbol} {cursor}-{page_end}"
            )
        for candle in in_range:
            candles[candle["time"]] = candle
        last_time = max(candle["time"] for candle in in_range)
        next_cursor = last_time + INTERVAL_MS
        if next_cursor <= cursor:
            raise RuntimeError("Toobit mark-price pagination did not advance")
        cursor = next_cursor
    else:
        raise RuntimeError(
            f"Toobit mark-price history exceeded {MAX_PAGES} pages: {symbol}"
        )
    return [candles[key] for key in sorted(candles)], empty_pages


def archive_files(root, symbol_key):
    return sorted((Path(root) / symbol_key / INTERVAL).glob("*.csv"))


def archived_timestamp_bounds(root, symbol_key):
    earliest = latest = None
    for path in archive_files(root, symbol_key):
        with path.open("r", newline="", encoding="utf-8") as handle:
            reader = csv.DictReader(handle)
            if tuple(reader.fieldnames or ()) != FIELDS:
                raise ValueError(f"Invalid mark-price archive header: {path}")
            for row in reader:
                try:
                    timestamp = int(row["time"])
                except (KeyError, TypeError, ValueError) as error:
                    raise ValueError(f"Corrupt mark-price row in {path}") from error
                earliest = timestamp if earliest is None else min(earliest, timestamp)
                latest = timestamp if latest is None else max(latest, timestamp)
    return earliest, latest


def earliest_archived_timestamp(root, symbol_key):
    return archived_timestamp_bounds(root, symbol_key)[0]


def latest_archived_timestamp(root, symbol_key):
    return archived_timestamp_bounds(root, symbol_key)[1]


def append_archive(root, symbol_key, candles):
    grouped = defaultdict(list)
    for candle in candles:
        day = datetime.fromtimestamp(
            candle["time"] / 1000, timezone.utc
        ).strftime("%Y-%m-%d")
        grouped[day].append(candle)

    added = 0
    for day, incoming in grouped.items():
        directory = Path(root) / symbol_key / INTERVAL
        directory.mkdir(parents=True, exist_ok=True)
        path = directory / f"{day}.csv"
        existing = {}
        if path.exists():
            with path.open("r", newline="", encoding="utf-8") as handle:
                reader = csv.DictReader(handle)
                if tuple(reader.fieldnames or ()) != FIELDS:
                    raise ValueError(f"Invalid archive header: {path}")
                for row in reader:
                    timestamp = int(row["time"])
                    previous = existing.get(timestamp)
                    if previous is not None and any(
                        str(previous[field]) != str(row[field]) for field in FIELDS
                    ):
                        raise ValueError(
                            f"Conflicting archived mark candle at duplicate timestamp: {path} {timestamp}"
                        )
                    existing[timestamp] = row
        before = len(existing)
        for candle in incoming:
            timestamp = int(candle["time"])
            previous = existing.get(timestamp)
            if previous is not None and any(
                str(previous[field]) != str(candle[field]) for field in FIELDS
            ):
                raise ValueError(
                    f"Conflicting archived mark candle at identical timestamp: {path} {timestamp}"
                )
            existing[timestamp] = candle
        temporary = path.with_suffix(".csv.tmp")
        with temporary.open("w", newline="", encoding="utf-8") as handle:
            writer = csv.DictWriter(handle, fieldnames=FIELDS)
            writer.writeheader()
            writer.writerows(existing[key] for key in sorted(existing))
        temporary.replace(path)
        added += len(existing) - before
    return added


def collect_feed(session, root, symbol_key, symbol, now_ms):
    earliest, latest = archived_timestamp_bounds(root, symbol_key)
    end_ms = (now_ms // INTERVAL_MS) * INTERVAL_MS - INTERVAL_MS
    retention_floor = (
        (now_ms - BOOTSTRAP_DAYS * DAY_MS) // INTERVAL_MS
    ) * INTERVAL_MS
    recent_window_start = max(
        retention_floor,
        end_ms - (PAGE_LIMIT - 1) * INTERVAL_MS,
    )
    if latest is None:
        # Bootstrap only the newest API-sized window, then grow the archive.
        start_ms = recent_window_start
        mode = "bootstrap_recent_window"
    elif earliest is not None and earliest > recent_window_start:
        # A previous short bootstrap can be safely extended backwards only
        # within the newest API-sized window; older history is not fabricated.
        start_ms = recent_window_start
        mode = "backfill_recent_window"
    else:
        if latest < retention_floor:
            raise RuntimeError(
                f"MARK_ARCHIVE_GAP_UNRECOVERABLE: {symbol} latest archived "
                "mark candle is older than the conservative API window"
            )
        # Do not repeatedly request an unavailable 15-day historical window.
        # Each successful scheduled run extends the contiguous archive.
        start_ms = latest + INTERVAL_MS
        mode = "incremental"
    if start_ms > end_ms:
        return {
            "symbol": symbol, "interval": INTERVAL, "mode": mode,
            "downloaded": 0, "added": 0, "status": "NO_NEW_CLOSED_CANDLES",
        }

    candles, empty_pages = fetch_history(
        session, symbol, start_ms, end_ms, now_ms
    )
    if not candles:
        if latest is None:
            raise RuntimeError(
                f"MARK_BOOTSTRAP_EMPTY: no {INTERVAL} mark candles for {symbol}"
            )
        return {
            "symbol": symbol, "interval": INTERVAL, "mode": mode,
            "downloaded": 0, "added": 0, "status": "NO_NEW_DATA",
            "empty_pages": len(empty_pages),
        }

    actual_times = [int(candle["time"]) for candle in candles]
    actual_set = set(actual_times)
    expected_times = range(start_ms, end_ms + INTERVAL_MS, INTERVAL_MS)
    missing = [timestamp for timestamp in expected_times if timestamp not in actual_set]
    if (
        actual_times[0] != start_ms or actual_times[-1] != end_ms
        or missing
        or any(
            current - previous != INTERVAL_MS
            for previous, current in zip(actual_times, actual_times[1:])
        )
    ):
        first_missing = missing[0] if missing else (
            start_ms if actual_times[0] != start_ms else end_ms
        )
        raise RuntimeError(
            f"MARK_ARCHIVE_COVERAGE_INCOMPLETE: {symbol}; "
            f"missing={len(missing)}; first_missing_ms={first_missing}; "
            f"requested={start_ms}-{end_ms}; "
            f"actual={actual_times[0]}-{actual_times[-1]}"
        )

    added = append_archive(root, symbol_key, candles)
    return {
        "symbol": symbol, "interval": INTERVAL, "mode": mode,
        "downloaded": len(candles), "added": added,
        "empty_pages": len(empty_pages),
        "first_candle_utc": datetime.fromtimestamp(
            candles[0]["time"] / 1000, timezone.utc
        ).isoformat(),
        "last_candle_utc": datetime.fromtimestamp(
            candles[-1]["time"] / 1000, timezone.utc
        ).isoformat(),
        "status": "ARCHIVED",
    }


def main():
    now_ms = int(time.time() * 1000)
    session = requests.Session()
    session.headers.update({
        "User-Agent": "FANDOGH-ULTIMATE-AI-mark-price-archive/1.0"
    })
    results = []
    errors = []
    for symbol_key, symbol in SYMBOLS.items():
        try:
            result = collect_feed(
                session, ARCHIVE_ROOT, symbol_key, symbol, now_ms
            )
            results.append(result)
            print(json.dumps(result, sort_keys=True))
        except Exception as error:
            message = f"{symbol} {INTERVAL}: {type(error).__name__}: {error}"
            errors.append(message)
            print(json.dumps({"status": "ERROR", "error": message}, sort_keys=True))
        time.sleep(0.2)
    print(json.dumps({
        "archive": "TOOBIT_PERPETUAL_MARK_PRICE",
        "root": str(ARCHIVE_ROOT),
        "observed_at_utc": datetime.fromtimestamp(
            now_ms / 1000, timezone.utc
        ).isoformat(),
        "feeds": len(results),
        "rows_added": sum(item["added"] for item in results),
        "read_only": True,
    }, sort_keys=True))
    if errors:
        raise RuntimeError("One or more mark-price archive feeds failed: " + " | ".join(errors))


if __name__ == "__main__":
    main()
