
import logging
import time
import requests
import pandas as pd

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("market_data")

TIMEOUT = 20
MAX_DATA_AGE_MINUTES = 20
MIN_CANDLES = 250

INTERVALS = {
    "5m": 300_000,
    "15m": 900_000,
    "1h": 3_600_000,
    "4h": 14_400_000
}

TIMEFRAME_MIN_CANDLES = {
    "5m": 250,
    "15m": 60,
    "1h": 60,
    "4h": 60
}

SESSION = requests.Session()

BTC_URL = "https://api.toobit.com/quote/v1/klines"
GOLD_URL = "https://biquote.io/api/XAUUSD/ohlc"

BTC_COLUMNS = [
    "time", "open", "high", "low", "close",
    "volume", "close_time", "quote_volume",
    "trades", "taker_buy_base", "taker_buy_quote"
]


def parse_gold_time(values):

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
            raise ValueError("Invalid XAU/USD timestamp")

    else:
        timestamps = pd.to_datetime(
            raw, utc=True, errors="coerce"
        )

    if timestamps.isna().any():
        raise ValueError("Invalid XAU/USD timestamps")

    return timestamps


def validate_data(df, market, interval="5m"):

    if interval not in INTERVALS:
        raise ValueError(f"Unsupported interval: {interval}")

    interval_ms = INTERVALS[interval]
    minimum = TIMEFRAME_MIN_CANDLES[interval]

    required = [
        "time", "open", "high", "low", "close", "volume"
    ]

    df = df.copy()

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

    # Remove unfinished candles.
    df = df[
        df["time"] + interval_ms <= now_ms
    ].copy()

    if len(df) < minimum:
        raise ValueError(
            f"{market} {interval}: insufficient candles "
            f"{len(df)} (need {minimum})"
        )

    invalid = (
        (df["high"] < df["low"]) |
        (df["high"] < df[["open", "close"]].max(axis=1)) |
        (df["low"] > df[["open", "close"]].min(axis=1)) |
        (df["volume"] < 0)
    )

    if invalid.any():
        raise ValueError(f"{market}: invalid OHLCV data")

    last_time_ms = float(df["time"].iloc[-1])

    age_minutes = (
        now_ms - (last_time_ms + interval_ms)
    ) / 60000

    last_time_text = pd.to_datetime(
        last_time_ms,
        unit="ms",
        utc=True
    ).isoformat()

    # Allow one candle interval plus the normal data tolerance.
    allowed_age = (
        interval_ms / 60000
    ) + MAX_DATA_AGE_MINUTES

    if age_minutes < -1:
        raise ValueError(
            f"{market}: future candle time: {last_time_text}"
        )

    if age_minutes > allowed_age:
        raise ValueError(
            f"{market}: stale {interval} data "
            f"({age_minutes:.1f} minutes)"
        )

    return df


def fetch_btc(interval="5m", limit=500):

    response = SESSION.get(
        BTC_URL,
        params={
            "symbol": "BTCUSDT",
            "interval": interval,
            "limit": limit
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
            df = df.rename(columns={"openTime": "time"})

    else:

        df = pd.DataFrame(raw)

        if df.shape[1] < len(BTC_COLUMNS):
            raise ValueError("BTC API returned insufficient columns")

        df = df.iloc[:, :len(BTC_COLUMNS)].copy()
        df.columns = BTC_COLUMNS

    if "time" not in df.columns:
        raise ValueError("BTC timestamp missing")

    return validate_data(df, "BTC/USD", interval)


def fetch_gold(interval="5m", limit=288):

    response = SESSION.get(
        GOLD_URL,
        params={
            "interval": interval,
            "limit": limit
        },
        timeout=TIMEOUT
    )

    response.raise_for_status()
    data = response.json()

    if not isinstance(data, dict):
        raise ValueError("Invalid XAU/USD API response")

    bars = data.get("bars")

    if not isinstance(bars, list) or not bars:
        raise ValueError("XAU/USD API returned no bars")

    df = pd.DataFrame(bars)

    if "openTime" not in df.columns:
        raise ValueError("XAU/USD missing openTime")

    required = [
        "openTime", "open", "high", "low", "close"
    ]

    for col in required:
        if col not in df.columns:
            raise ValueError(f"XAU/USD missing field: {col}")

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
        raise ValueError("XAU/USD has no closed candles")

    timestamps = parse_gold_time(df["openTime"])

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
            0, index=df.index, dtype="float64"
        )

    if "volume" in df.columns:

        normal_volume = pd.to_numeric(
            df["volume"],
            errors="coerce"
        ).fillna(0)

    else:

        normal_volume = pd.Series(
            0, index=df.index, dtype="float64"
        )

    df["volume"] = tick_volume.where(
        tick_volume > 0,
        normal_volume
    )

    for col in ["open", "high", "low", "close"]:

        df[col] = pd.to_numeric(
            df[col], errors="coerce"
        )

    df = df[
        ["time", "open", "high", "low", "close", "volume"]
    ].copy()

    return validate_data(df, "XAU/USD", interval)


def fetch_timeframes(market, main_candles):

    result = {
        "5m": main_candles.to_dict("records")
    }

    for interval in ["15m", "1h", "4h"]:

        try:

            if market == "BTC/USD":
                candles = fetch_btc(interval, 500)
            else:
                candles = fetch_gold(interval, 288)

            result[interval] = candles.to_dict("records")

            logger.info(
                "%s %s timeframe received: %s candles",
                market,
                interval,
                len(candles)
            )

        except Exception as error:

            logger.warning(
                "%s %s timeframe unavailable: %s",
                market,
                interval,
                error
            )

    return result


def fetch_market_data():

    results = {}

    for market in ["BTC/USD", "XAU/USD"]:

        try:

            if market == "BTC/USD":
                candles = fetch_btc("5m", 500)
            else:
                candles = fetch_gold("5m", 288)

            now_ms = int(time.time() * 1000)

            age_minutes = max(
                0,
                (
                    now_ms -
                    (
                        float(candles["time"].iloc[-1])
                        + INTERVALS["5m"]
                    )
                ) / 60000
            )

            # Fetch independent higher timeframes.
            timeframe_data = fetch_timeframes(
                market,
                candles
            )

            results[market] = {
                "status": "OK",
                "candles": candles,
                "price": float(candles["close"].iloc[-1]),
                "age_minutes": age_minutes,
                "timeframes": timeframe_data
            }

            logger.info(
                "%s data received successfully",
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
