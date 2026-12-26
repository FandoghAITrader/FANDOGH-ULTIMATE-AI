import logging
import time
import requests
import pandas as pd
import numpy as np

from position_sizing import parse_market_rules

logger = logging.getLogger("FANDOGH_MARKET_DATA")

TIMEOUT = 25
MAX_DATA_AGE_MINUTES = 80
MAX_LIVE_PRICE_AGE_SECONDS = 120.0
MAIN_INTERVAL = "1h"
EXCHANGE_INFO_CACHE_SECONDS = 300.0

INTERVALS = {
    "5m": 300_000,
    "15m": 900_000,
    "1h": 3_600_000,
    "4h": 14_400_000,
    "1d": 86_400_000,
}
TIMEFRAME_MIN_CANDLES = {"5m": 60, "15m": 250, "1h": 60, "4h": 60, "1d": 60}

TIMEFRAME_MAX_AGE_MINUTES = {
    "5m": 10.0,
    "15m": 20.0,
    "1h": 80.0,
    "4h": 260.0,
    "1d": 1_560.0,
}
GAP_CHECK_CANDLES = 60
MAX_GAP_INTERVALS = 2

SESSION = requests.Session()
SESSION.headers.update({"User-Agent": "FANDOGH-ULTIMATE-AI/2.0"})
TOOBIT_KLINES_URL = "https://api.toobit.com/quote/v1/klines"
TOOBIT_CONTRACT_TICKER_24HR_URL = (
    "https://api.toobit.com/quote/v1/contract/ticker/24hr"
)
TOOBIT_EXCHANGE_INFO_URL = "https://api.toobit.com/api/v1/exchangeInfo"

MARKET_SYMBOLS = {
    "BTC/USD": {"symbol": "BTCUSDT", "source": "TOOBIT_SPOT"},
    "XAU/USD": {"symbol": "XAU-SWAP-USDT", "source": "TOOBIT_PERPETUAL"},
}

_EXCHANGE_INFO_CACHE = {
    "expires_at": 0.0,
    "payload": None,
}


def fetch_exchange_info(force_refresh=False):
    """Fetch and briefly cache Toobit's public symbol trading rules."""
    now = time.monotonic()
    cached = _EXCHANGE_INFO_CACHE.get("payload")

    if (
        not force_refresh
        and isinstance(cached, dict)
        and now < _EXCHANGE_INFO_CACHE.get("expires_at", 0.0)
    ):
        return cached

    response = SESSION.get(
        TOOBIT_EXCHANGE_INFO_URL,
        timeout=TIMEOUT,
    )
    response.raise_for_status()
    payload = response.json()

    if not isinstance(payload, dict):
        raise ValueError("Invalid Toobit exchange information response")

    if not isinstance(payload.get("symbols"), list):
        raise ValueError("Toobit exchange information has no spot symbols list")

    if not isinstance(payload.get("contracts"), list):
        raise ValueError("Toobit exchange information has no contracts list")

    _EXCHANGE_INFO_CACHE["payload"] = payload
    _EXCHANGE_INFO_CACHE["expires_at"] = now + EXCHANGE_INFO_CACHE_SECONDS
    return payload


def fetch_market_rules(market, force_refresh=False):
    """Return validated current price and quantity rules for one market."""
    if market not in MARKET_SYMBOLS:
        raise ValueError(f"Unsupported market: {market}")
    exchange_info = fetch_exchange_info(force_refresh=force_refresh)
    rules = parse_market_rules(
        exchange_info,
        market,
        MARKET_SYMBOLS[market],
    )
    logger.info(
        "%s exchange rules loaded: symbol=%s type=%s tick=%s step=%s multiplier=%s",
        market,
        rules["symbol"],
        rules["instrument_type"],
        rules["tick_size"],
        rules["step_size"],
        rules["contract_multiplier"],
    )
    return rules


def fetch_market_tick_size(market, force_refresh=False):
    """Return the live PRICE_FILTER tickSize for the configured market symbol.

    Spot symbols are read from exchangeInfo.symbols; perpetual contracts are
    read from exchangeInfo.contracts. Missing, ambiguous, inactive, or malformed
    metadata is rejected rather than replaced with a guessed precision.
    """
    if market not in MARKET_SYMBOLS:
        raise ValueError(f"Unsupported market: {market}")

    config = MARKET_SYMBOLS[market]
    symbol = config["symbol"]
    source = config["source"]
    collection_name = "symbols" if source == "TOOBIT_SPOT" else "contracts"

    exchange_info = fetch_exchange_info(force_refresh=force_refresh)
    instruments = exchange_info.get(collection_name)

    if not isinstance(instruments, list):
        raise ValueError(
            f"Toobit {collection_name} metadata is unavailable for {market}"
        )

    matches = [
        item for item in instruments
        if isinstance(item, dict) and item.get("symbol") == symbol
    ]

    if len(matches) != 1:
        raise ValueError(
            f"Toobit symbol metadata missing or ambiguous: {symbol}"
        )

    instrument = matches[0]
    status = instrument.get("status")
    if status != "TRADING":
        raise ValueError(
            f"Toobit symbol is not active: {symbol} (status={status!r})"
        )

    filters = instrument.get("filters")
    if not isinstance(filters, list):
        raise ValueError(f"Toobit price filters missing for {symbol}")

    price_filters = [
        item for item in filters
        if isinstance(item, dict)
        and item.get("filterType") == "PRICE_FILTER"
    ]

    if len(price_filters) != 1:
        raise ValueError(
            f"Toobit PRICE_FILTER missing or ambiguous for {symbol}"
        )

    try:
        tick_size = float(price_filters[0].get("tickSize"))
    except (TypeError, ValueError, OverflowError) as error:
        raise ValueError(
            f"Invalid Toobit tickSize for {symbol}"
        ) from error

    if not np.isfinite(tick_size) or tick_size <= 0:
        raise ValueError(f"Invalid Toobit tickSize for {symbol}")

    logger.info(
        "%s price increment loaded from Toobit: symbol=%s tick_size=%s",
        market,
        symbol,
        tick_size,
    )
    return tick_size


def _extract_rows(response_data):
    if isinstance(response_data, list):
        return response_data
    if isinstance(response_data, dict):
        for key in ("data", "list", "result", "rows"):
            value = response_data.get(key)
            if isinstance(value, list):
                return value
    raise ValueError("Invalid Toobit kline response")


def _normalize_candle_rows(rows, market):
    normalized = []

    for row in rows:
        try:
            if isinstance(row, (list, tuple)):
                if len(row) < 6:
                    continue

                timestamp, open_price, high_price, low_price, close_price, volume = row[:6]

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

            timestamp_float = float(timestamp)

            if not np.isfinite(timestamp_float):
                continue

            timestamp = int(timestamp_float)

            if timestamp < 100_000_000_000:
                timestamp *= 1000

            values = [
                float(open_price),
                float(high_price),
                float(low_price),
                float(close_price),
                float(volume),
            ]

            if not all(np.isfinite(value) for value in values):
                continue

            normalized.append({
                "time": timestamp,
                "open": values[0],
                "high": values[1],
                "low": values[2],
                "close": values[3],
                "volume": values[4],
            })

        except (TypeError, ValueError, OverflowError):
            continue

    if not normalized:
        raise ValueError(f"{market}: no parseable Toobit candles")

    return pd.DataFrame(normalized)


def validate_data(df, market, interval, now_ms=None):
    """Validate OHLCV, completed candles, finite values, freshness and continuity."""

    if interval not in INTERVALS:
        raise ValueError(f"Unsupported interval: {interval}")

    if not isinstance(df, pd.DataFrame):
        raise ValueError("Invalid candle dataframe")

    interval_ms = INTERVALS[interval]
    minimum = TIMEFRAME_MIN_CANDLES[interval]

    required = ["time", "open", "high", "low", "close", "volume"]

    df = df.copy()

    for column in required:
        if column not in df.columns:
            raise ValueError(f"{market}: missing {column}")

        df[column] = pd.to_numeric(df[column], errors="coerce")

    numeric_values = df[required].to_numpy(dtype="float64")

    if np.isinf(numeric_values).any():
        raise ValueError(f"{market}: non-finite candle values")

    df = df.dropna(subset=required).copy()

    if df.empty:
        raise ValueError(f"{market}: no valid candles")

    if not np.isfinite(df[required].to_numpy(dtype="float64")).all():
        raise ValueError(f"{market}: non-finite candle values")

    if (df["time"] <= 0).any():
        raise ValueError(f"{market}: invalid candle timestamp")

    df = (
        df.sort_values("time")
        .drop_duplicates("time", keep="last")
        .reset_index(drop=True)
    )

    current_ms = int(time.time() * 1000) if now_ms is None else int(now_ms)

    if current_ms <= 0:
        raise ValueError(f"{market}: invalid current timestamp")

    # Discard the currently-forming candle.
    df = (
        df[df["time"] + interval_ms <= current_ms]
        .copy()
        .reset_index(drop=True)
    )

    if len(df) < minimum:
        raise ValueError(
            f"{market} {interval}: insufficient completed candles "
            f"{len(df)} (need {minimum})"
        )

    invalid = (
        (df["open"] <= 0)
        | (df["high"] <= 0)
        | (df["low"] <= 0)
        | (df["close"] <= 0)
        | (df["volume"] < 0)
        | (df["high"] < df["low"])
        | (df["high"] < df[["open", "close"]].max(axis=1))
        | (df["low"] > df[["open", "close"]].min(axis=1))
    )

    if invalid.any():
        raise ValueError(f"{market}: invalid OHLCV data")

    df["time"] = df["time"].astype("int64")

    recent = df.tail(GAP_CHECK_CANDLES)
    differences = recent["time"].diff().dropna()

    if not differences.empty and (
        differences > interval_ms * MAX_GAP_INTERVALS
    ).any():
        largest_gap = int(differences.max())
        raise ValueError(
            f"{market} {interval}: gap in recent candles "
            f"({largest_gap / 60000:.1f} minutes)"
        )

    last_open_ms = int(df["time"].iloc[-1])
    last_close_ms = last_open_ms + interval_ms
    age_minutes = (current_ms - last_close_ms) / 60000.0

    if age_minutes < -0.01:
        raise ValueError(f"{market}: future candle timestamp")

    max_age = TIMEFRAME_MAX_AGE_MINUTES[interval]

    if age_minutes > max_age:
        raise ValueError(
            f"{market}: stale {interval} data "
            f"({age_minutes:.1f} minutes; maximum {max_age:.1f})"
        )

    return df


def fetch_live_contract_price(market, now_ms=None):
    """
    Fetch the latest traded price for a Toobit perpetual contract.
    The ticker timestamp is validated; stale or malformed quotes are rejected.
    """
    if market != "XAU/USD":
        raise ValueError(f"Live contract ticker is not configured for {market}")

    symbol = MARKET_SYMBOLS[market]["symbol"]

    response = SESSION.get(
        TOOBIT_CONTRACT_TICKER_24HR_URL,
        params={"symbol": symbol},
        timeout=TIMEOUT,
    )
    response.raise_for_status()
    payload = response.json()

    if isinstance(payload, list):
        matches = [
            item for item in payload
            if isinstance(item, dict) and item.get("s") == symbol
        ]
        if len(matches) != 1:
            raise ValueError("Toobit live ticker symbol missing or ambiguous")
        ticker = matches[0]
    elif isinstance(payload, dict):
        ticker = payload
    else:
        raise ValueError("Invalid Toobit live ticker response")

    if ticker.get("s") != symbol:
        raise ValueError("Toobit live ticker symbol mismatch")

    price = float(ticker.get("c"))
    timestamp = int(float(ticker.get("t")))

    if not np.isfinite(price) or price <= 0:
        raise ValueError("Invalid Toobit live ticker price")

    if timestamp <= 0:
        raise ValueError("Invalid Toobit live ticker timestamp")

    current_ms = int(time.time() * 1000) if now_ms is None else int(now_ms)
    age_seconds = (current_ms - timestamp) / 1000.0

    if age_seconds < -5.0:
        raise ValueError("Toobit live ticker timestamp is in the future")

    if age_seconds > MAX_LIVE_PRICE_AGE_SECONDS:
        raise ValueError(
            f"Toobit live ticker is stale ({age_seconds:.1f} seconds)"
        )

    return {
        "price": price,
        "time": timestamp,
        "age_seconds": max(0.0, age_seconds),
        "source": "TOOBIT_PERPETUAL_LIVE_TICKER",
        "symbol": symbol,
    }


def fetch_toobit(market, interval=MAIN_INTERVAL, limit=500):
    if market not in MARKET_SYMBOLS:
        raise ValueError(f"Unsupported market: {market}")

    if interval not in INTERVALS:
        raise ValueError(f"Unsupported interval: {interval}")

    config = MARKET_SYMBOLS[market]

    response = SESSION.get(
        TOOBIT_KLINES_URL,
        params={
            "symbol": config["symbol"],
            "interval": interval,
            "limit": limit,
        },
        timeout=TIMEOUT,
    )

    response.raise_for_status()
    rows = _extract_rows(response.json())

    result = validate_data(
        _normalize_candle_rows(rows, market),
        market,
        interval,
    )

    logger.info(
        "%s received %s valid closed %s candles from Toobit (%s)",
        market,
        len(result),
        interval,
        config["symbol"],
    )

    return result




def _get_historical_page(params, retries=4):
    """Retry transient historical-data failures with bounded backoff."""
    for attempt in range(retries):
        try:
            response = SESSION.get(
                TOOBIT_KLINES_URL,
                params=params,
                timeout=TIMEOUT,
            )
        except requests.RequestException:
            if attempt + 1 >= retries:
                raise
            time.sleep(min(2 ** attempt, 8))
            continue

        status = int(getattr(response, "status_code", 200))
        if status == 429 or 500 <= status < 600:
            if attempt + 1 >= retries:
                response.raise_for_status()

            delay = min(2 ** attempt, 8)
            headers = getattr(response, "headers", {}) or {}
            if status == 429:
                reset = headers.get("X-Api-Limit-Reset-Timestamp")
                retry_after = headers.get("Retry-After")
                try:
                    if reset is not None:
                        reset_value = float(reset)
                        if reset_value > 10_000_000_000:
                            reset_value /= 1000.0
                        delay = max(1.0, reset_value - time.time())
                    elif retry_after is not None:
                        delay = max(1.0, float(retry_after))
                except (TypeError, ValueError, OverflowError):
                    delay = min(2 ** attempt, 8)
                delay = min(delay, 60.0)
            time.sleep(delay)
            continue

        response.raise_for_status()
        return response

    raise RuntimeError("Historical market data request exhausted retries")

def fetch_historical_toobit(
    market,
    interval,
    start_time_ms,
    end_time_ms,
    limit=1000,
    max_pages=1000,
):
    """Fetch complete historical OHLCV candles using startTime/endTime paging.

    Unlike live fetch_toobit(), historical data is not rejected for being old.
    Candle structure and completion boundaries are still validated strictly.
    """
    if market not in MARKET_SYMBOLS:
        raise ValueError(f"Unsupported market: {market}")
    if interval not in INTERVALS:
        raise ValueError(f"Unsupported interval: {interval}")

    for name, value in (
        ("start_time_ms", start_time_ms),
        ("end_time_ms", end_time_ms),
        ("limit", limit),
        ("max_pages", max_pages),
    ):
        if isinstance(value, bool) or not isinstance(value, int):
            raise ValueError(f"{name} must be an integer")

    if start_time_ms <= 0 or end_time_ms <= start_time_ms:
        raise ValueError("Invalid historical time range")
    if not 1 <= limit <= 1000:
        raise ValueError("Historical page limit must be between 1 and 1000")
    if max_pages < 1:
        raise ValueError("max_pages must be positive")

    config = MARKET_SYMBOLS[market]
    interval_ms = INTERVALS[interval]
    cursor = start_time_ms
    pages = 0
    collected = []

    while cursor < end_time_ms:
        pages += 1
        if pages > max_pages:
            raise RuntimeError("Historical download exceeded max_pages")

        response = _get_historical_page({
            "symbol": config["symbol"],
            "interval": interval,
            "startTime": cursor,
            "endTime": end_time_ms,
            "limit": limit,
        })
        rows = _extract_rows(response.json())
        if not rows:
            break

        page = _normalize_candle_rows(rows, market)
        page = page[
            (page["time"] >= cursor)
            & (page["time"] <= end_time_ms)
        ].copy()
        if page.empty:
            break

        page = page.sort_values("time").drop_duplicates(
            "time", keep="last"
        )
        last_time = int(page["time"].max())
        collected.append(page)

        if len(rows) < limit:
            break

        next_cursor = last_time + interval_ms
        if next_cursor <= cursor:
            raise RuntimeError("Historical pagination did not advance")
        cursor = next_cursor

    if not collected:
        raise ValueError(f"{market} {interval}: no historical candles returned")

    result = (
        pd.concat(collected, ignore_index=True)
        .sort_values("time")
        .drop_duplicates("time", keep="last")
        .reset_index(drop=True)
    )

    required = ["time", "open", "high", "low", "close", "volume"]
    for column in required:
        result[column] = pd.to_numeric(result[column], errors="coerce")
    if result[required].isna().any().any():
        raise ValueError("Historical candles contain missing values")
    if not np.isfinite(result[required].to_numpy(dtype="float64")).all():
        raise ValueError("Historical candles contain non-finite values")
    if (result["time"] <= 0).any() or (result["volume"] < 0).any():
        raise ValueError("Historical candles contain invalid time or volume")
    if (result[["open", "high", "low", "close"]] <= 0).any().any():
        raise ValueError("Historical candle prices must be positive")
    invalid = (
        (result["high"] < result["low"])
        | (result["high"] < result[["open", "close"]].max(axis=1))
        | (result["low"] > result[["open", "close"]].min(axis=1))
    )
    if invalid.any():
        raise ValueError("Historical OHLC structure is invalid")

    # The requested end is a cutoff, not permission to use a still-forming bar.
    result = result[
        result["time"] + interval_ms <= end_time_ms
    ].copy().reset_index(drop=True)
    if result.empty:
        raise ValueError("No completed historical candles in requested range")

    result["time"] = result["time"].astype("int64")
    logger.info(
        "%s downloaded %s completed historical %s candles from Toobit in %s pages",
        market, len(result), interval, pages,
    )
    return result

def fetch_btc(interval=MAIN_INTERVAL, limit=500):
    return fetch_toobit("BTC/USD", interval=interval, limit=limit)


def fetch_gold(interval=MAIN_INTERVAL, limit=500):
    return fetch_toobit("XAU/USD", interval=interval, limit=limit)


def fetch_interval(market, interval, limit=500):
    return fetch_toobit(market, interval=interval, limit=limit)


def fetch_timeframes(market, main_candles):
    result = {
        MAIN_INTERVAL: main_candles.to_dict("records")
    }

    for interval in ("5m", "15m", "4h", "1d"):
        try:
            candles = fetch_interval(market, interval, limit=500)
            result[interval] = candles.to_dict("records")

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
                (now_ms - last_close_time) / 60000.0,
            )

            if age_minutes > TIMEFRAME_MAX_AGE_MINUTES[MAIN_INTERVAL]:
                raise ValueError(
                    f"{market}: main 1h candle is stale "
                    f"({age_minutes:.1f} minutes)"
                )

            # A signal is not allowed unless the current exchange tick size
            # for this exact spot/contract symbol is available and valid.
            trading_rules = fetch_market_rules(market)
            tick_size = float(trading_rules["tick_size"])

            timeframe_data = fetch_timeframes(market, candles)
            config = MARKET_SYMBOLS[market]

            results[market] = {
                "status": "OK",
                "candles": candles,
                "price": float(candles["close"].iloc[-1]),
                "age_minutes": age_minutes,
                "main_interval": MAIN_INTERVAL,
                "timeframes": timeframe_data,
                "data_source": config["source"],
                "source_symbol": config["symbol"],
                "tick_size": tick_size,
                "tick_size_source": "TOOBIT_EXCHANGE_INFO_PRICE_FILTER",
                "trading_rules": trading_rules,
            }

            # Live ticker is supplemental display data. Its failure must not
            # invalidate the closed-candle analysis or silently reuse an old quote.
            if market == "XAU/USD":
                try:
                    live = fetch_live_contract_price(market)
                    results[market].update({
                        "live_price": live["price"],
                        "live_price_time": live["time"],
                        "live_price_age_seconds": live["age_seconds"],
                        "live_price_source": live["source"],
                        "live_price_symbol": live["symbol"],
                    })
                except Exception as live_error:
                    results[market].update({
                        "live_price": None,
                        "live_price_time": None,
                        "live_price_age_seconds": None,
                        "live_price_source": None,
                        "live_price_error": str(live_error),
                    })
                    logger.warning(
                        "%s live price unavailable: %s",
                        market,
                        live_error,
                    )

            logger.info(
                "%s 1h main data received: %s candles; "
                "source=%s; symbol=%s; tick_size=%s; age=%.2f minutes",
                market,
                len(candles),
                config["source"],
                config["symbol"],
                tick_size,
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
