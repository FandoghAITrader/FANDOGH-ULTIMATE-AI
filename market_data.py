
import logging
import time
import requests
import pandas as pd

logger = logging.getLogger("FANDOGH_MARKET_DATA")

TIMEOUT = 20
MAX_DATA_AGE_MINUTES = 20

# Main decision timeframe
MAIN_INTERVAL = "15m"

INTERVALS = {
    "5m": 300_000,
    "15m": 900_000,
    "1h": 3_600_000,
    "4h": 14_400_000,
}

TIMEFRAME_MIN_CANDLES = {
    "5m": 60,
    "15m": 250,
    "1h": 60,
    "4h": 60,
}

SESSION = requests.Session()
SESSION.headers.update({
    "User-Agent": "FANDOGH-ULTIMATE-AI/1.0"
})

BTC_URL = "https://api.toobit.com/quote/v1/klines"
GOLD_URL = "https://biquote.io/api/XAUUSD/ohlc"

BTC_COLUMNS = [
    "time",
    "open",
    "high",
    "low",
    "close",
    "volume",
    "close_time",
    "quote_volume",
    "trades",
    "taker_buy_base",
    "taker_buy_quote",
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
                errors="coerce",
            )

        elif sample >= 1e17:
            timestamps = pd.to_datetime(
                numeric,
                unit="ns",
                utc=True,
                errors="coerce",
            )

        elif sample >= 1e14:
            timestamps = pd.to_datetime(
                numeric,
                unit="us",
                utc=True,
                errors="coerce",
            )

        elif sample >= 1e11:
            timestamps = pd.to_datetime(
                numeric,
                unit="ms",
                utc=True,
                errors="coerce",
            )

        elif sample >= 1e8:
            timestamps = pd.to_datetime(
                numeric,
                unit="s",
                utc=True,
                errors="coerce",
            )

        else:
            raise ValueError("Invalid XAU/USD timestamp")

    else:
        timestamps = pd.to_datetime(
            raw,
            utc=True,
            errors="coerce",
        )

    if timestamps.isna().any():
        raise ValueError("Invalid XAU/USD timestamps")

    return timestamps


def validate_data(df, market, interval):

    if interval not in INTERVALS:
        raise ValueError(
            f"Unsupported interval: {interval}"
        )

    if not isinstance(df, pd.DataFrame):
        raise ValueError("Invalid candle dataframe")

    interval_ms = INTERVALS[interval]
    minimum = TIMEFRAME_MIN_CANDLES[interval]

    required = [
        "time",
        "open",
        "high",
        "low",
        "close",
        "volume",
    ]

    df = df.copy()

    for column in required:

        if column not in df.columns:
            raise ValueError(
                f"{market}: missing {column}"
            )

        df[column] = pd.to_numeric(
            df[column],
            errors="coerce",
        )

    df = df.dropna(
        subset=required
    )

    df = df.sort_values("time")
    df = df.drop_duplicates("time")
    df = df.reset_index(drop=True)

    if df.empty:
        raise ValueError(
            f"{market}: no valid candles"
        )

    now_ms = int(time.time() * 1000)

    # Exclude unfinished candles.
    df = df[
        df["time"] + interval_ms <= now_ms
    ].copy()

    df = df.reset_index(drop=True)

    if len(df) < minimum:
        raise ValueError(
            f"{market} {interval}: insufficient candles "
            f"{len(df)} (need {minimum})"
        )

    invalid = (
        (df["time"] <= 0)
        | (df["open"] <= 0)
        | (df["high"] <= 0)
        | (df["low"] <= 0)
        | (df["close"] <= 0)
        | (df["volume"] < 0)
        | (df["high"] < df["low"])
        | (
            df["high"]
            < df[["open", "close"]].max(axis=1)
        )
        | (
            df["low"]
            > df[["open", "close"]].min(axis=1)
        )
    )

    if invalid.any():
        raise ValueError(
            f"{market}: invalid OHLCV data"
        )

    last_time_ms = float(
        df["time"].iloc[-1]
    )

    last_close_time = (
        last_time_ms + interval_ms
    )

    age_minutes = (
        now_ms - last_close_time
    ) / 60000

    if age_minutes < -1:
        raise ValueError(
            f"{market}: future candle timestamp"
        )

    allowed_age = (
        interval_ms / 60000
    ) + MAX_DATA_AGE_MINUTES

    if age_minutes > allowed_age:
        raise ValueError(
            f"{market}: stale {interval} data "
            f"({age_minutes:.1f} minutes)"
        )

    df["time"] = df["time"].astype("int64")

    return df


def fetch_btc(interval="15m", limit=500):

    if interval not in INTERVALS:
        raise ValueError(
            f"Unsupported BTC interval: {interval}"
        )

    response = SESSION.get(
        BTC_URL,
        params={
            "symbol": "BTCUSDT",
            "interval": interval,
            "limit": limit,
        },
        timeout=TIMEOUT,
    )

    response.raise_for_status()

    raw = response.json()

    if not isinstance(raw, list) or not raw:
        raise ValueError(
            "Invalid BTC API response"
        )

    if isinstance(raw[0], dict):

        df = pd.DataFrame(raw)

        if (
            "time" not in df.columns
            and "openTime" in df.columns
        ):
            df = df.rename(
                columns={"openTime": "time"}
            )

    else:

        df = pd.DataFrame(raw)

        if df.shape[1] < len(BTC_COLUMNS):
            raise ValueError(
                "BTC API returned insufficient columns"
            )

        df = df.iloc[
            :, :len(BTC_COLUMNS)
        ].copy()

        df.columns = BTC_COLUMNS

    if "time" not in df.columns:
        raise ValueError(
            "BTC timestamp missing"
        )

    return validate_data(
        df,
        "BTC/USD",
        interval,
    )


def fetch_gold(interval="15m", limit=500):

    if interval not in INTERVALS:
        raise ValueError(
            f"Unsupported XAU interval: {interval}"
        )

    response = SESSION.get(
        GOLD_URL,
        params={
            "interval": interval,
            "limit": limit,
        },
        timeout=TIMEOUT,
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

    required = [
        "openTime",
        "open",
        "high",
        "low",
        "close",
    ]

    for column in required:

        if column not in df.columns:
            raise ValueError(
                f"XAU/USD missing field: {column}"
            )

    if "isOpen" in df.columns:

        is_open = (
            df["isOpen"]
            .astype(str)
            .str.strip()
            .str.lower()
        )

        df = df[
            ~is_open.isin([
                "true",
                "1",
                "yes",
            ])
        ].copy()

    if df.empty:
        raise ValueError(
            "XAU/USD has no closed candles"
        )

    timestamps = parse_gold_time(
        df["openTime"]
    )

    df["time"] = timestamps.map(
        lambda value: int(
            value.timestamp() * 1000
        )
    )

    if "tickVolume" in df.columns:

        tick_volume = pd.to_numeric(
            df["tickVolume"],
            errors="coerce",
        ).fillna(0)

    else:

        tick_volume = pd.Series(
            0,
            index=df.index,
            dtype="float64",
        )

    if "volume" in df.columns:

        normal_volume = pd.to_numeric(
            df["volume"],
            errors="coerce",
        ).fillna(0)

    else:

        normal_volume = pd.Series(
            0,
            index=df.index,
            dtype="float64",
        )

    df["volume"] = tick_volume.where(
        tick_volume > 0,
        normal_volume,
    )

    for column in [
        "open",
        "high",
        "low",
        "close",
    ]:

        df[column] = pd.to_numeric(
            df[column],
            errors="coerce",
        )

    df = df[
        [
            "time",
            "open",
            "high",
            "low",
            "close",
            "volume",
        ]
    ].copy()

    return validate_data(
        df,
        "XAU/USD",
        interval,
    )


def fetch_interval(market, interval, limit=500):

    if market == "BTC/USD":
        return fetch_btc(
            interval=interval,
            limit=limit,
        )

    if market == "XAU/USD":
        return fetch_gold(
            interval=interval,
            limit=limit,
        )

    raise ValueError(
        f"Unsupported market: {market}"
    )


def fetch_timeframes(market, main_candles):

    result = {
        MAIN_INTERVAL: main_candles.to_dict(
            "records"
        )
    }

    # Supporting timeframes:
    # 5m = entry refinement
    # 1h and 4h = broader market direction

    for interval in [
        "5m",
        "1h",
        "4h",
    ]:

        try:

            candles = fetch_interval(
                market,
                interval,
                limit=500,
            )

            result[interval] = (
                candles.to_dict("records")
            )

            logger.info(
                "%s %s timeframe received: %s candles",
                market,
                interval,
                len(candles),
            )

        except Exception as error:

            logger.warning(
                "%s %s timeframe unavailable: %s",
                market,
                interval,
                error,
            )

            result[interval] = []

    return result


def fetch_market_data():

    results = {}

    markets = [
        "BTC/USD",
        "XAU/USD",
    ]

    for market in markets:

        try:

            # Main analysis candles are now 15m.
            candles = fetch_interval(
                market,
                MAIN_INTERVAL,
                limit=500,
            )

            now_ms = int(
                time.time() * 1000
            )

            last_close_time = (
                float(candles["time"].iloc[-1])
                + INTERVALS[MAIN_INTERVAL]
            )

            age_minutes = max(
                0.0,
                (
                    now_ms - last_close_time
                ) / 60000,
            )

            if age_minutes > MAX_DATA_AGE_MINUTES:
                raise ValueError(
                    f"{market}: main 15m candle is stale "
                    f"({age_minutes:.1f} minutes)"
                )

            timeframe_data = fetch_timeframes(
                market,
                candles,
            )

            results[market] = {
                "status": "OK",
                "candles": candles,
                "price": float(
                    candles["close"].iloc[-1]
                ),
                "age_minutes": age_minutes,
                "main_interval": MAIN_INTERVAL,
                "timeframes": timeframe_data,
            }

            logger.info(
                "%s 15m main data received: %s candles",
                market,
                len(candles),
            )

        except Exception as error:

            results[market] = {
                "status": "ERROR",
                "error": str(error),
                "main_interval": MAIN_INTERVAL,
            }

            logger.error(
                "%s market data error: %s",
                market,
                error,
            )

    return results
