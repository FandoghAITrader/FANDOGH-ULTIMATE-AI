import time
from datetime import datetime, timezone

import requests


URL = "https://api.toobit.com/quote/v1/klines"
SYMBOL = "XAU-SWAP-USDT"
INTERVAL = "15m"
INTERVAL_MS = 15 * 60 * 1000
LIMIT = 500


def main():
    end_time = int(time.time() * 1000)
    start_time = end_time - (LIMIT * INTERVAL_MS)

    response = requests.get(
        URL,
        params={
            "symbol": SYMBOL,
            "interval": INTERVAL,
            "startTime": start_time,
            "endTime": end_time,
            "limit": LIMIT,
        },
        timeout=25,
    )

    print("HTTP STATUS:", response.status_code)
    response.raise_for_status()

    data = response.json()

    if isinstance(data, dict):
        data = data.get("data", data.get("list", []))

    if not isinstance(data, list) or not data:
        raise RuntimeError(
            f"Invalid API response: {str(data)[:500]}"
        )

    valid = []

    for candle in data:
        if not isinstance(candle, (list, tuple)):
            continue

        if len(candle) < 6:
            continue

        try:
            timestamp = int(candle[0])
            open_price = float(candle[1])
            high_price = float(candle[2])
            low_price = float(candle[3])
            close_price = float(candle[4])
            volume = float(candle[5])

            if timestamp <= 0:
                continue

            if min(
                open_price,
                high_price,
                low_price,
                close_price,
            ) <= 0:
                continue

            if high_price < max(open_price, close_price):
                continue

            if low_price > min(open_price, close_price):
                continue

            if high_price < low_price or volume < 0:
                continue

            if timestamp + INTERVAL_MS > end_time:
                continue

            valid.append({
                "time": timestamp,
                "open": open_price,
                "high": high_price,
                "low": low_price,
                "close": close_price,
                "volume": volume,
            })

        except (TypeError, ValueError, OverflowError):
            continue

    unique = {
        candle["time"]: candle
        for candle in valid
    }

    candles = sorted(
        unique.values(),
        key=lambda item: item["time"],
    )

    print("SYMBOL:", SYMBOL)
    print("TIMEFRAME:", INTERVAL)
    print("RAW CANDLES:", len(data))
    print("VALID CLOSED CANDLES:", len(candles))

    if candles:
        last = candles[-1]

        candle_time = datetime.fromtimestamp(
            last["time"] / 1000,
            tz=timezone.utc,
        )

        age = (
            end_time - last["time"] - INTERVAL_MS
        ) / 60000

        print("LAST CANDLE UTC:", candle_time.isoformat())
        print("LAST PRICE:", last["close"])
        print("DATA AGE MINUTES:", round(age, 2))

    if len(candles) < 250:
        raise RuntimeError(
            f"Insufficient gold history: {len(candles)} / 250"
        )

    print("RESULT: GOLD DATA TEST PASSED")


if __name__ == "__main__":
    main()
