"""Run Toobit perpetual archive collectors and emit strict per-feed diagnostics."""
import csv
import json
import os
import re
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

SYMBOLS = ("BTC-SWAP-USDT", "XAU-SWAP-USDT")
JOBS = (
    ("candles", "scripts/archive_toobit_history.py", "candle", ("1m", "5m", "15m")),
    ("mark15", "scripts/archive_toobit_mark_prices.py", "mark", ("15m",)),
    ("mark1", "scripts/archive_toobit_mark_prices_1m.py", "mark", ("1m",)),
)
ALLOWED_STATUSES = {"ARCHIVED", "NO_NEW_CLOSED_CANDLES"}
CSV_FIELDS = {
    "candle": ("time", "open", "high", "low", "close", "volume"),
    "mark": ("time", "open", "high", "low", "close"),
}


def now():
    return datetime.now(timezone.utc).isoformat()


def matrix():
    return [
        {
            "feed": kind,
            "market": "BTC/USD" if symbol.startswith("BTC") else "XAU/USD",
            "symbol": symbol,
            "interval": interval,
            "status": "NOT_RUN",
            "rows_fetched": 0,
            "rows_appended": 0,
            "latest_timestamp_utc": None,
            "error": None,
        }
        for _, _, kind, intervals in JOBS
        for symbol in SYMBOLS
        for interval in intervals
    ]


def parse(record, kind):
    if not isinstance(record, dict):
        return None
    status = str(record.get("status", "")).strip().upper()
    if status == "ERROR":
        message = str(record.get("error", "unspecified collector error"))
        symbol = next((item for item in SYMBOLS if item in message), None)
        match = re.search(r"\b(1m|5m|15m)\b", message)
        return {
            "feed": kind, "symbol": symbol,
            "interval": match.group(1) if match else None,
            "status": "ERROR", "error": message,
        }
    symbol, interval = record.get("symbol"), record.get("interval")
    if not symbol and not interval:
        return None
    if symbol not in SYMBOLS or interval not in ("1m", "5m", "15m"):
        return {
            "feed": kind, "symbol": symbol, "interval": interval,
            "status": "ERROR", "error": "collector returned an unknown symbol or interval",
        }
    if status == "NO_NEW_DATA":
        status = "NO_NEW_CLOSED_CANDLES"
    if status not in ALLOWED_STATUSES:
        return {
            "feed": kind, "symbol": symbol, "interval": interval,
            "status": "ERROR",
            "error": f"unsupported or degraded collector status: {status or '<empty>'}",
        }
    try:
        fetched = int(record.get("downloaded", 0) or 0)
        appended = int(record.get("added", 0) or 0)
        if fetched < 0 or appended < 0:
            raise ValueError("negative row count")
    except (TypeError, ValueError, OverflowError) as error:
        return {
            "feed": kind, "symbol": symbol, "interval": interval,
            "status": "ERROR", "error": f"invalid row counts: {error}",
        }
    latest = record.get("last_candle_utc") or record.get("latest_candle_utc")
    return {
        "feed": kind, "symbol": symbol, "interval": interval,
        "status": status, "rows_fetched": fetched,
        "rows_appended": appended, "latest_timestamp_utc": latest,
        "error": record.get("error"),
    }


def latest_archived_timestamp(feed):
    key = "BTC_USDT_PERPETUAL" if feed["symbol"].startswith("BTC") else "XAU_USDT_PERPETUAL"
    if feed["feed"] == "candle":
        root = Path(os.getenv("FANDOGH_HISTORY_DIR", "data/market_history"))
    elif feed["feed"] == "mark":
        root = Path(os.getenv("FANDOGH_MARK_PRICE_HISTORY_DIR", "data/mark_price_history"))
    else:
        raise ValueError(f"unknown archive feed type: {feed['feed']}")
    directory = root / key / feed["interval"]
    paths = sorted(directory.glob("*.csv"))
    latest = None
    expected_fields = CSV_FIELDS[feed["feed"]]
    for path in paths:
        try:
            with path.open("r", newline="", encoding="utf-8") as handle:
                reader = csv.DictReader(handle)
                if tuple(reader.fieldnames or ()) != expected_fields:
                    raise ValueError(f"invalid archive CSV header: {path}")
                for row_number, row in enumerate(reader, start=2):
                    try:
                        timestamp = int(row["time"])
                        if timestamp <= 0:
                            raise ValueError("timestamp must be positive")
                    except (KeyError, TypeError, ValueError, OverflowError) as error:
                        raise ValueError(f"corrupt archive row {row_number}: {path}") from error
                    latest = timestamp if latest is None else max(latest, timestamp)
        except OSError as error:
            raise ValueError(f"cannot read archive file {path}: {error}") from error
    if latest is None:
        raise ValueError(f"archive contains no timestamp rows for {feed['symbol']} {feed['interval']}")
    return datetime.fromtimestamp(latest / 1000, timezone.utc).isoformat()


def main():
    started, epoch = now(), time.time()
    feeds, collectors, errors = matrix(), [], []
    try:
        for name, script, kind, intervals in JOBS:
            started_at = now()
            process = subprocess.run(
                [sys.executable, script], text=True,
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            )
            output = process.stdout or ""
            print(output)
            records = []
            for line in output.splitlines():
                try:
                    record = json.loads(line)
                except (ValueError, TypeError):
                    continue
                parsed = parse(record, kind)
                if parsed:
                    records.append(parsed)
            if process.returncode:
                errors.append(f"{name} exited with code {process.returncode}")
            for item in records:
                matches = [
                    feed for feed in feeds
                    if feed["feed"] == kind
                    and feed["symbol"] == item.get("symbol")
                    and feed["interval"] == item.get("interval")
                    and feed["interval"] in intervals
                ]
                if len(matches) != 1:
                    errors.append(f"{name} returned unmatchable feed result: {item}")
                    continue
                matches[0].update({k: v for k, v in item.items() if k not in ("feed", "symbol", "interval")})
            for feed in feeds:
                if feed["feed"] == kind and feed["interval"] in intervals and feed["status"] == "NOT_RUN":
                    feed.update(status="ERROR", error=f"{name} produced no structured result")
                    errors.append(f"{name} missing {feed['symbol']} {feed['interval']}")
            collectors.append({
                "name": name, "script": script, "started_at_utc": started_at,
                "finished_at_utc": now(), "exit_code": process.returncode,
                "status": "SUCCESS" if process.returncode == 0 else "ERROR",
            })
    except Exception as error:
        errors.append(f"{type(error).__name__}: {error}")
        for feed in feeds:
            if feed["status"] == "NOT_RUN":
                feed.update(status="ERROR", error=str(error))
    finally:
        for feed in feeds:
            if feed["status"] == "NOT_RUN":
                feed.update(status="ERROR", error="collector ended before feed result")
            if feed["status"] == "NO_NEW_CLOSED_CANDLES":
                try:
                    feed["latest_timestamp_utc"] = latest_archived_timestamp(feed)
                except Exception as error:
                    feed.update(status="ERROR", error=f"archive timestamp diagnostic failed: {error}")
            if feed["status"] == "ERROR":
                errors.append(f"{feed['feed']} {feed['symbol']} {feed['interval']}: {feed['error'] or 'feed failed'}")
        report = {
            "schema_version": 1,
            "archive": "TOOBIT_PERPETUAL_CANDLES_AND_MARK_PRICES",
            "read_only": True, "trading_enabled": False,
            "started_at_utc": started, "finished_at_utc": now(),
            "duration_seconds": round(time.time() - epoch, 3),
            "run": {
                "run_id": os.getenv("GITHUB_RUN_ID"),
                "run_attempt": os.getenv("GITHUB_RUN_ATTEMPT"),
                "event": os.getenv("GITHUB_EVENT_NAME"),
                "workflow_ref": os.getenv("GITHUB_WORKFLOW_REF"),
                "head_sha": os.getenv("GITHUB_SHA"),
            },
            "collectors": collectors, "feeds": feeds,
            "collector_errors": errors,
            "overall_status": "ERROR" if errors else "SUCCESS",
            "publication": {"status": "PENDING"},
        }
        Path("toobit_history_collection_run.json").write_text(
            json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8"
        )
    return 1 if errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
