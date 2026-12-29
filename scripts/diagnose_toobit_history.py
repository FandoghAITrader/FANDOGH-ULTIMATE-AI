"""Probe Toobit low-timeframe kline availability without changing production logic."""
import json
import time
import sys
from pathlib import Path
from datetime import datetime, timezone

import requests

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from market_data import TIMEFRAME_MIN_CANDLES, fetch_toobit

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


    # Exercise the exact production live-fetch path, not only raw endpoint probes.
    # This is read-only and verifies the 250-candle 15m warmup on approved Futures.
    failures = []
    for market, symbol in SYMBOLS.items():
        try:
            frame = fetch_toobit(market, interval="15m", limit=500)
            result = {
                "probe": "production_live_fetch",
                "market": market,
                "symbol": symbol,
                "interval": "15m",
                "status": "OK",
                "candles": len(frame),
                "minimum_required": TIMEFRAME_MIN_CANDLES["15m"],
                "first_candle_ms": int(frame["time"].iloc[0]),
                "last_candle_ms": int(frame["time"].iloc[-1]),
                "source": "TOOBIT_USDT_PERPETUAL",
            }
            print(json.dumps(result, sort_keys=True))
            if len(frame) < TIMEFRAME_MIN_CANDLES["15m"]:
                failures.append(f"{market}: only {len(frame)} candles")
        except Exception as error:
            message = f"{market}: {type(error).__name__}: {error}"
            failures.append(message)
            print(json.dumps({
                "probe": "production_live_fetch",
                "market": market,
                "symbol": symbol,
                "interval": "15m",
                "status": "ERROR",
                "error": message,
            }, sort_keys=True))
    if failures:
        raise RuntimeError("Production Futures candle smoke test failed: " + " | ".join(failures))


if __name__ == "__main__":
    main()
