
import logging
import time
import math
import requests
import pandas as pd

logging.basicConfig(level=logging.INFO)

logger = logging.getLogger(__name__)

TIMEOUT = 20
MAX_DATA_AGE_MINUTES = 20
MIN_CANDLES = 250

SESSION = requests.Session()

BTC_URL = "https://api.toobit.com/quote/v1/klines"

INTERVALS = {
    "1m": 60_000,
    "5m": 300_000,
    "15m": 900_000,
    "30m": 1_800_000,
    "1h": 3_600_000,
    "4h": 14_400_000,
    "1d": 86_400_000
}

COLUMNS = [
    "time",
    "open",
    "high",
    "low",
    "close",
    "volume",
    "deprecated",
    "quote_volume",
    "trades",
    "taker_buy_base",
    "taker_buy_quote"
]


def validate_data(df, market, interval_ms):

    required = [
        "time", "open", "high",
        "low", "close", "volume"
    ]

    if not isinstance(df, pd.DataFrame):
        raise ValueError(f"{market}: invalid dataframe")

    df = df.copy()

    for col in required:
        if col not in df.columns:
            raise ValueError(f"{market}: missing {col}")

        df[col] = pd.to_numeric(
            df[col], errors="coerce"
        )

    df = df.dropna(subset=required)

    df["time"] = df["time"].astype("int64")

    df = df.sort_values("time")
    df = df.drop_duplicates(
        subset=["time"],
        keep="last"
    ).reset_index(drop=True)

    now_ms = int(time.time() * 1000)

    # فقط کندل‌های بسته‌شده
    df = df[
        df["time"] + interval_ms <= now_ms
    ].copy()

    if len(df) < MIN_CANDLES:
        raise ValueError(
            f"{market}: insufficient closed candles"
        )

    prices = df[["open", "high", "low", "close"]]

    if (prices <= 0).any().any():
        raise ValueError(f"{market}: invalid price")

    if (df["volume"] < 0).any():
        raise ValueError(f"{market}: invalid volume")

    numeric_values = df[
        ["open", "high", "low", "close", "volume"]
    ].to_numpy()

    if not all(
        math.isfinite(float(value))
        for value in numeric_values.flatten()
    ):
        raise ValueError(f"{market}: non-finite data")

    if (
        df["high"] <
        df[["open", "close", "low"]].max(axis=1)
    ).any():
        raise ValueError(f"{market}: invalid high")

    if (
        df["low"] >
        df[["open", "close", "high"]].min(axis=1)
    ).any():
        raise ValueError(f"{market}: invalid low")

    latest_close_time = (
        int(df["time"].iloc[-1]) + interval_ms
    )

    age_minutes = (
        now_ms - latest_close_time
    ) / 60000

    if age_minutes < 0:
        raise ValueError(f"{market}: future candle")

    if age_minutes > MAX_DATA_AGE_MINUTES:
        raise ValueError(
            f"{market}: stale data "
            f"({age_minutes:.1f} minutes)"
        )

    return df


def fetch_btc(interval="5m", limit=500):

    if interval not in INTERVALS:
        raise ValueError("Unsupported BTC interval")

    if not isinstance(limit, int) or not 250 <= limit <= 1000:
        raise ValueError("Limit must be between 250 and 1000")

    interval_ms = INTERVALS[interval]

    end_time = int(time.time() * 1000)
    start_time = end_time - interval_ms * (limit + 2)

    response = SESSION.get(
        BTC_URL,
        params={
            "symbol": "BTCUSDT",
            "interval": interval,
            "limit": limit,
            "startTime": start_time,
            "endTime": end_time
        },
        timeout=TIMEOUT
    )

    response.raise_for_status()

    raw = response.json()

    if not isinstance(raw, list) or not raw:
        raise ValueError("Invalid BTC API response")

    if any(
        not isinstance(row, (list, tuple))
        or len(row) != len(COLUMNS)
        for row in raw
    ):
        raise ValueError("Unexpected BTC candle format")

    df = pd.DataFrame(raw, columns=COLUMNS)

    return validate_data(
        df,
        "BTC/USD",
        interval_ms
    )


def fetch_gold():

    raise NotImplementedError(
        "Gold provider is not configured. "
        "No unverified gold data will be used."
    )


def fetch_market_data():

    results = {}

    sources = {
        "BTC/USD": fetch_btc,
        "XAU/USD": fetch_gold
    }

    for market, function in sources.items():

        try:
            df = function()

            latest_time = int(df["time"].iloc[-1])

            age_minutes = (
                time.time() * 1000
                - latest_time
                - INTERVALS["5m"]
            ) / 60000

            results[market] = {
                "status": "OK",
                "price": float(df["close"].iloc[-1]),
                "candles": df,
                "age_minutes": round(age_minutes, 2)
            }

            logger.info(
                "%s data received successfully",
                market
            )

        except Exception as error:

            logger.error(
                "%s data error: %s",
                market,
                error
            )

            results[market] = {
                "status": "ERROR",
                "error": str(error)
            }

    return results
