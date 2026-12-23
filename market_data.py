
import logging
import time
import requests
import pandas as pd

logger = logging.getLogger("FANDOGH_MARKET_DATA")

TIMEOUT = 25
MAX_DATA_AGE_MINUTES = 20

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
    "User-Agent": "FANDOGH-ULTIMATE-AI/2.0"
})

TOOBIT_KLINES_URL = "https://api.toobit.com/quote/v1/klines"

MARKET_SYMBOLS = {
    "BTC/USD": {
        "symbol": "BTCUSDT",
        "source": "TOOBIT_SPOT",
    },
    "XAU/USD": {
        "symbol": "XAU-SWAP-USDT",
        "source": "TOOBIT_PERPETUAL",
    },
}


def _extract_rows(response_data):
    """Normalize supported Toobit response containers."""

    if isinstance(response_data, list):
        return response_data

    if isinstance(response_data, dict):

        for key in ("data", "list", "result", "rows"):

            value = response_data.get(key)

            if isinstance(value, list):
                return value

    raise ValueError("Invalid Toobit kline response")


def _normalize_candle_rows(rows, market):
    """Convert Toobit array or object candles to OHLCV dataframe."""

    normalized = []

    for row in rows:

        try:

            if isinstance(row, (list, tuple)):

                if len(row) < 6:
                    continue

                timestamp = row[0]
                open_price = row[1]
                high_price = row[2]
                low_price = row[3]
                close_price = row[4]
                volume = row[5]

            elif isinstance(row, dict):

                timestamp = (
                    row.get("time")
                    or row.get("openTime")
                    or row.get("timestamp")
                    or row.get("t")
                )

                open_price = row.get("open", row.get("o"))
                high_price = row.get("high", row.get("h"))
                low_price = row.get("low", row.get("l"))
                close_price = row.get("close", row.get("c"))
                volume = row.get("volume", row.get("v", 0))

                if timestamp is None:
                    continue

            else:
                continue

            timestamp = int(float(timestamp))

            # Toobit kline timestamps are expected in milliseconds.
            if timestamp < 100_000_000_000:
                timestamp *= 1000

            normalized.append({
                "time": timestamp,
                "open": float(open_price),
                "high": float(high_price),
                "low": float(low_price),
                "close": float(close_price),
                "volume": float(volume),
            })

        except (TypeError, ValueError, OverflowError):
            continue

    if not normalized:
        raise ValueError(
            f"{market}: no parseable Toobit candles"
        )

    return pd.DataFrame(normalized)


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

    df = df.dropna(subset=required)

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

    df["time"] = df["time"].astype("int64")

    last_time_ms = int(df["time"].iloc[-1])
    last_close_time = last_time_ms + interval_ms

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

    return df


def fetch_toobit(market, interval="15m", limit=500):

    if market not in MARKET_SYMBOLS:
        raise ValueError(
            f"Unsupported market: {market}"
        )

    if interval not in INTERVALS:
        raise ValueError(
            f"Unsupported interval: {interval}"
        )

    config = MARKET_SYMBOLS[market]
    symbol = config["symbol"]

    response = SESSION.get(
        TOOBIT_KLINES_URL,
        params={
            "symbol": symbol,
            "interval": interval,
            "limit": limit,
        },
        timeout=TIMEOUT,
    )

    response.raise_for_status()

    raw = response.json()
    rows = _extract_rows(raw)

    df = _normalize_candle_rows(
        rows,
        market,
    )

    result = validate_data(
        df,
        market,
        interval,
    )

    logger.info(
        "%s received %s valid closed candles from Toobit (%s)",
        market,
        len(result),
        symbol,
    )

    return result


def fetch_btc(interval="15m", limit=500):

    return fetch_toobit(
        "BTC/USD",
        interval=interval,
        limit=limit,
    )


def fetch_gold(interval="15m", limit=500):

    return fetch_toobit(
        "XAU/USD",
        interval=interval,
        limit=limit,
    )


def fetch_interval(market, interval, limit=500):

    return fetch_toobit(
        market,
        interval=interval,
        limit=limit,
    )


def fetch_timeframes(market, main_candles):

    result = {
        MAIN_INTERVAL: main_candles.to_dict(
            "records"
        )
    }

    for interval in ("5m", "1h", "4h"):

        try:

            candles = fetch_interval(
                market,
                interval,
                limit=500,
            )

            result[interval] = candles.to_dict(
                "records"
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

    for market in ("BTC/USD", "XAU/USD"):

        try:

            candles = fetch_interval(
                market,
                MAIN_INTERVAL,
                limit=500,
            )

            now_ms = int(time.time() * 1000)

            last_close_time = (
                int(candles["time"].iloc[-1])
                + INTERVALS[MAIN_INTERVAL]
            )

            age_minutes = max(
                0.0,
                (now_ms - last_close_time) / 60000,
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

            config = MARKET_SYMBOLS[market]

            results[market] = {
                "status": "OK",
                "candles": candles,
                "price": float(
                    candles["close"].iloc[-1]
                ),
                "age_minutes": age_minutes,
                "main_interval": MAIN_INTERVAL,
                "timeframes": timeframe_data,
                "data_source": config["source"],
                "source_symbol": config["symbol"],
            }

            logger.info(
                "%s 15m main data received: %s candles; "
                "source=%s; symbol=%s; age=%.2f minutes",
                market,
                len(candles),
                config["source"],
                config["symbol"],
                age_minutes,
            )

        except Exception as error:

            results[market] = {
                "status": "ERROR",
                "error": str(error),
                "main_interval": MAIN_INTERVAL,
                "data_source": MARKET_SYMBOLS[market]["source"],
                "source_symbol": MARKET_SYMBOLS[market]["symbol"],
            }

            logger.error(
                "%s market data error: %s",
                market,
                error,
            )

    return results
