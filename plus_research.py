"""FANDOGH PLUS research layer.

Read-only diagnostics for PAPER research. This module never creates production
signals, changes risk budgets, writes performance records, or submits orders.
Callers must pass only verified, completed Toobit USDT-perpetual candles.
"""
import math

import pandas as pd


OHLCV = ("open", "high", "low", "close", "volume")


def _number(value):
    if isinstance(value, bool):
        return None
    try:
        result = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return result if math.isfinite(result) else None


def _validate_perpetual_context(market, market_context):
    expected = {
        "BTC/USD": "BTC-SWAP-USDT",
        "XAU/USD": "XAU-SWAP-USDT",
    }
    if market not in expected or not isinstance(market_context, dict):
        raise ValueError("verified market context is required")
    if (
        market_context.get("status") != "OK"
        or market_context.get("data_source") != "TOOBIT_PERPETUAL"
        or market_context.get("source_symbol") != expected[market]
        or market_context.get("instrument_type") != "USDT_PERPETUAL"
    ):
        raise ValueError("PLUS research accepts verified Toobit USDT perpetual data only")


def _validated_frame(candles, minimum_rows):
    if not isinstance(candles, pd.DataFrame):
        raise ValueError("candles must be a pandas DataFrame")
    missing = [column for column in OHLCV if column not in candles.columns]
    if missing:
        raise ValueError("missing OHLCV columns: " + ", ".join(missing))
    if len(candles) < minimum_rows:
        raise ValueError(
            f"insufficient history: {len(candles)} rows; need {minimum_rows}"
        )

    data = candles.loc[:, list(OHLCV)].copy()
    for column in OHLCV:
        data[column] = pd.to_numeric(data[column], errors="coerce")
    if data.isna().any().any():
        raise ValueError("OHLCV contains missing or non-numeric values")
    if not all(math.isfinite(float(value)) for value in data.to_numpy().ravel()):
        raise ValueError("OHLCV contains non-finite values")
    if (
        (data[["open", "high", "low", "close"]] <= 0).any().any()
        or (data["volume"] < 0).any()
        or (data["high"] < data["low"]).any()
        or (data["open"] < data["low"]).any()
        or (data["open"] > data["high"]).any()
        or (data["close"] < data["low"]).any()
        or (data["close"] > data["high"]).any()
    ):
        raise ValueError("OHLCV candle structure is invalid")

    if "time" in candles.columns:
        times = pd.to_numeric(candles["time"], errors="coerce")
        if times.isna().any() or times.duplicated().any():
            raise ValueError("candle timestamps are invalid or duplicated")
        if not times.is_monotonic_increasing:
            raise ValueError("candles must be ordered oldest to newest")
    return data.reset_index(drop=True)


def evaluate_filters(candles, side, market, market_context, minimum_history=250):
    """Return four independent, descriptive filter flags for the latest closed bar.

    The caller is responsible for ensuring the final row is a completed candle.
    Flags are diagnostics only: none of them vetoes or modifies a production
    FANDOGH signal.
    """
    _validate_perpetual_context(market, market_context)
    if side not in ("LONG", "SHORT"):
        raise ValueError("side must be LONG or SHORT")
    if isinstance(minimum_history, bool) or not isinstance(minimum_history, int):
        raise ValueError("minimum_history must be an integer")
    if minimum_history < 250:
        raise ValueError("minimum_history cannot be below 250")

    data = _validated_frame(candles, minimum_history)
    close = data["close"]
    volume = data["volume"]
    candle_range = data["high"] - data["low"]

    ema50 = float(close.ewm(span=50, adjust=False).mean().iloc[-1])
    ema200 = float(close.ewm(span=200, adjust=False).mean().iloc[-1])
    average_recent_range = float(candle_range.iloc[-14:].mean())
    prior_range_median = float(candle_range.iloc[-114:-14].median())
    prior_volume_mean = float(volume.iloc[-21:-1].mean())
    last_close = float(close.iloc[-1])
    last_volume = float(volume.iloc[-1])

    if (
        not all(math.isfinite(value) for value in (
            ema50, ema200, average_recent_range, prior_range_median,
            prior_volume_mean, last_close, last_volume,
        ))
        or average_recent_range <= 0
        or prior_range_median <= 0
    ):
        raise ValueError("filter inputs have an invalid baseline")

    flags = {
        "ema_trend": bool(
            (ema50 > ema200) if side == "LONG" else (ema50 < ema200)
        ),
        "volume": bool(last_volume > prior_volume_mean),
        "calm_volatility": bool(
            average_recent_range < 2.0 * prior_range_median
        ),
        "not_stretched": bool(
            abs(last_close - ema50) < 3.0 * average_recent_range
        ),
    }
    return {
        "status": "OK",
        "side": side,
        "flags": flags,
        "passed_count": sum(flags.values()),
        "filter_count": len(flags),
        "metrics": {
            "ema50": ema50,
            "ema200": ema200,
            "last_volume": last_volume,
            "prior_20_volume_mean": prior_volume_mean,
            "recent_14_range_mean": average_recent_range,
            "prior_100_range_median": prior_range_median,
            "last_close": last_close,
        },
        "mode": "PAPER_RESEARCH_ONLY",
        "decision_effect": "NONE",
    }


def shadow_sweep_fvg(
    candles,
    market=None,
    market_context=None,
    fee_rate=None,
    slippage_bps=None,
    swing_lookback=5,
    sweep_lookback=20,
    start_index=None,
):
    """Conservative, non-overlapping Sweep+FVG shadow replay.

    A sweep must reclaim the previous 20-bar extreme. A three-candle FVG is
    confirmed on the signal candle; entry is the next candle open. Stop is
    based only on the five candles before the signal. If stop and target are
    both touched in one candle, stop wins. Round-trip fees and slippage are
    estimated on entry notional. End-of-sample positions remain OPEN and are
    excluded from closed-trade statistics.
    """
    _validate_perpetual_context(market, market_context)
    fee = _number(fee_rate)
    slip = _number(slippage_bps)
    if fee is None or fee < 0 or fee >= 0.05:
        raise ValueError("explicit fee_rate is required and must be in [0, 0.05)")
    if slip is None or slip < 0 or slip > 500:
        raise ValueError("explicit slippage_bps is required and must be in [0, 500]")
    if (
        isinstance(swing_lookback, bool)
        or not isinstance(swing_lookback, int)
        or swing_lookback < 2
        or isinstance(sweep_lookback, bool)
        or not isinstance(sweep_lookback, int)
        or sweep_lookback < 5
    ):
        raise ValueError("invalid shadow lookback")

    minimum_rows = max(30, sweep_lookback + swing_lookback + 3)
    data = _validated_frame(candles, minimum_rows)
    o = data["open"].tolist()
    h = data["high"].tolist()
    l = data["low"].tolist()
    c = data["close"].tolist()
    trades = []
    minimum_signal_index = sweep_lookback + swing_lookback
    if start_index is None:
        i = minimum_signal_index
    else:
        if (
            isinstance(start_index, bool)
            or not isinstance(start_index, int)
            or start_index < minimum_signal_index
            or start_index >= len(data) - 1
        ):
            raise ValueError("start_index must identify an eligible candle with a following entry candle")
        i = start_index

    while i < len(data) - 1:
        swept_sides = set()
        for j in range(max(sweep_lookback, i - swing_lookback), i):
            prior_low = min(l[j - sweep_lookback:j])
            prior_high = max(h[j - sweep_lookback:j])
            if l[j] < prior_low and c[j] > prior_low:
                swept_sides.add("LONG")
            if h[j] > prior_high and c[j] < prior_high:
                swept_sides.add("SHORT")

        bullish_gap = l[i] > h[i - 2]
        bearish_gap = h[i] < l[i - 2]
        candidates = []
        if len(swept_sides) != 1:
            i += 1
            continue
        if "LONG" in swept_sides and bullish_gap:
            candidates.append("LONG")
        if "SHORT" in swept_sides and bearish_gap:
            candidates.append("SHORT")
        # Ambiguous opposing sweeps or simultaneous gap directions are ignored.
        if len(candidates) != 1:
            i += 1
            continue

        side = candidates[0]
        entry = float(o[i + 1])
        stop = (
            min(l[i - swing_lookback:i])
            if side == "LONG"
            else max(h[i - swing_lookback:i])
        )
        distance = (entry - stop) if side == "LONG" else (stop - entry)
        estimated_round_trip_cost = entry * 2.0 * (
            fee + slip / 10000.0
        )
        if distance <= 0 or distance <= estimated_round_trip_cost:
            i += 1
            continue

        target = entry + 2.0 * distance if side == "LONG" else entry - 2.0 * distance
        if target <= 0:
            i += 1
            continue

        closed = False
        for k in range(i + 1, len(data)):
            stop_hit = l[k] <= stop if side == "LONG" else h[k] >= stop
            target_hit = h[k] >= target if side == "LONG" else l[k] <= target
            if stop_hit or target_hit:
                # Conservative stop-first treatment when both are touched.
                exit_reason = "STOP" if stop_hit else "TARGET"
                gross_r = -1.0 if stop_hit else 2.0
                cost_r = estimated_round_trip_cost / distance
                trades.append({
                    "side": side,
                    "signal_index": i,
                    "entry_index": i + 1,
                    "exit_index": k,
                    "entry": entry,
                    "stop": float(stop),
                    "target": float(target),
                    "exit_reason": exit_reason,
                    "gross_r": gross_r,
                    "estimated_cost_r": cost_r,
                    "net_r": gross_r - cost_r,
                    "status": "CLOSED",
                })
                i = k
                closed = True
                break

        if not closed:
            trades.append({
                "side": side,
                "signal_index": i,
                "entry_index": i + 1,
                "exit_index": None,
                "entry": entry,
                "stop": float(stop),
                "target": float(target),
                "exit_reason": None,
                "gross_r": None,
                "estimated_cost_r": None,
                "net_r": None,
                "status": "OPEN_AT_END",
            })
            break
        i += 1

    closed_trades = [trade for trade in trades if trade["status"] == "CLOSED"]
    values = [trade["net_r"] for trade in closed_trades]
    wins = sum(value > 0 for value in values)
    total = sum(values)
    return {
        "status": "OK",
        "trades": trades,
        "summary": {
            "total_signals_traded": len(trades),
            "closed_trades": len(closed_trades),
            "open_at_end": sum(t["status"] == "OPEN_AT_END" for t in trades),
            "win_percent": round(100.0 * wins / len(values), 2) if values else None,
            "expectancy_net_r": round(total / len(values), 4) if values else None,
            "total_net_r": round(total, 4) if values else None,
        },
        "assumptions": {
            "entry": "next_candle_open",
            "target": "2R",
            "stop_first_if_both_touched": True,
            "round_trip_fee_rate": 2.0 * fee,
            "round_trip_slippage_bps": 2.0 * slip,
            "funding_included": False,
            "funding_note": "Funding is excluded from raw replay; apply_funding_to_trade can adjust closed trades only when complete Toobit funding and exact 1m mark-price history are supplied.",
            "mode": "PAPER_RESEARCH_ONLY",
            "decision_effect": "NONE",
        },
    }


def build_verified_snapshot(market, market_result, interval="15m", now_ms=None):
    """Build a research input only from the project's validated Toobit feed result.

    Re-runs the canonical market_data validator for the selected timeframe and
    checks the exchange rules returned by the same fetch_market_data cycle.
    A caller-authored provenance dictionary is deliberately not accepted here.
    """
    from market_data import INTERVALS, validate_data

    expected = {
        "BTC/USD": "BTC-SWAP-USDT",
        "XAU/USD": "XAU-SWAP-USDT",
    }
    if market not in expected:
        raise ValueError("unsupported PLUS perpetual market")
    if not isinstance(market_result, dict) or market_result.get("status") != "OK":
        raise ValueError("successful fetch_market_data result is required")
    if (
        market_result.get("data_source") != "TOOBIT_PERPETUAL"
        or market_result.get("source_symbol") != expected[market]
    ):
        raise ValueError("market feed provenance does not match approved Toobit contract")
    rules = market_result.get("trading_rules")
    if (
        not isinstance(rules, dict)
        or rules.get("market") != market
        or rules.get("symbol") != expected[market]
        or rules.get("instrument_type") != "USDT_PERPETUAL"
    ):
        raise ValueError("validated Toobit USDT perpetual trading rules are required")
    if interval not in INTERVALS:
        raise ValueError("unsupported research timeframe")

    if interval == market_result.get("main_interval"):
        candles = market_result.get("candles")
    else:
        timeframe_data = market_result.get("timeframes")
        candles = timeframe_data.get(interval) if isinstance(timeframe_data, dict) else None
        if isinstance(candles, list):
            candles = pd.DataFrame(candles)

    if not isinstance(candles, pd.DataFrame):
        raise ValueError(f"validated {interval} candles are unavailable")

    validated = validate_data(candles, market, interval, now_ms=now_ms)
    if "time" not in validated.columns or validated.empty:
        raise ValueError("canonical validator returned no timestamped candles")

    # Require the caller's reported age to agree with the selected main feed;
    # for secondary intervals, validate_data independently enforces freshness.
    if interval == market_result.get("main_interval"):
        age = _number(market_result.get("age_minutes"))
        if age is None or age < 0:
            raise ValueError("market feed age is missing or invalid")

    context = {
        "status": "OK",
        "data_source": "TOOBIT_PERPETUAL",
        "source_symbol": expected[market],
        "instrument_type": "USDT_PERPETUAL",
        "timeframe": interval,
        "validation": "MARKET_DATA_VALIDATE_DATA",
    }
    return {
        "market": market,
        "timeframe": interval,
        "candles": validated,
        "market_context": context,
        "mode": "PAPER_RESEARCH_ONLY",
        "decision_effect": "NONE",
    }


def fetch_verified_snapshot(market, interval="15m", now_ms=None):
    """Fetch a fresh exchange snapshot internally, then validate it for research.

    This is the preferred entry point for scheduled/manual PLUS research runs;
    callers do not supply provenance or exchange-rule dictionaries.
    """
    from market_data import fetch_market_data

    if market not in ("BTC/USD", "XAU/USD"):
        raise ValueError("unsupported PLUS perpetual market")
    market_results = fetch_market_data()
    if not isinstance(market_results, dict):
        raise ValueError("market data provider returned an invalid result")
    return build_verified_snapshot(
        market, market_results.get(market), interval=interval, now_ms=now_ms
    )


def apply_funding_to_trade(
    trade,
    funding_history,
    mark_price_history,
    entry_time_ms,
    exit_time_ms,
    quantity_contracts,
    trading_rules,
):
    """Apply settled Toobit funding to a closed shadow trade.

    mark_price_history must be the project's Toobit 1m mark-price history result.
    Every settlement timestamp in the holding interval must match an exact
    candle timestamp; missing marks, empty pages, or incomplete coverage fail
    closed. The candle open is used as the mark at its timestamp. Positive
    funding_cost_quote means a cost to the strategy; negative means a credit.
    """
    if not isinstance(trade, dict) or trade.get("status") != "CLOSED":
        raise ValueError("a closed shadow trade is required")
    side = trade.get("side")
    if side not in ("LONG", "SHORT"):
        raise ValueError("trade side must be LONG or SHORT")
    entry = _number(trade.get("entry"))
    stop = _number(trade.get("stop"))
    net_r = _number(trade.get("net_r"))
    quantity = _number(quantity_contracts)
    if (
        entry is None or stop is None or net_r is None or quantity is None
        or entry <= 0 or stop <= 0 or quantity <= 0 or entry == stop
    ):
        raise ValueError("trade prices, net R, and quantity must be valid")
    if (
        isinstance(entry_time_ms, bool) or not isinstance(entry_time_ms, int)
        or isinstance(exit_time_ms, bool) or not isinstance(exit_time_ms, int)
        or entry_time_ms <= 0 or exit_time_ms < entry_time_ms
    ):
        raise ValueError("invalid trade holding timestamps")

    expected_symbols = {
        "BTC/USD": "BTC-SWAP-USDT",
        "XAU/USD": "XAU-SWAP-USDT",
    }
    market = funding_history.get("market") if isinstance(funding_history, dict) else None
    symbol = expected_symbols.get(market)
    if not isinstance(trading_rules, dict):
        raise ValueError("verified Toobit contract trading rules are required")
    multiplier = _number(trading_rules.get("contract_multiplier"))
    if (
        multiplier is None or multiplier <= 0
        or trading_rules.get("market") != market
        or trading_rules.get("symbol") != symbol
        or trading_rules.get("instrument_type") != "USDT_PERPETUAL"
        or trading_rules.get("quantity_unit") != "CONTRACTS"
        or trading_rules.get("lot_size_unit") != "BASE_ASSET"
    ):
        raise ValueError("valid contract multiplier from matching Toobit perpetual rules is required")
    if (
        symbol is None
        or funding_history.get("symbol") != symbol
        or funding_history.get("source") != "TOOBIT_PUBLIC_HISTORICAL_FUNDING_RATE"
        or funding_history.get("pagination_complete") is not True
    ):
        raise ValueError("complete Toobit historical funding coverage is required")
    records = funding_history.get("records")
    if (
        not isinstance(records, list)
        or funding_history.get("start_time", 0) > entry_time_ms
        or funding_history.get("end_time", 0) < exit_time_ms
    ):
        raise ValueError("funding history must cover the complete trade holding interval")
    if (
        not isinstance(mark_price_history, dict)
        or mark_price_history.get("market") != market
        or mark_price_history.get("symbol") != symbol
        or mark_price_history.get("source") != "TOOBIT_HISTORICAL_MARK_PRICE_KLINES"
        or mark_price_history.get("interval") != "1m"
        or mark_price_history.get("empty_page_ranges") != []
        or not isinstance(mark_price_history.get("candles"), list)
    ):
        raise ValueError("complete Toobit 1m mark-price history is required")
    mark_prices = {}
    for candle in mark_price_history["candles"]:
        if not isinstance(candle, dict):
            raise ValueError("invalid historical mark-price candle")
        try:
            timestamp = int(candle["time"])
            mark = float(candle["open"])
        except (KeyError, TypeError, ValueError, OverflowError) as error:
            raise ValueError("malformed historical mark-price candle") from error
        if timestamp <= 0 or not math.isfinite(mark) or mark <= 0 or timestamp in mark_prices:
            raise ValueError("invalid or duplicate historical mark-price candle")
        mark_prices[timestamp] = mark

    seen_ids = set()
    events = []
    total_cost = 0.0
    for record in records:
        if not isinstance(record, dict):
            raise ValueError("invalid funding record")
        try:
            record_id = int(record["id"])
            settle_time = int(record["settle_time"])
            rate = float(record["settle_rate"])
        except (KeyError, TypeError, ValueError, OverflowError) as error:
            raise ValueError("malformed funding record") from error
        if (
            record_id <= 0 or settle_time <= 0 or not math.isfinite(rate)
            or record.get("symbol") != symbol
            or record.get("source") != "TOOBIT_HISTORY_FUNDING_RATE"
            or record_id in seen_ids
        ):
            raise ValueError("invalid or duplicate funding record")
        # Toobit documents that regular funding and a special dividend can
        # share one settlement timestamp. IDs distinguish separate cashflows;
        # reuse the same exact mark price for each event at that timestamp.
        seen_ids.add(record_id)
        if not entry_time_ms < settle_time <= exit_time_ms:
            continue
        mark = _number(mark_prices.get(settle_time))
        if mark is None or mark <= 0:
            raise ValueError(
                f"exact Toobit mark price missing for funding settlement {settle_time}"
            )
        # Positive rates charge longs and credit shorts; negative rates reverse.
        signed_cost = mark * quantity * multiplier * rate * (1.0 if side == "LONG" else -1.0)
        total_cost += signed_cost
        events.append({
            "settle_time": settle_time,
            "funding_rate": rate,
            "mark_price": mark,
            "signed_cost_quote": signed_cost,
        })

    initial_risk_quote = abs(entry - stop) * quantity * multiplier
    if initial_risk_quote <= 0 or not math.isfinite(total_cost):
        raise ValueError("invalid funding-adjusted risk calculation")
    funding_r = total_cost / initial_risk_quote
    return {
        "status": "OK",
        "funding_source": funding_history["source"],
        "funding_events": events,
        "funding_event_count": len(events),
        "contract_multiplier": multiplier,
        "funding_cost_quote": total_cost,
        "funding_r": funding_r,
        "net_r_after_funding": net_r - funding_r,
        "mark_price_source": "EXACT_TOOBIT_SETTLEMENT_TIMESTAMP",
        "decision_effect": "NONE",
        "mode": "PAPER_RESEARCH_ONLY",
    }


def fetch_historical_research_snapshot(
    market,
    interval,
    start_time_ms,
    end_time_ms,
    limit=1000,
    max_pages=1000,
):
    """Fetch a fully covered historical Toobit perpetual OHLCV window for research.

    The canonical historical downloader enforces bounded pagination, completed
    candles, requested-range coverage, and gap rejection. Current exchange
    contract rules are fetched independently before a research context is
    issued. This helper never writes state or places orders.
    """
    from market_data import (
        INTERVALS,
        MARKET_SYMBOLS,
        EXPECTED_PERPETUAL_SYMBOLS,
        fetch_historical_toobit,
        fetch_market_rules,
    )

    expected = {
        "BTC/USD": "BTC-SWAP-USDT",
        "XAU/USD": "XAU-SWAP-USDT",
    }
    if market not in expected or market not in MARKET_SYMBOLS:
        raise ValueError("unsupported historical research market")
    if interval not in INTERVALS:
        raise ValueError("unsupported historical research timeframe")
    for name, value in (
        ("start_time_ms", start_time_ms),
        ("end_time_ms", end_time_ms),
    ):
        if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
            raise ValueError(f"{name} must be a positive integer")
    if end_time_ms <= start_time_ms:
        raise ValueError("historical research end must be after start")
    if EXPECTED_PERPETUAL_SYMBOLS.get(market) != expected[market]:
        raise ValueError("configured market symbol is not the approved perpetual")

    rules = fetch_market_rules(market)
    if (
        not isinstance(rules, dict)
        or rules.get("market") != market
        or rules.get("symbol") != expected[market]
        or rules.get("instrument_type") != "USDT_PERPETUAL"
    ):
        raise ValueError("verified Toobit USDT perpetual rules are required")

    candles = fetch_historical_toobit(
        market,
        interval,
        start_time_ms,
        end_time_ms,
        limit=limit,
        max_pages=max_pages,
    )
    if (
        not isinstance(candles, pd.DataFrame)
        or candles.empty
        or "time" not in candles.columns
    ):
        raise ValueError("historical Toobit downloader returned invalid candles")

    context = {
        "status": "OK",
        "data_source": "TOOBIT_PERPETUAL",
        "source_symbol": expected[market],
        "instrument_type": "USDT_PERPETUAL",
        "timeframe": interval,
        "validation": "FETCH_HISTORICAL_TOOBIT",
        "coverage_start_time": int(candles["time"].iloc[0]),
        "coverage_end_time": int(candles["time"].iloc[-1]),
    }
    return {
        "market": market,
        "timeframe": interval,
        "candles": candles.copy(),
        "market_context": context,
        "trading_rules": dict(rules),
        "requested_start_time": start_time_ms,
        "requested_end_time": end_time_ms,
        "mode": "PAPER_RESEARCH_ONLY",
        "decision_effect": "NONE",
    }
