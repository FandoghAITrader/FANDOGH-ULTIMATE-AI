import logging
import time
import requests
import pandas as pd

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("market_data")

TIMEOUT = 20
MAX_DATA_AGE_MINUTES = 20
MIN_CANDLES = 250
INTERVAL_MS = 300_000

SESSION = requests.Session()

BTC_URL = "https://api.toobit.com/quote/v1/klines"
GOLD_URL = "https://biquote.io/api/XAUUSD/ohlc"

BTC_COLUMNS = [
    "time", "open", "high", "low", "close",
    "volume", "close_time", "quote_volume",
    "trades", "taker_buy_base", "taker_buy_quote"
]


def parse_gold_time(values):
    """Parse provider timestamps without assuming pandas' internal time unit."""
    raw = values.astype("string").str.strip()
    numeric = pd.to_numeric(raw, errors="coerce")

    if numeric.notna().all():
        sample = abs(float(numeric.iloc[-1]))

        if 1e13 <= sample < 1e14:
            timestamps = pd.to_datetime(
                raw,
                format="%Y%m%d%H%M%S",
                utc=True,
                errors="coerce"
            )
        elif sample >= 1e17:
            timestamps = pd.to_datetime(
                numeric, unit="ns", utc=True, errors="coerce"
            )
        elif sample >= 1e14:
            timestamps = pd.to_datetime(
                numeric, unit="us", utc=True, errors="coerce"
            )
        elif sample >= 1e11:
            timestamps = pd.to_datetime(
                numeric, unit="ms", utc=True, errors="coerce"
            )
        elif sample >= 1e8:
            timestamps = pd.to_datetime(
                numeric, unit="s", utc=True, errors="coerce"
            )
        else:
            raise ValueError(
                f"XAU/USD invalid numeric timestamp: {sample}"
            )
    else:
        timestamps = pd.to_datetime(
            raw, utc=True, errors="coerce"
        )

    if timestamps.isna().any():
        bad_values = raw[timestamps.isna()].head(3).tolist()
        raise ValueError(
            f"Invalid XAU/USD openTime values: {bad_values}"
        )

    return timestamps


def validate_data(df, market):
    required = [
        "time", "open", "high", "low", "close", "volume"
    ]

    for col in required:
        if col not in df.columns:
            raise ValueError(f"{market}: missing {col}")

        df[col] = pd.to_numeric(
            df[col], errors="coerce"
        )

    df = df.dropna(subset=required)
    df = df.sort_values("time")
    df = df.drop_duplicates("time").reset_index(drop=True)

    if df.empty:
        raise ValueError(f"{market}: no valid candles")

    now_ms = int(time.time() * 1000)

    # Keep only closed 5-minute candles.
    df = df[
        df["time"] + INTERVAL_MS <= now_ms
    ].copy()

    if len(df) < MIN_CANDLES:
        raise ValueError(
            f"{market}: insufficient closed candles: "
            f"{len(df)} (need {MIN_CANDLES})"
        )

    invalid = (
        (df["high"] < df["low"]) |
        (df["high"] < df[["open", "close"]].max(axis=1)) |
        (df["low"] > df[["open", "close"]].min(axis=1)) |
        (df["volume"] < 0)
    )

    if invalid.any():
        raise ValueError(
            f"{market}: invalid OHLCV data"
        )

    last_time_ms = float(df["time"].iloc[-1])

    age_minutes = (
        now_ms - (last_time_ms + INTERVAL_MS)
    ) / 60000

    last_time_text = pd.to_datetime(
        last_time_ms,
        unit="ms",
        utc=True
    ).isoformat()

    if age_minutes < -1:
        raise ValueError(
            f"{market}: future candle time: {last_time_text}"
        )

    if age_minutes > MAX_DATA_AGE_MINUTES:
        raise ValueError(
            f"{market}: stale data ({age_minutes:.1f} minutes); "
            f"latest candle openTime={last_time_text}"
        )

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

    if isinstance(raw[0], dict):
        df = pd.DataFrame(raw)

        if "time" not in df.columns and "openTime" in df.columns:
            df = df.rename(
                columns={"openTime": "time"}
            )
    else:
        df = pd.DataFrame(raw)

        if df.shape[1] < len(BTC_COLUMNS):
            raise ValueError(
                "BTC API returned insufficient columns"
            )

        df = df.iloc[:, :len(BTC_COLUMNS)].copy()
        df.columns = BTC_COLUMNS

    if "time" not in df.columns:
        raise ValueError("BTC timestamp missing")

    return validate_data(df, "BTC/USD")


def fetch_gold():
    response = SESSION.get(
        GOLD_URL,
        params={
            "interval": "5m",
            "limit": 288
        },
        timeout=TIMEOUT
    )

    response.raise_for_status()
    data = response.json()

    if not isinstance(data, dict):
        raise ValueError(
            "Invalid XAU/USD API response"
        )

    bars = data.get("bars")

    if not isinstance(bars, list) or not bars:
        raise ValueError(
            "XAU/USD API returned no bars"
        )

    df = pd.DataFrame(bars)

    if "openTime" not in df.columns:
        raise ValueError(
            f"XAU/USD missing openTime; fields={list(df.columns)}"
        )

    logger.info(
        "GOLD RAW openTime sample: %r | type: %s",
        df["openTime"].tail(3).tolist(),
        df["openTime"].dtype
    )

    required = [
        "openTime", "open", "high", "low", "close"
    ]

    for col in required:
        if col not in df.columns:
            raise ValueError(
                f"XAU/USD missing field: {col}"
            )

    if "isOpen" in df.columns:
        is_open = (
            df["isOpen"]
            .astype(str)
            .str.strip()
            .str.lower()
        )

        df = df[
            ~is_open.isin(["true", "1", "yes"])
        ].copy()

    if df.empty:
        raise ValueError(
            "XAU/USD API returned no closed candles"
        )

    timestamps = parse_gold_time(df["openTime"])

    # Convert each UTC timestamp to Unix milliseconds explicitly.
    # This avoids relying on pandas' internal datetime resolution.
    df["time"] = timestamps.map(
        lambda value: int(value.timestamp() * 1000)
    )

    if "tickVolume" in df.columns:
        tick_volume = pd.to_numeric(
            df["tickVolume"],
            errors="coerce"
        ).fillna(0)
    else:
        tick_volume = pd.Series(
            0,
            index=df.index,
            dtype="float64"
        )

    if "volume" in df.columns:
        normal_volume = pd.to_numeric(
            df["volume"],
            errors="coerce"
        ).fillna(0)
    else:
        normal_volume = pd.Series(
            0,
            index=df.index,
            dtype="float64"
        )

    df["volume"] = tick_volume.where(
        tick_volume > 0,
        normal_volume
    )

    for col in ["open", "high", "low", "close"]:
        df[col] = pd.to_numeric(
            df[col],
            errors="coerce"
        )

    df = df[
        ["time", "open", "high", "low", "close", "volume"]
    ].copy()

    return validate_data(df, "XAU/USD")


def fetch_market_data():
    results = {}

    for market in ["BTC/USD", "XAU/USD"]:
        try:
            if market == "BTC/USD":
                candles = fetch_btc()
            else:
                candles = fetch_gold()

            now_ms = int(time.time() * 1000)

            age_minutes = max(
                0,
                (
                    now_ms -
                    (
                        float(candles["time"].iloc[-1])
                        + INTERVAL_MS
                    )
                ) / 60000
            )

            results[market] = {
                "status": "OK",
                "candles": candles,
                "price": float(
                    candles["close"].iloc[-1]
                ),
                "age_minutes": age_minutes
            }

            logger.info(
                "%s data received",
                market
            )

        except Exception as error:
            results[market] = {
                "status": "ERROR",
                "error": str(error)
            }

            logger.error(
                "%s error: %s",
                market,
                error
            )

    return results
