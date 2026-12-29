"""Probe Toobit low-timeframe kline availability without changing production logic."""
import json
import time
from datetime import datetime, timezone

import requests

URL = "https://api.toobit.com/quote/v1/klines"
SYMBOLS = {"BTC/USD": "BTC-SWAP-USDT", "XAU/USD": "XAU-SWAP-USDT"}
INTERVALS = {"5m": 300_000, "15m": 900_000}
DAYS = (90, 30, 7)
session = requests.Session()
session.headers.update({"User-Agent": "FANDOGH-ULTIMATE-AI-history-diagnostic/1.0"})


def summarize(payload):
    if isinstance(payload, list):
        rows = payload
    elif isinstance(payload, dict):
        rows = next(
            (payload.get(key) for key in ("data", "list", "result", "rows")
             if isinstance(payload.get(key), list)),
            None,
        )
        if rows is None:
            return 0, {
                "keys": sorted(payload.keys()),
                "code": payload.get("code"),
                "msg": payload.get("msg") or payload.get("message"),
            }
    else:
        return 0, {"type": type(payload).__name__}

    times = []
    for row in rows:
        try:
            value = row[0] if isinstance(row, (list, tuple)) else (
                row.get("time") or row.get("openTime") or row.get("timestamp")
            )
            if value is not None:
                times.append(int(float(value)))
        except (TypeError, ValueError, OverflowError, IndexError):
            continue
    return len(rows), {
        "first_utc": datetime.fromtimestamp(min(times) / 1000, timezone.utc).isoformat() if times else None,
        "last_utc": datetime.fromtimestamp(max(times) / 1000, timezone.utc).isoformat() if times else None,
        "parsed_timestamps": len(times),
    }


def probe(symbol, interval, interval_ms, label, start_ms=None, end_ms=None):
    params = {"symbol": symbol, "interval": interval, "limit": 1000}
    if start_ms is not None:
        params["startTime"] = start_ms
    if end_ms is not None:
        params["endTime"] = end_ms
    try:
        response = session.get(URL, params=params, timeout=20)
        try:
            payload = response.json()
        except ValueError:
            payload = {"non_json_preview": response.text[:300]}
        count, details = summarize(payload)
        print(json.dumps({
            "symbol": symbol, "interval": interval, "probe": label,
            "http_status": response.status_code, "rows": count,
            "details": details,
        }, sort_keys=True))
    except requests.RequestException as error:
        print(json.dumps({
            "symbol": symbol, "interval": interval, "probe": label,
            "request_error": f"{type(error).__name__}: {error}",
        }, sort_keys=True))
    time.sleep(0.25)


def main():
    now_ms = int(time.time() * 1000)
    print(json.dumps({
        "diagnostic": "TOOBIT_LOW_TIMEFRAME_HISTORY",
        "now_utc": datetime.fromtimestamp(now_ms / 1000, timezone.utc).isoformat(),
        "note": "Read-only public market-data probes; no orders or account credentials.",
    }))
    for market, symbol in SYMBOLS.items():
        for interval, interval_ms in INTERVALS.items():
            for days in DAYS:
                start = ((now_ms - days * 86_400_000) // interval_ms) * interval_ms
                end = start + 999 * interval_ms
                probe(symbol, interval, interval_ms, f"first_page_{days}d_ago", start, end)
            latest_start = ((now_ms - 999 * interval_ms) // interval_ms) * interval_ms
            latest_end = (now_ms // interval_ms) * interval_ms
            probe(symbol, interval, interval_ms, "latest_1000", latest_start, latest_end)
            probe(symbol, interval, interval_ms, "latest_without_time_range")


if __name__ == "__main__":
    main()
