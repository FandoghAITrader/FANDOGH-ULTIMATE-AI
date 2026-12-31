import csv
import logging
import time
from pathlib import Path
import requests
import pandas as pd
import numpy as np

from position_sizing import parse_market_rules

logger = logging.getLogger("FANDOGH_MARKET_DATA")

# Historical PAPER settlement marks are sourced only from exact Toobit perpetual mark candles.

TIMEOUT = 25
MAX_DATA_AGE_MINUTES = 80
MAX_LIVE_PRICE_AGE_SECONDS = 120.0
MAIN_INTERVAL = "15m"
EXCHANGE_INFO_CACHE_SECONDS = 300.0

INTERVALS = {
    "1m": 60_000,
    "5m": 300_000,
    "15m": 900_000,
    "1h": 3_600_000,
    "4h": 14_400_000,
    "1d": 86_400_000,
}
TIMEFRAME_MIN_CANDLES = {"1m": 120, "5m": 60, "15m": 250, "1h": 60, "4h": 60, "1d": 60}
# Daily context uses EMA20/EMA50 only. 150 closed candles provide a stable
# warm-up while avoiding a 500-day request for newer contracts such as XAU.
TIMEFRAME_FETCH_LIMITS = {"1m": 1000, "1d": 150}

TIMEFRAME_MAX_AGE_MINUTES = {
    "1m": 3.0,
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
TOOBIT_MARK_PRICE_URL = "https://api.toobit.com/quote/v1/markPrice"
TOOBIT_CONTRACT_BOOK_TICKER_URL = "https://api.toobit.com/quote/v1/contract/ticker/bookTicker"
TOOBIT_CONTRACT_DEPTH_URL = "https://api.toobit.com/quote/v1/depth"
# Toobit documents depth level quantities but does not define their unit for this endpoint.
ORDER_BOOK_DEPTH_QUANTITY_UNIT = "UNVERIFIED_BY_PUBLIC_SPEC"
TOOBIT_FUNDING_RATE_URL = "https://api.toobit.com/api/v1/futures/fundingRate"
TOOBIT_EXCHANGE_INFO_URL = "https://api.toobit.com/api/v1/exchangeInfo"

MARKET_SYMBOLS = {
    "BTC/USD": {"symbol": "BTC-SWAP-USDT", "source": "TOOBIT_PERPETUAL"},
    "XAU/USD": {"symbol": "XAU-SWAP-USDT", "source": "TOOBIT_PERPETUAL"},
}

_EXCHANGE_INFO_CACHE = {
    "expires_at": 0.0,
    "payload": None,
}


EXPECTED_PERPETUAL_SYMBOLS = {
    "BTC/USD": "BTC-SWAP-USDT",
    "XAU/USD": "XAU-SWAP-USDT",
}


def require_perpetual_market_config(market):
    """Fail closed unless the configured feed is the exact approved Toobit contract."""
    expected_symbol = EXPECTED_PERPETUAL_SYMBOLS.get(market)
    config = MARKET_SYMBOLS.get(market)
    if expected_symbol is None or not isinstance(config, dict):
        raise ValueError(f"Unsupported perpetual market: {market}")
    if (
        config.get("source") != "TOOBIT_PERPETUAL"
        or config.get("symbol") != expected_symbol
        or not expected_symbol.endswith("-SWAP-USDT")
    ):
        raise ValueError(
            f"{market}: only the exact approved Toobit USDT perpetual symbol "
            f"{expected_symbol} is allowed"
        )
    return config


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

    # Exchange rules are required for safe paper sizing. Retry transient
    # network and rate-limit failures instead of dropping the whole market scan.
    response = _get_historical_page(
        {},
        url=TOOBIT_EXCHANGE_INFO_URL,
    )
    payload = response.json()

    if not isinstance(payload, dict):
        raise ValueError("Invalid Toobit exchange information response")

    if not isinstance(payload.get("contracts"), list):
        raise ValueError("Toobit exchange information has no contracts list")

    _EXCHANGE_INFO_CACHE["payload"] = payload
    _EXCHANGE_INFO_CACHE["expires_at"] = now + EXCHANGE_INFO_CACHE_SECONDS
    return payload


def fetch_market_rules(market, force_refresh=False):
    """Return validated current price and quantity rules for one market."""
    require_perpetual_market_config(market)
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

    Only the configured Toobit USDT perpetual contract is accepted. Missing,
    ambiguous, inactive, or malformed metadata is rejected.
    """
    require_perpetual_market_config(market)
    if market not in MARKET_SYMBOLS:
        raise ValueError(f"Unsupported market: {market}")

    config = MARKET_SYMBOLS[market]
    symbol = config["symbol"]
    if config.get("source") != "TOOBIT_PERPETUAL":
        raise ValueError(f"{market}: only Toobit USDT perpetual contracts are supported")
    collection_name = "contracts"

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
                    raise ValueError("candle row has fewer than six fields")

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
                    raise ValueError("candle row has no timestamp")
            else:
                raise ValueError("candle row has an unsupported shape")

            timestamp_float = float(timestamp)

            if not np.isfinite(timestamp_float) or timestamp_float <= 0:
                raise ValueError("candle row has an invalid timestamp")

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
                raise ValueError("candle row contains non-finite OHLCV values")

            if (
                any(value <= 0 for value in values[:4])
                or values[4] < 0
                or values[2] > values[1]
                or values[1] < max(values[0], values[3])
                or values[2] > min(values[0], values[3])
            ):
                raise ValueError("candle row contains invalid OHLCV structure")

            normalized.append({
                "time": timestamp,
                "open": values[0],
                "high": values[1],
                "low": values[2],
                "close": values[3],
                "volume": values[4],
            })

        except (TypeError, ValueError, OverflowError) as error:
            raise ValueError(
                f"{market}: malformed Toobit candle row {len(normalized)}"
            ) from error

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

    if df[required].isna().any().any():
        raise ValueError(f"{market}: missing candle values")

    df = df.copy()

    if df.empty:
        raise ValueError(f"{market}: no valid candles")

    if not np.isfinite(df[required].to_numpy(dtype="float64")).all():
        raise ValueError(f"{market}: non-finite candle values")

    if (df["time"] <= 0).any():
        raise ValueError(f"{market}: invalid candle timestamp")

    # Overlapping exchange pages may repeat an identical candle. That is safe
    # to collapse, but conflicting OHLCV for the same timestamp is ambiguous
    # market data and must never be resolved by silently choosing one row.
    duplicated = df[df.duplicated("time", keep=False)]
    if not duplicated.empty:
        for timestamp, group in duplicated.groupby("time", sort=False):
            values = group[["open", "high", "low", "close", "volume"]].to_numpy(dtype="float64")
            if not np.all(values == values[0]):
                raise ValueError(
                    f"{market}: conflicting duplicate candle timestamp {int(timestamp)}"
                )

    df = (
        df.sort_values("time")
        .drop_duplicates("time", keep="first")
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
    require_perpetual_market_config(market)
    if market not in MARKET_SYMBOLS or MARKET_SYMBOLS[market]["source"] != "TOOBIT_PERPETUAL":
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




def fetch_live_mark_price(market, now_ms=None):
    """Fetch and freshness-check the current Toobit USDT-M perpetual mark price."""
    require_perpetual_market_config(market)
    if market not in MARKET_SYMBOLS or MARKET_SYMBOLS[market]["source"] != "TOOBIT_PERPETUAL":
        raise ValueError(f"Mark price is not configured for {market}")

    symbol = MARKET_SYMBOLS[market]["symbol"]
    response = _get_historical_page(
        {"symbol": symbol},
        url=TOOBIT_MARK_PRICE_URL,
    )
    payload = response.json()
    if not isinstance(payload, dict) or payload.get("symbolId") != symbol:
        raise ValueError("Toobit mark-price symbol missing or mismatched")

    try:
        price = float(payload.get("price"))
        timestamp = int(float(payload.get("time")))
    except (TypeError, ValueError, OverflowError) as error:
        raise ValueError("Malformed Toobit mark-price response") from error

    if not np.isfinite(price) or price <= 0 or timestamp <= 0:
        raise ValueError("Invalid Toobit mark price or timestamp")

    current_ms = int(time.time() * 1000) if now_ms is None else int(now_ms)
    age_seconds = (current_ms - timestamp) / 1000.0
    if age_seconds < -5.0:
        raise ValueError("Toobit mark-price timestamp is in the future")
    if age_seconds > MAX_LIVE_PRICE_AGE_SECONDS:
        raise ValueError(
            f"Toobit mark price is stale ({age_seconds:.1f} seconds)"
        )

    return {
        "price": price,
        "time": timestamp,
        "age_seconds": max(0.0, age_seconds),
        "source": "TOOBIT_PERPETUAL_MARK_PRICE",
        "symbol": symbol,
    }




def fetch_live_order_book_depth(market, now_ms=None, limit=20):
    """Fetch a fresh USDT-M perpetual book; imbalance is dimensionless, depth units are not."""
    require_perpetual_market_config(market)
    if market not in MARKET_SYMBOLS or MARKET_SYMBOLS[market]["source"] != "TOOBIT_PERPETUAL":
        raise ValueError(f"Order-book depth is not configured for {market}")
    if isinstance(limit, bool) or limit not in (5, 10, 20, 50, 100):
        raise ValueError("Unsupported Toobit order-book depth limit")
    symbol = MARKET_SYMBOLS[market]["symbol"]
    response = _get_historical_page({"symbol": symbol, "limit": limit}, url=TOOBIT_CONTRACT_DEPTH_URL)
    payload = response.json()
    if not isinstance(payload, dict):
        raise ValueError("Invalid Toobit perpetual depth response")
    try:
        timestamp = int(float(payload.get("t")))
    except (TypeError, ValueError, OverflowError) as error:
        raise ValueError("Malformed Toobit depth timestamp") from error

    def parse_levels(raw, side):
        if not isinstance(raw, list):
            raise ValueError(f"Invalid Toobit {side} depth levels")
        levels = []
        for level in raw:
            if not isinstance(level, (list, tuple)) or len(level) < 2:
                raise ValueError(f"Malformed Toobit {side} depth level")
            try:
                price, quantity = float(level[0]), float(level[1])
            except (TypeError, ValueError, OverflowError) as error:
                raise ValueError(f"Malformed Toobit {side} depth values") from error
            if not np.isfinite(price) or not np.isfinite(quantity) or price <= 0 or quantity <= 0:
                raise ValueError(f"Invalid Toobit {side} depth values")
            levels.append((price, quantity))
        return levels

    bids, asks = parse_levels(payload.get("b"), "bid"), parse_levels(payload.get("a"), "ask")
    if len(bids) < 5 or len(asks) < 5:
        raise ValueError("Insufficient Toobit depth levels; at least five per side required")
    if any(bids[i][0] < bids[i + 1][0] for i in range(len(bids) - 1)):
        raise ValueError("Toobit bid depth is not sorted high-to-low")
    if any(asks[i][0] > asks[i + 1][0] for i in range(len(asks) - 1)):
        raise ValueError("Toobit ask depth is not sorted low-to-high")
    if bids[0][0] >= asks[0][0]:
        raise ValueError("Invalid or crossed Toobit depth book")

    current_ms = int(time.time() * 1000) if now_ms is None else int(now_ms)
    age_seconds = (current_ms - timestamp) / 1000.0
    if age_seconds < -5.0:
        raise ValueError("Toobit depth timestamp is in the future")
    if age_seconds > MAX_LIVE_PRICE_AGE_SECONDS:
        raise ValueError(f"Toobit depth snapshot is stale ({age_seconds:.1f} seconds)")

    def summarize_depth(count):
        if len(bids) < count or len(asks) < count:
            return None, None, None
        bid_quantity = sum(qty for _, qty in bids[:count])
        ask_quantity = sum(qty for _, qty in asks[:count])
        total = bid_quantity + ask_quantity
        if not np.isfinite(total) or total <= 0:
            raise ValueError("Invalid Toobit cumulative depth quantity")
        return bid_quantity, ask_quantity, (bid_quantity - ask_quantity) / total

    bid5, ask5, imbalance5 = summarize_depth(5)
    bid20, ask20, imbalance20 = summarize_depth(20)
    return {
        "bid_quantity_5": bid5, "ask_quantity_5": ask5, "imbalance_5": imbalance5,
        "bid_quantity_20": bid20, "ask_quantity_20": ask20, "imbalance_20": imbalance20,
        "levels_received": min(len(bids), len(asks)), "time": timestamp,
        "age_seconds": max(0.0, age_seconds),
        "source": "TOOBIT_USDT_PERPETUAL_ORDER_BOOK_DEPTH", "symbol": symbol,
        # Bid/ask ratios are dimensionless when both sides share the same feed.
        # Absolute depth-to-notional impact remains disabled until Toobit
        # explicitly documents this endpoint's quantity unit.
        "depth_quantity_unit": ORDER_BOOK_DEPTH_QUANTITY_UNIT,
        "depth_quantity_unit_verified": False,
        "depth_impact_eligible": False,
    }


def fetch_live_best_bid_ask(market, now_ms=None):
    """Fetch a fresh Toobit perpetual top-of-book quote and calculate spread."""
    require_perpetual_market_config(market)
    if market not in MARKET_SYMBOLS or MARKET_SYMBOLS[market]["source"] != "TOOBIT_PERPETUAL":
        raise ValueError(f"Order-book quote is not configured for {market}")

    symbol = MARKET_SYMBOLS[market]["symbol"]
    response = _get_historical_page(
        {"symbol": symbol},
        url=TOOBIT_CONTRACT_BOOK_TICKER_URL,
    )
    payload = response.json()
    if not isinstance(payload, list):
        raise ValueError("Invalid Toobit contract book-ticker response")

    matches = [
        item for item in payload
        if isinstance(item, dict) and item.get("s") == symbol
    ]
    if len(matches) != 1:
        raise ValueError("Toobit order-book symbol missing or ambiguous")

    row = matches[0]
    try:
        bid = float(row.get("b"))
        ask = float(row.get("a"))
        bid_quantity = float(row.get("bq"))
        ask_quantity = float(row.get("aq"))
        timestamp = int(float(row.get("t")))
    except (TypeError, ValueError, OverflowError) as error:
        raise ValueError("Malformed Toobit best bid/ask response") from error

    if (
        not all(np.isfinite(value) for value in (bid, ask, bid_quantity, ask_quantity))
        or bid <= 0 or ask <= 0 or bid >= ask
        or bid_quantity <= 0 or ask_quantity <= 0 or timestamp <= 0
    ):
        raise ValueError("Invalid Toobit best bid/ask values")

    current_ms = int(time.time() * 1000) if now_ms is None else int(now_ms)
    age_seconds = (current_ms - timestamp) / 1000.0
    if age_seconds < -5.0:
        raise ValueError("Toobit order-book timestamp is in the future")
    if age_seconds > MAX_LIVE_PRICE_AGE_SECONDS:
        raise ValueError(f"Toobit order-book quote is stale ({age_seconds:.1f} seconds)")

    mid = (bid + ask) / 2.0
    spread_bps = ((ask - bid) / mid) * 10_000.0
    if not np.isfinite(spread_bps) or spread_bps <= 0:
        raise ValueError("Invalid Toobit order-book spread")

    return {
        "best_bid": bid,
        "best_ask": ask,
        "best_bid_quantity": bid_quantity,
        "best_ask_quantity": ask_quantity,
        "mid_price": mid,
        "spread_bps": spread_bps,
        "time": timestamp,
        "age_seconds": max(0.0, age_seconds),
        "source": "TOOBIT_PERPETUAL_BEST_BID_ASK",
        "symbol": symbol,
    }


def fetch_current_funding_rate(market, now_ms=None):
    """Fetch the current funding quote and validate its next settlement window."""
    require_perpetual_market_config(market)
    if market not in MARKET_SYMBOLS or MARKET_SYMBOLS[market]["source"] != "TOOBIT_PERPETUAL":
        raise ValueError(f"Funding rate is not configured for {market}")

    symbol = MARKET_SYMBOLS[market]["symbol"]
    response = _get_historical_page(
        {"symbol": symbol},
        url=TOOBIT_FUNDING_RATE_URL,
    )
    payload = response.json()
    if not isinstance(payload, list):
        raise ValueError("Invalid Toobit current funding response")

    matches = [
        item for item in payload
        if isinstance(item, dict) and item.get("symbol") == symbol
    ]
    if len(matches) != 1:
        raise ValueError("Toobit current funding symbol missing or ambiguous")

    row = matches[0]
    try:
        rate = float(row.get("rate"))
        next_funding_time = int(float(row.get("nextFundingTime")))
        period_ms = _funding_period_to_ms(row.get("period"))
        cap = float(row.get("fundingRateCap"))
        floor = float(row.get("fundingRateFloor"))
    except (TypeError, ValueError, OverflowError) as error:
        raise ValueError("Malformed Toobit current funding response") from error

    if (
        not np.isfinite(rate) or not np.isfinite(cap) or not np.isfinite(floor)
        or period_ms is None or next_funding_time <= 0
        or floor > cap or rate < floor - 1e-12 or rate > cap + 1e-12
    ):
        raise ValueError("Invalid Toobit current funding values")

    current_ms = int(time.time() * 1000) if now_ms is None else int(now_ms)
    until_settlement = next_funding_time - current_ms
    if until_settlement <= 0:
        raise ValueError("Toobit next funding settlement is not in the future")
    if until_settlement > period_ms + 60_000:
        raise ValueError("Toobit next funding settlement is outside its period")

    return {
        "rate": rate,
        "period": str(row.get("period")),
        "period_ms": period_ms,
        "next_funding_time": next_funding_time,
        "funding_rate_cap": cap,
        "funding_rate_floor": floor,
        "retrieved_at": current_ms,
        "source": "TOOBIT_CURRENT_PERPETUAL_FUNDING_RATE",
        "symbol": symbol,
    }


def _funding_period_to_ms(value):
    """Parse documented settlement periods such as 1H, 4H, or 8H."""
    text = str(value or "").strip().upper()
    if len(text) < 2:
        return None
    unit = text[-1]
    try:
        amount = int(text[:-1])
    except (TypeError, ValueError, OverflowError):
        return None
    if amount <= 0:
        return None
    if unit == "H":
        return amount * 3_600_000
    if unit == "D":
        return amount * 86_400_000
    return None


def fetch_historical_funding_rates(market, start_time_ms, end_time_ms, limit=1000, max_pages=1000):
    """Fetch settled Toobit USDT-M funding records using the documented ID cursor."""
    require_perpetual_market_config(market)
    if market not in MARKET_SYMBOLS:
        raise ValueError(f"Unsupported market: {market}")
    if MARKET_SYMBOLS[market]["source"] != "TOOBIT_PERPETUAL":
        raise ValueError("Funding history is only available for configured perpetual markets")
    if any(isinstance(v, bool) or not isinstance(v, int) or v <= 0 for v in (start_time_ms, end_time_ms)):
        raise ValueError("Funding history timestamps must be positive integers")
    if end_time_ms <= start_time_ms:
        raise ValueError("Funding history end must be after start")
    if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 1000:
        raise ValueError("Funding history limit must be between 1 and 1000")
    if isinstance(max_pages, bool) or not isinstance(max_pages, int) or max_pages < 1:
        raise ValueError("max_pages must be positive")

    url = "https://api.toobit.com/api/v1/futures/historyFundingRate"
    symbol = MARKET_SYMBOLS[market]["symbol"]
    cursor = None
    seen_ids = set()
    records = []
    reached_start = False
    newest_settle_time = None
    newest_period_ms = None

    for _ in range(max_pages):
        params = {"symbol": symbol, "limit": limit}
        if cursor is not None:
            params["fromId"] = cursor
        response = _get_historical_page(params, url=url)
        rows = _extract_rows(response.json())
        if not rows:
            break

        page_ids = []
        for row in rows:
            if not isinstance(row, dict):
                raise ValueError("Invalid Toobit funding history row")
            try:
                record_id = int(row["id"])
                settle_time = int(row["settleTime"])
                rate = float(row["settleRate"])
                funding_type = int(row.get("fundingType", 0))
            except (KeyError, TypeError, ValueError, OverflowError) as error:
                raise ValueError("Malformed Toobit funding history record") from error
            if (
                record_id <= 0 or settle_time <= 0 or not np.isfinite(rate)
                or funding_type not in (0, 1)
                or row.get("symbol") != symbol
            ):
                raise ValueError("Invalid Toobit funding history values")
            page_ids.append(record_id)
            period_ms = _funding_period_to_ms(row.get("period"))
            if newest_settle_time is None or settle_time > newest_settle_time:
                newest_settle_time = settle_time
                newest_period_ms = period_ms
            elif settle_time == newest_settle_time and newest_period_ms is None:
                newest_period_ms = period_ms
            if record_id in seen_ids:
                continue
            seen_ids.add(record_id)
            if start_time_ms <= settle_time <= end_time_ms:
                records.append({
                    "id": record_id,
                    "symbol": symbol,
                    "settle_time": settle_time,
                    "settle_rate": rate,
                    "period": str(row.get("period", "")),
                    "funding_type": funding_type,
                    "source": "TOOBIT_HISTORY_FUNDING_RATE",
                })
        if not page_ids:
            break
        smallest_id = min(page_ids)
        oldest_time = min(int(row["settleTime"]) for row in rows)
        if oldest_time < start_time_ms:
            reached_start = True
            break
        next_cursor = smallest_id
        if cursor is not None and next_cursor >= cursor:
            raise ValueError("Toobit funding history cursor did not move backwards")
        cursor = next_cursor
    else:
        raise RuntimeError("Toobit funding history exceeded maximum pagination pages")

    records.sort(key=lambda item: (item["settle_time"], item["id"]))
    end_coverage_complete = bool(
        newest_settle_time is not None
        and (
            newest_settle_time >= end_time_ms
            or (
                newest_period_ms is not None
                and 0 <= end_time_ms - newest_settle_time
                <= newest_period_ms + 60_000
            )
        )
    )
    return {
        "market": market,
        "symbol": symbol,
        "start_time": start_time_ms,
        "end_time": end_time_ms,
        "records": records,
        "reached_start": reached_start,
        "newest_settlement_time": newest_settle_time,
        "latest_period_ms": newest_period_ms,
        "end_coverage_complete": end_coverage_complete,
        # Both ends must be covered: old enough to cross the requested start,
        # and recent enough to cover the requested end within one settlement cycle.
        "pagination_complete": reached_start and end_coverage_complete,
        "source": "TOOBIT_PUBLIC_HISTORICAL_FUNDING_RATE",
    }


def fetch_historical_mark_prices(market, start_time_ms, end_time_ms, interval="1h", limit=2000, max_pages=1000):
    """Fetch Toobit mark-price candles for settlement-time notional valuation."""
    require_perpetual_market_config(market)
    if market not in MARKET_SYMBOLS:
        raise ValueError(f"Unsupported market: {market}")
    if MARKET_SYMBOLS[market]["source"] != "TOOBIT_PERPETUAL":
        raise ValueError("Mark-price history is only configured for perpetual markets")
    # Mark-price history supports 1m settlement valuation even though 1m
    # is intentionally excluded from the live signal-analysis intervals.
    mark_price_intervals = {**INTERVALS, "1m": 60_000}
    if interval not in mark_price_intervals:
        raise ValueError(f"Unsupported mark-price interval: {interval}")
    if end_time_ms <= start_time_ms:
        raise ValueError("Mark-price end must be after start")
    if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 2000:
        raise ValueError("Mark-price limit must be between 1 and 2000")
    if isinstance(max_pages, bool) or not isinstance(max_pages, int) or max_pages < 1:
        raise ValueError("max_pages must be positive")

    url = "https://api.toobit.com/quote/v1/markPrice/klines"
    symbol = MARKET_SYMBOLS[market]["symbol"]
    interval_ms = mark_price_intervals[interval]
    cursor = start_time_ms
    rows_by_time = {}
    empty_page_ranges = []

    for _ in range(max_pages):
        # Toobit caps each mark-price response at 2,000 candles. Bound each
        # request to one page; sending the full range can return only the
        # newest page, silently omitting earlier settlement-minute marks.
        page_end = min(end_time_ms, cursor + (limit - 1) * interval_ms)
        response = _get_historical_page({
            "symbol": symbol,
            "interval": interval,
            "from": cursor,
            "to": page_end,
            "limit": limit,
        }, url=url)
        payload = response.json()
        rows = _extract_rows(payload)
        if not rows:
            # Historical mark-price endpoints can return an empty page for
            # older windows while later windows are still available. Do not
            # stop the whole download at the first empty page: record the gap
            # and advance past this bounded window.
            empty_page_ranges.append({
                "start_time": cursor,
                "end_time": page_end,
            })
            cursor = page_end + interval_ms
            if cursor > end_time_ms:
                break
            continue
        page_times = []
        for row in rows:
            if not isinstance(row, dict) or row.get("symbol") != symbol:
                raise ValueError("Invalid Toobit mark-price row")
            try:
                timestamp = int(row["time"])
                open_price = float(row["open"])
                close = float(row["close"])
            except (KeyError, TypeError, ValueError, OverflowError) as error:
                raise ValueError("Malformed Toobit mark-price candle") from error
            if (
                timestamp <= 0
                or timestamp % interval_ms != 0
                or not np.isfinite(open_price) or open_price <= 0
                or not np.isfinite(close) or close <= 0
            ):
                raise ValueError("Invalid Toobit mark-price candle values")
            if cursor <= timestamp <= page_end:
                rows_by_time[timestamp] = {
                    "time": timestamp,
                    "open": open_price,
                    "close": close,
                    "symbol": symbol,
                }
                page_times.append(timestamp)
        if not page_times:
            raise ValueError(
                "Toobit mark-price response contained rows outside the requested page"
            )
        latest_time = max(page_times)
        next_cursor = latest_time + interval_ms
        if next_cursor <= cursor:
            raise ValueError("Toobit mark-price pagination cursor did not advance")
        if next_cursor > end_time_ms:
            break
        cursor = next_cursor
    else:
        raise RuntimeError("Toobit mark-price history exceeded maximum pagination pages")

    candles = [rows_by_time[key] for key in sorted(rows_by_time)]
    return {
        "market": market,
        "symbol": symbol,
        "interval": interval,
        "start_time": start_time_ms,
        "end_time": end_time_ms,
        "candles": candles,
        "empty_page_ranges": empty_page_ranges,
        "empty_page_count": len(empty_page_ranges),
        "coverage_start_time": candles[0]["time"] if candles else None,
        "coverage_end_time": candles[-1]["time"] if candles else None,
        "source": "TOOBIT_HISTORICAL_MARK_PRICE_KLINES",
    }


def load_archived_mark_price_history(
    market, start_time_ms, end_time_ms, root="data/mark_price_history", interval="15m"
):
    """Load exact Toobit 1m or 15m perpetual mark candles from the local archive."""
    archive_keys = {
        "BTC/USD": "BTC_USDT_PERPETUAL",
        "XAU/USD": "XAU_USDT_PERPETUAL",
    }
    if market not in archive_keys or market not in MARKET_SYMBOLS:
        raise ValueError(f"Unsupported mark-price archive market: {market}")
    require_perpetual_market_config(market)
    if MARKET_SYMBOLS[market]["source"] != "TOOBIT_PERPETUAL":
        raise ValueError("Mark-price archive is restricted to perpetual markets")
    if end_time_ms < start_time_ms:
        raise ValueError("Mark-price archive end precedes start")

    if interval not in ("1m", "15m"):
        raise ValueError("Mark-price archive interval must be 1m or 15m")
    interval_ms = 60_000 if interval == "1m" else 900_000
    symbol = MARKET_SYMBOLS[market]["symbol"]
    directory = Path(root) / archive_keys[market] / interval
    candles_by_time = {}
    if not directory.exists():
        return {
            "market": market,
            "symbol": symbol,
            "interval": interval,
            "candles": [],
            "coverage_start_time": None,
            "coverage_end_time": None,
            "gap_count": 0,
            "source": "TOOBIT_PERPETUAL_MARK_PRICE_ARCHIVE",
        }

    for path in sorted(directory.glob("*.csv")):
        with path.open("r", newline="", encoding="utf-8") as handle:
            reader = csv.DictReader(handle)
            expected_fields = ("time", "open", "high", "low", "close")
            if tuple(reader.fieldnames or ()) != expected_fields:
                raise ValueError(f"Invalid mark-price archive header: {path}")
            for row in reader:
                try:
                    timestamp = int(row["time"])
                    open_price, high, low, close = (
                        float(row[key]) for key in ("open", "high", "low", "close")
                    )
                except (KeyError, TypeError, ValueError, OverflowError) as error:
                    raise ValueError(
                        f"Malformed mark-price archive row: {path}"
                    ) from error
                values = (open_price, high, low, close)
                if (
                    timestamp <= 0 or timestamp % interval_ms != 0
                    or not all(np.isfinite(value) and value > 0 for value in values)
                    or high < low or high < max(open_price, close)
                    or low > min(open_price, close)
                ):
                    raise ValueError(f"Invalid mark-price archive candle: {path}")
                partition_day = time.strftime(
                    "%Y-%m-%d", time.gmtime(timestamp / 1000)
                )
                if path.stem != partition_day:
                    raise ValueError(f"Wrong UTC mark-price archive partition: {path}")
                if not start_time_ms <= timestamp <= end_time_ms:
                    continue
                candle = {
                    "time": timestamp,
                    "open": open_price,
                    "close": close,
                    "symbol": symbol,
                    "interval": interval,
                }
                existing = candles_by_time.get(timestamp)
                if existing and not np.isclose(
                    existing["open"], open_price, rtol=1e-12, atol=1e-12
                ):
                    raise ValueError(
                        f"Conflicting archived mark prices at {timestamp}"
                    )
                candles_by_time[timestamp] = candle

    candles = [candles_by_time[key] for key in sorted(candles_by_time)]
    gap_count = sum(
        1 for previous, current in zip(candles, candles[1:])
        if current["time"] - previous["time"] != interval_ms
    )
    return {
        "market": market,
        "symbol": symbol,
        "interval": interval,
        "candles": candles,
        "coverage_start_time": candles[0]["time"] if candles else None,
        "coverage_end_time": candles[-1]["time"] if candles else None,
        "gap_count": gap_count,
        "source": "TOOBIT_PERPETUAL_MARK_PRICE_ARCHIVE",
    }


def fetch_toobit(market, interval=MAIN_INTERVAL, limit=500, now_ms=None):
    """Fetch a complete, bounded window of recent closed Toobit Futures candles.

    The live endpoint may return fewer rows than requested. Use the same
    cursor-based pagination and coverage checks as historical research instead
    of treating one short API page as a complete candle window.
    """
    if market not in MARKET_SYMBOLS:
        raise ValueError(f"Unsupported market: {market}")

    if interval not in INTERVALS:
        raise ValueError(f"Unsupported interval: {interval}")

    require_perpetual_market_config(market)
    if isinstance(limit, bool) or not isinstance(limit, int) or limit < 1:
        raise ValueError("limit must be a positive integer")

    interval_ms = INTERVALS[interval]
    current_ms = int(time.time() * 1000) if now_ms is None else int(now_ms)
    if current_ms <= 0:
        raise ValueError("now_ms must be a positive timestamp")

    # Use an interval-aligned close cutoff so the requested window contains
    # exactly 'limit' completed candles and never includes the forming candle.
    end_time_ms = (current_ms // interval_ms) * interval_ms
    start_time_ms = end_time_ms - limit * interval_ms

    result = fetch_historical_toobit(
        market,
        interval,
        start_time_ms,
        end_time_ms,
        limit=min(limit, 1000),
    )
    result = validate_data(result, market, interval, now_ms=current_ms)

    logger.info(
        "%s received %s valid closed %s candles from Toobit (%s) using bounded pagination",
        market,
        len(result),
        interval,
        MARKET_SYMBOLS[market]["symbol"],
    )

    return result




def _get_historical_page(params, retries=4, url=None):
    """Retry transient historical-data failures with bounded backoff."""
    for attempt in range(retries):
        try:
            response = SESSION.get(
                url or TOOBIT_KLINES_URL,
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
    """Fetch complete historical OHLCV in bounded windows.

    Toobit caps kline responses at 1000 candles. Requesting a 90-day 1h
    interval in one call can therefore return only a suffix of the range.
    Split the requested period into windows no wider than the page limit,
    and keep advancing from the last returned candle even when a page is short.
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

    config = require_perpetual_market_config(market)
    interval_ms = INTERVALS[interval]
    cursor = start_time_ms
    pages = 0
    collected = []

    while cursor < end_time_ms:
        pages += 1
        if pages > max_pages:
            raise RuntimeError("Historical download exceeded max_pages")

        # Keep each query window within the exchange's maximum candle count.
        # This avoids Toobit's 1000-row cap silently truncating long 1h/15m/5m
        # requests to only the newest part of the requested historical range.
        window_end = min(
            end_time_ms,
            cursor + (limit - 1) * interval_ms,
        )
        response = _get_historical_page({
            "symbol": config["symbol"],
            "interval": interval,
            "startTime": cursor,
            "endTime": window_end,
            "limit": limit,
        })
        rows = _extract_rows(response.json())
        if not rows:
            break

        page = _normalize_candle_rows(rows, market)
        page = page[
            (page["time"] >= cursor)
            & (page["time"] <= window_end)
        ].copy()
        if page.empty:
            break

        page = page.sort_values("time").drop_duplicates(
            "time", keep="last"
        )
        last_time = int(page["time"].max())
        collected.append(page)

        # A short page is not proof that the requested history is complete.
        # Continue from the last returned candle; coverage/gap checks below
        # reject any omitted interval rather than silently accepting it.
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

    # Fail closed if the API silently returns only a suffix/prefix of the
    # requested range or omits candles. Never label partial data as a full
    # 90-day backtest.
    first_time = int(result["time"].iloc[0])
    last_close_time = int(result["time"].iloc[-1]) + interval_ms
    if first_time > start_time_ms + interval_ms:
        raise ValueError(
            f"Historical {interval} data does not cover requested start: "
            f"first candle is {(first_time - start_time_ms) / 60000:.1f} minutes late"
        )
    if end_time_ms - last_close_time > interval_ms:
        raise ValueError(
            f"Historical {interval} data does not cover requested end: "
            f"last completed candle is {(end_time_ms - last_close_time) / 60000:.1f} minutes before cutoff"
        )
    gaps = result["time"].diff().dropna()
    if not gaps.empty and (gaps > interval_ms * 1.5).any():
        largest_gap = int(gaps.max())
        raise ValueError(
            f"Historical {interval} data contains missing candles "
            f"(largest gap {largest_gap / 60000:.1f} minutes)"
        )

    result["time"] = result["time"].astype("int64")
    logger.info(
        "%s downloaded %s completed historical %s candles from Toobit in %s bounded pages",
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

    # One-minute Toobit perpetual candles are the primary lifecycle feed.
    # They reduce OHLC ambiguity for entries and exits; the lifecycle engine
    # still fails conservatively when a signal begins inside a 1m candle.
    for interval in ("1m", "5m", "1h", "4h", "1d"):
        try:
            candles = fetch_interval(
                market, interval, limit=TIMEFRAME_FETCH_LIMITS.get(interval, 500)
            )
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
                    f"{market}: main {MAIN_INTERVAL} candle is stale "
                    f"({age_minutes:.1f} minutes)"
                )

            # A signal is not allowed unless current exchange tick size
            # for this exact approved perpetual contract is available and valid.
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

            # Live ticker, mark price and current funding are supplemental
            # perpetual context. Each feed is independently validated; failure
            # is recorded as unavailable and never replaced with stale data.
            if config["source"] == "TOOBIT_PERPETUAL":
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

                try:
                    mark = fetch_live_mark_price(market)
                    results[market].update({
                        "mark_price": mark["price"],
                        "mark_price_time": mark["time"],
                        "mark_price_age_seconds": mark["age_seconds"],
                        "mark_price_source": mark["source"],
                    })
                except Exception as mark_error:
                    results[market].update({
                        "mark_price": None,
                        "mark_price_time": None,
                        "mark_price_age_seconds": None,
                        "mark_price_source": None,
                        "mark_price_error": str(mark_error),
                    })
                    logger.warning("%s mark price unavailable: %s", market, mark_error)

                try:
                    book = fetch_live_best_bid_ask(market)
                    results[market].update({
                        "best_bid": book["best_bid"],
                        "best_ask": book["best_ask"],
                        "best_bid_quantity": book["best_bid_quantity"],
                        "best_ask_quantity": book["best_ask_quantity"],
                        "book_mid_price": book["mid_price"],
                        "spread_bps": book["spread_bps"],
                        "book_time": book["time"],
                        "book_age_seconds": book["age_seconds"],
                        "book_source": book["source"],
                    })
                except Exception as book_error:
                    results[market].update({
                        "best_bid": None,
                        "best_ask": None,
                        "best_bid_quantity": None,
                        "best_ask_quantity": None,
                        "book_mid_price": None,
                        "spread_bps": None,
                        "book_time": None,
                        "book_age_seconds": None,
                        "book_source": None,
                        "book_error": str(book_error),
                    })
                    logger.warning("%s best bid/ask unavailable: %s", market, book_error)

                try:
                    depth = fetch_live_order_book_depth(market, limit=20)
                    results[market].update({
                        "depth_bid_quantity_5": depth["bid_quantity_5"],
                        "depth_ask_quantity_5": depth["ask_quantity_5"],
                        "depth_imbalance_5": depth["imbalance_5"],
                        "depth_bid_quantity_20": depth["bid_quantity_20"],
                        "depth_ask_quantity_20": depth["ask_quantity_20"],
                        "depth_imbalance_20": depth["imbalance_20"],
                        "depth_levels_received": depth["levels_received"],
                        "depth_time": depth["time"],
                        "depth_age_seconds": depth["age_seconds"],
                        "depth_source": depth["source"],
                    })
                except Exception as depth_error:
                    results[market].update({
                        "depth_bid_quantity_5": None, "depth_ask_quantity_5": None,
                        "depth_imbalance_5": None, "depth_bid_quantity_20": None,
                        "depth_ask_quantity_20": None, "depth_imbalance_20": None,
                        "depth_levels_received": None, "depth_time": None,
                        "depth_age_seconds": None, "depth_source": None,
                        "depth_error": str(depth_error),
                    })
                    logger.warning("%s order-book depth unavailable: %s", market, depth_error)

                try:
                    funding = fetch_current_funding_rate(market)
                    results[market].update({
                        "funding_rate": funding["rate"],
                        "funding_period": funding["period"],
                        "funding_period_ms": funding["period_ms"],
                        "next_funding_time": funding["next_funding_time"],
                        "funding_rate_cap": funding["funding_rate_cap"],
                        "funding_rate_floor": funding["funding_rate_floor"],
                        "funding_retrieved_at": funding["retrieved_at"],
                        "funding_source": funding["source"],
                    })
                except Exception as funding_error:
                    results[market].update({
                        "funding_rate": None,
                        "funding_period": None,
                        "funding_period_ms": None,
                        "next_funding_time": None,
                        "funding_rate_cap": None,
                        "funding_rate_floor": None,
                        "funding_retrieved_at": None,
                        "funding_source": None,
                        "funding_error": str(funding_error),
                    })
                    logger.warning("%s current funding unavailable: %s", market, funding_error)

                last_trade_price = results[market].get("live_price")
                mark_price = results[market].get("mark_price")
                if (
                    isinstance(last_trade_price, (int, float))
                    and np.isfinite(last_trade_price) and last_trade_price > 0
                    and isinstance(mark_price, (int, float))
                    and np.isfinite(mark_price) and mark_price > 0
                ):
                    results[market]["mark_basis_bps"] = (
                        (last_trade_price / mark_price) - 1.0
                    ) * 10_000.0
                else:
                    results[market]["mark_basis_bps"] = None

            logger.info(
                "%s %s main data received: %s candles; "
                "source=%s; symbol=%s; tick_size=%s; age=%.2f minutes",
                market,
                MAIN_INTERVAL,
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
