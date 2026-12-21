
import logging
import time
import requests
import pandas as pd

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("market_data")

TIMEOUT = 20
MAX_DATA_AGE_MINUTES = 20
MIN_CANDLES = 250

SESSION = requests.Session()

BTC_URL = "https://api.toobit.com/quote/v1/klines"
GOLD_URL = "https://biquote.io/api/XAUUSD/ohlc"

INTERVALS = {
    "5m": 300_000,
}

COLUMNS = [
    "time", "open", "high", "low", "close",
    "volume", "close_time", "quote_volume",
    "trades", "taker_buy_base", "taker_buy_quote"
]


def validate_data(df, market, interval_ms):
    required = ["time", "open", "high", "low", "close", "volume"]

    for col in required:
        if col not in df.columns:
            raise ValueError(f"{market}: missing {col}")
        df[col] = pd.to_numeric(df[col], errors="coerce")

    df = df.dropna(subset=required)
    df = df.sort_values("time").drop_duplicates("time").reset_index(drop=True)

    now_ms = int(time.time() * 1000)
    df = df[df["time"] + interval_ms <= now_ms].copy()

    if len(df) < MIN_CANDLES:
        raise ValueError(f"{market}: insufficient candles: {len(df)}")

    invalid = (
        (df["high"] < df["low"]) |
        (df["high"] < df[["open", "close"]].max(axis=1)) |
        (df["low"] > df[["open", "close"]].min(axis=1)) |
        (df["volume"] < 0)
    )

    if invalid.any():
        raise ValueError(f"{market}: invalid OHLCV data")

    age = (now_ms - (float(df["time"].iloc[-1]) + interval_ms)) / 60000

    if age > MAX_DATA_AGE_MINUTES:
        raise ValueError(f"{market}: stale data ({age:.1f} minutes)")

    return df


def fetch_btc():
    response = SESSION.get(
        BTC_URL,
        params={
            "symbol": "BTCUSDT",
            "interval": "5m",
            "limit": 500
        },
        timeout=TIMEOUT
    )
    response.raise_for_status()
    raw = response.json()

    if not isinstance(raw, list) or not raw:
        raise ValueError("Invalid BTC API response")

    df = pd.DataFrame(raw)

    if not set(COLUMNS).issubset(df.columns):
        if df.shape[1] >= len(COLUMNS):
            df = df.iloc[:, :len(COLUMNS)].copy()
            df.columns = COLUMNS

    if "time" not in df.columns:
        raise ValueError("BTC timestamp missing")

    return validate_data(df, "BTC/USD", INTERVALS["5m"])


def fetch_gold():
    response = SESSION.get(
        GOLD_URL,
        params={"interval": "5m", "limit": 500},
        timeout=TIMEOUT
    )
    response.raise_for_status()
    data = response.json()

    if not isinstance(data, dict):
        raise ValueError("Invalid XAU/USD API response")

    bars = data.get("bars")
    if not isinstance(bars, list) or not bars:
        raise ValueError("Invalid XAU/USD API response")

    df = pd.DataFrame(bars)
    required = ["openTime", "open", "high", "low", "close"]

    for col in required:
        if col not in df.columns:
            raise ValueError(f"XAU/USD missing field: {col}")

    if "isOpen" in df.columns:
        open_values = df["isOpen"].astype(str).str.lower()
        df = df[open_values.isin(["false", "0"])].copy()

    if df.empty:
        raise ValueError("No closed gold candles")

    raw_time = df["openTime"]
    numeric_time = pd.to_numeric(raw_time, errors="coerce")

    if numeric_time.notna().all():
        sample = abs(float(numeric_time.iloc[-1]))

        if sample >= 1e17:
            timestamps = pd.to_datetime(
                numeric_time, unit="ns", utc=True, errors="coerce"
            )
        elif sample >= 1e14:
            timestamps = pd.to_datetime(
                numeric_time, unit="us", utc=True, errors="coerce"
            )
        elif sample >= 1e11:
            timestamps = pd.to_datetime(
                numeric_time, unit="ms", utc=True, errors="coerce"
            )
        else:
            timestamps = pd.to_datetime(
                numeric_time, unit="s", utc=True, errors="coerce"
            )
    else:
        timestamps = pd.to_datetime(
            raw_time, utc=True, errors="coerce"
        )

    if timestamps.isna().any():
        raise ValueError("Invalid XAU/USD candle timestamps")

    df["time"] = timestamps.astype("int64") // 1_000_000

    if "tickVolume" in df.columns:
        tick_volume = pd.to_numeric(df["tickVolume"], errors="coerce")
    else:
        tick_volume = pd.Series(0, index=df.index, dtype="float64")

    if "volume" in df.columns:
        normal_volume = pd.to_numeric(df["volume"], errors="coerce")
    else:
        normal_volume = pd.Series(0, index=df.index, dtype="float64")

    df["volume"] = tick_volume.where(tick_volume > 0, normal_volume)

    for col in ["open", "high", "low", "close"]:
        df[col] = pd.to_numeric(df[col], errors="coerce")

    df = df[
        ["time", "open", "high", "low", "close", "volume"]
    ].copy()

    return validate_data(df, "XAU/USD", INTERVALS["5m"])


def fetch_market_data():
    results = {}

    for market in ["BTC/USD", "XAU/USD"]:
        try:
            if market == "BTC/USD":
                candles = fetch_btc()
            else:
                candles = fetch_gold()

            interval_ms = INTERVALS["5m"]
            now_ms = int(time.time() * 1000)

            age = max(
                0,
                (
                    now_ms -
                    (float(candles["time"].iloc[-1]) + interval_ms)
                ) / 60000
            )

            results[market] = {
                "status": "OK",
                "candles": candles,
                "price": float(candles["close"].iloc[-1]),
                "age_minutes": age
            }

            logger.info("%s data received", market)

        except Exception as error:
            results[market] = {
                "status": "ERROR",
                "error": str(error)
            }

            logger.error("%s error: %s", market, error)

    return results
