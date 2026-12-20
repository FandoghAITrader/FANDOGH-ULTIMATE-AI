
import logging
import time
import requests
import pandas as pd

logging.basicConfig(level=logging.INFO)

TIMEOUT = 20
MAX_DATA_AGE_MINUTES = 20

SESSION = requests.Session()


def validate_data(df, market):

    required = [
        "time", "open", "high", "low", "close", "volume"
    ]

    for col in required:
        if col not in df.columns:
            raise ValueError(f"{market}: missing {col}")

    df = df.dropna(subset=required).copy()
    df = df.sort_values("time").reset_index(drop=True)

    if len(df) < 200:
        raise ValueError(f"{market}: insufficient candles")

    numeric = ["open", "high", "low", "close", "volume"]

    for col in numeric:
        df[col] = pd.to_numeric(df[col], errors="coerce")

    df = df.dropna(subset=numeric)

    if (df[["open", "high", "low", "close"]] <= 0).any().any():
        raise ValueError(f"{market}: invalid price")

    now_ms = int(time.time() * 1000)
    latest_ms = int(df["time"].iloc[-1])

    age_minutes = (now_ms - latest_ms) / 60000

    if age_minutes < -5:
        raise ValueError(f"{market}: future candle detected")

    if age_minutes > MAX_DATA_AGE_MINUTES:
        raise ValueError(
            f"{market}: stale data ({age_minutes:.1f} minutes)"
        )

    return df


def fetch_btc(interval="5m", limit=500):

    url = "https://api.toobit.com/quote/v1/klines"

    response = SESSION.get(
        url,
        params={
            "symbol": "BTCUSDT",
            "interval": interval,
            "limit": limit
        },
        timeout=TIMEOUT
    )

    response.raise_for_status()
    raw = response.json()

    if not isinstance(raw, list):
        raise ValueError("Invalid BTC API response")

    df = pd.DataFrame(
        raw,
        columns=[
            "time", "open", "high", "low",
            "close", "volume", "close_time",
            "quote_volume", "trades",
            "taker_buy_base", "taker_buy_quote",
            "ignored"
        ]
    )

    df["time"] = pd.to_numeric(df["time"])
    df["time"] = df["time"].astype("int64")

    return validate_data(df, "BTC/USD")


def fetch_gold():

    raise NotImplementedError(
        "Configure a verified gold market data provider "
        "before enabling XAU/USD signals."
    )


def fetch_market_data():

    results = {}

    for market, function in [
        ("BTC/USD", fetch_btc),
        ("XAU/USD", fetch_gold)
    ]:

        try:
            df = function()

            results[market] = {
                "status": "OK",
                "price": float(df["close"].iloc[-1]),
                "candles": df,
                "age_minutes": round(
                    (
                        time.time() * 1000 -
                        int(df["time"].iloc[-1])
                    ) / 60000,
                    2
                )
            }

        except Exception as error:

            logging.error(
                "%s data error: %s",
                market,
                error
            )

            results[market] = {
                "status": "ERROR",
                "error": str(error)
            }

    return results
