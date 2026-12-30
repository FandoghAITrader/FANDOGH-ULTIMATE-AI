"""Incrementally archive completed Toobit 1m/5m/15m candles for PAPER research.

This collector is read-only: it uses public market-data endpoints and never
loads account credentials or submits orders. CSV files are partitioned by UTC
day so the archive remains inspectable and easy to recover.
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

API_URL = "https://api.toobit.com/quote/v1/klines"
ARCHIVE_ROOT = Path(os.environ.get("FANDOGH_HISTORY_DIR", "data/market_history"))
SYMBOLS = {
    "BTC_USDT_PERPETUAL": "BTC-SWAP-USDT",
    "XAU_USDT_PERPETUAL": "XAU-SWAP-USDT",
}
INTERVALS_MS = {"1m": 60_000, "5m": 300_000, "15m": 900_000}
# 1m uses a deliberately short 12-hour bootstrap horizon; Toobit does not
# publish a guaranteed 1m retention window. 5m/15m use conservative observed
# availability windows. Every missing interval fails closed; none are filled.
BOOTSTRAP_DAYS = {"1m": 0.5, "5m": 6, "15m": 28}
PAGE_LIMIT = 1000
MAX_PAGES_PER_FEED = 100
FIELDS = ("time", "open", "high", "low", "close", "volume")


class ConflictingArchiveRowError(ValueError):
    """Raised when one exchange timestamp maps to different candle values."""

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
            "Toobit returned an unexpected object: "
            + json.dumps({key: payload.get(key) for key in ("code", "msg", "message")})
        )
    raise ValueError("Toobit returned a non-list kline payload")


def normalize_rows(rows, interval, now_ms):
    interval_ms = INTERVALS_MS[interval]
    normalized = {}
    for row in rows:
        try:
            if isinstance(row, (list, tuple)):
                if len(row) < 6:
                    raise ValueError("kline array has fewer than six fields")
                timestamp, open_price, high_price, low_price, close_price, volume = row[:6]
            elif isinstance(row, dict):
                timestamp = (
                    row.get("time") or row.get("openTime")
                    or row.get("timestamp") or row.get("t")
                )
                open_price = row.get("open", row.get("o"))
                high_price = row.get("high", row.get("h"))
                low_price = row.get("low", row.get("l"))
                close_price = row.get("close", row.get("c"))
                volume = row.get("volume", row.get("v", 0))
            else:
                raise ValueError("unsupported kline row type")

            timestamp = int(float(timestamp))
            if timestamp < 100_000_000_000:
                timestamp *= 1000
            values = [float(open_price), float(high_price), float(low_price),
                      float(close_price), float(volume)]
            if not all(math.isfinite(value) for value in values):
                raise ValueError("non-finite OHLCV value")
            open_value, high_value, low_value, close_value, volume_value = values
            if (
                timestamp <= 0 or timestamp % interval_ms != 0
                or min(open_value, high_value, low_value, close_value) <= 0
                or volume_value < 0 or high_value < low_value
                or high_value < max(open_value, close_value)
                or low_value > min(open_value, close_value)
            ):
                raise ValueError("invalid OHLCV candle")
            # Never persist a candle that has not fully closed.
            if timestamp + interval_ms > now_ms:
                continue
            candle = {
                "time": timestamp,
                "open": format(open_value, ".15g"),
                "high": format(high_value, ".15g"),
                "low": format(low_value, ".15g"),
                "close": format(close_value, ".15g"),
                "volume": format(volume_value, ".15g"),
            }
            previous = normalized.get(timestamp)
            if previous is not None and previous != candle:
                raise ConflictingArchiveRowError(
                    f"Conflicting Toobit OHLCV rows at identical timestamp: {timestamp}"
                )
            normalized[timestamp] = candle
        except ConflictingArchiveRowError:
            raise
        except (TypeError, ValueError, OverflowError) as error:
            raise ValueError(f"Malformed Toobit kline row: {row!r}") from error
    return [normalized[key] for key in sorted(normalized)]


def fetch_history(session, symbol, interval, start_ms, end_ms, now_ms):
    """Fetch a bounded range using non-overlapping 1000-candle pages."""
    interval_ms = INTERVALS_MS[interval]
    cursor = start_ms
    candles = {}
    for _ in range(MAX_PAGES_PER_FEED):
        if cursor > end_ms:
            break
        page_end = min(end_ms, cursor + (PAGE_LIMIT - 1) * interval_ms)
        response = session.get(
            API_URL,
            params={
                "symbol": symbol,
                "interval": interval,
                "startTime": cursor,
                "endTime": page_end,
                "limit": PAGE_LIMIT,
            },
            timeout=TIMEOUT_SECONDS,
        )
        response.raise_for_status()
        rows = extract_rows(response.json())
        if not rows:
            break
        page = normalize_rows(rows, interval, now_ms)
        in_range = [
            candle for candle in page
            if cursor <= candle["time"] <= page_end
        ]
        if not in_range:
            break
        for candle in in_range:
            candles[candle["time"]] = candle
        last_time = max(candle["time"] for candle in in_range)
        next_cursor = last_time + interval_ms
        if next_cursor <= cursor:
            raise RuntimeError(
                f"Toobit pagination did not advance: {symbol} {interval}"
            )
        cursor = next_cursor
        if len(rows) < PAGE_LIMIT:
            break
    else:
        raise RuntimeError(
            f"Toobit history exceeded {MAX_PAGES_PER_FEED} pages: {symbol} {interval}"
        )
    return [candles[key] for key in sorted(candles)]


def archive_files(root, symbol_key, interval):
    return sorted((root / symbol_key / interval).glob("*.csv"))


def latest_archived_timestamp(root, symbol_key, interval):
    latest = None
    for path in archive_files(root, symbol_key, interval):
        with path.open("r", newline="", encoding="utf-8") as handle:
            rows = list(csv.DictReader(handle))
        for row in rows:
            try:
                timestamp = int(row["time"])
            except (KeyError, TypeError, ValueError) as error:
                raise ValueError(f"Corrupt archive row in {path}") from error
            latest = timestamp if latest is None else max(latest, timestamp)
    return latest


def append_archive(root, symbol_key, interval, candles):
    grouped = defaultdict(list)
    for candle in candles:
        day = datetime.fromtimestamp(
            candle["time"] / 1000, timezone.utc
        ).strftime("%Y-%m-%d")
        grouped[day].append(candle)

    added = 0
    for day, incoming in grouped.items():
        directory = root / symbol_key / interval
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
                            f"Conflicting archived candle at duplicate timestamp: {path} {timestamp}"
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
                    f"Conflicting archived candle at identical timestamp: {path} {timestamp}"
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


def collect_feed(session, root, symbol_key, symbol, interval, now_ms):
    interval_ms = INTERVALS_MS[interval]
    latest = latest_archived_timestamp(root, symbol_key, interval)
    end_ms = int((int(now_ms) // interval_ms) * interval_ms - interval_ms)
    if latest is None:
        # BOOTSTRAP_DAYS intentionally includes fractional days (1m = 12h).
        # Keep all API timestamps integral: Toobit rejects values serialized
        # as floating-point strings such as "179...0000.0".
        bootstrap_ms = int(BOOTSTRAP_DAYS[interval] * 86_400_000)
        start_ms = int(((int(now_ms) - bootstrap_ms) // interval_ms) * interval_ms)
        mode = "bootstrap"
    else:
        start_ms = latest + interval_ms
        mode = "incremental"
        retention_floor = now_ms - BOOTSTRAP_DAYS[interval] * 86_400_000
        if start_ms < retention_floor:
            raise RuntimeError(
                f"ARCHIVE_GAP_UNRECOVERABLE: {symbol} {interval} last archived "
                f"candle is older than the conservative API history window"
            )
    if start_ms > end_ms:
        return {"symbol": symbol, "interval": interval, "mode": mode,
                "downloaded": 0, "added": 0, "status": "NO_NEW_CLOSED_CANDLES"}

    candles = fetch_history(
        session, symbol, interval, start_ms, end_ms, now_ms
    )
    if not candles:
        if latest is None:
            raise RuntimeError(
                f"BOOTSTRAP_EMPTY: Toobit returned no {interval} candles for {symbol}"
            )
        return {"symbol": symbol, "interval": interval, "mode": mode,
                "downloaded": 0, "added": 0, "status": "NO_NEW_DATA"}
    # Validate the entire requested window, including its first and last rows.
    # A short/shifted API response must never create a silently gapped archive.
    actual_times = [int(candle["time"]) for candle in candles]
    expected_times = range(start_ms, end_ms + interval_ms, interval_ms)
    actual_set = set(actual_times)
    missing_times = [timestamp for timestamp in expected_times
                     if timestamp not in actual_set]
    if (actual_times[0] != start_ms or actual_times[-1] != end_ms
            or missing_times
            or any(current - previous != interval_ms
                   for previous, current in zip(actual_times, actual_times[1:]))):
        first_missing = missing_times[0] if missing_times else (
            start_ms if actual_times[0] != start_ms else end_ms
        )
        first_missing_utc = datetime.fromtimestamp(
            first_missing / 1000, timezone.utc
        ).isoformat()
        raise RuntimeError(
            f"ARCHIVE_COVERAGE_INCOMPLETE: {symbol} {interval}; "
            f"missing {len(missing_times)} expected candles; "
            f"first_missing_utc={first_missing_utc}; "
            f"requested_start_ms={start_ms}; requested_end_ms={end_ms}; "
            f"actual_first_ms={actual_times[0]}; actual_last_ms={actual_times[-1]}"
        )

    added = append_archive(root, symbol_key, interval, candles)
    gaps = sum(
        1 for previous, current in zip(candles, candles[1:])
        if current["time"] - previous["time"] != interval_ms
    )
    return {
        "symbol": symbol, "interval": interval, "mode": mode,
        "downloaded": len(candles), "added": added,
        "first_candle_utc": datetime.fromtimestamp(
            candles[0]["time"] / 1000, timezone.utc
        ).isoformat(),
        "last_candle_utc": datetime.fromtimestamp(
            candles[-1]["time"] / 1000, timezone.utc
        ).isoformat(),
        "internal_gaps": gaps,
        "status": "ARCHIVED" if gaps == 0 else "ARCHIVED_WITH_GAPS",
    }


def main():
    now_ms = int(time.time() * 1000)
    session = requests.Session()
    session.headers.update({
        "User-Agent": "FANDOGH-ULTIMATE-AI-history-archive/1.0"
    })
    results = []
    errors = []
    for symbol_key, symbol in SYMBOLS.items():
        for interval in INTERVALS_MS:
            try:
                result = collect_feed(
                    session, ARCHIVE_ROOT, symbol_key, symbol, interval, now_ms
                )
                results.append(result)
                print(json.dumps(result, sort_keys=True))
            except Exception as error:
                message = f"{symbol} {interval}: {type(error).__name__}: {error}"
                errors.append(message)
                print(json.dumps({"status": "ERROR", "error": message}, sort_keys=True))
            time.sleep(0.2)
    if errors:
        raise RuntimeError("One or more archive feeds failed: " + " | ".join(errors))
    print(json.dumps({
        "archive": "TOOBIT_LOW_TIMEFRAME",
        "root": str(ARCHIVE_ROOT),
        "observed_at_utc": datetime.fromtimestamp(
            now_ms / 1000, timezone.utc
        ).isoformat(),
        "feeds": len(results),
        "rows_added": sum(item["added"] for item in results),
        "read_only": True,
    }, sort_keys=True))


if __name__ == "__main__":
    main()
