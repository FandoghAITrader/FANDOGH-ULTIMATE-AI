
import sys
import time
import logging
from datetime import datetime, timezone

from market_data import fetch_interval, MARKET_SYMBOLS

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(message)s",
)

MARKETS = ("BTC/USD", "XAU/USD")
TIMEFRAMES = ("5m", "15m", "1h", "4h")


def main():
    failures = []

    print("\n========== FANDOGH TOOBIT DATA TEST ==========\n")

    for market in MARKETS:
        config = MARKET_SYMBOLS[market]

        print(f"\nMARKET: {market}")
        print(f"SOURCE: {config['source']}")
        print(f"SYMBOL: {config['symbol']}")

        for interval in TIMEFRAMES:
            try:
                candles = fetch_interval(
                    market,
                    interval,
                    limit=500,
                )

                last = candles.iloc[-1]
                interval_minutes = {
                    "5m": 5,
                    "15m": 15,
                    "1h": 60,
                    "4h": 240,
                }[interval]

                now_ms = int(time.time() * 1000)
                close_time_ms = (
                    int(last["time"])
                    + interval_minutes * 60_000
                )
                age = max(
                    0,
                    (now_ms - close_time_ms) / 60_000,
                )

                candle_time = datetime.fromtimestamp(
                    int(last["time"]) / 1000,
                    tz=timezone.utc,
                ).isoformat()

                print(f"\n[{market} | {interval}] PASS")
                print(f"CANDLES: {len(candles)}")
                print(f"LAST PRICE: {float(last['close']):.6f}")
                print(f"LAST CANDLE UTC: {candle_time}")
                print(f"DATA AGE: {age:.2f} minutes")

            except Exception as error:
                failures.append(
                    f"{market} {interval}: {error}"
                )
                print(f"\n[{market} | {interval}] FAIL")
                print(f"ERROR: {error}")

    print("\n========== TEST SUMMARY ==========")

    if failures:
        print(f"FAILED CHECKS: {len(failures)}")
        for failure in failures:
            print(f"- {failure}")
        sys.exit(1)

    print("ALL MARKETS AND TIMEFRAMES PASSED")
    sys.exit(0)


if __name__ == "__main__":
    main()
