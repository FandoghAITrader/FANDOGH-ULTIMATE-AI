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
    i = sweep_lookback + swing_lookback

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
            "funding_note": "Funding is not modeled; results are incomplete for perpetual contracts.",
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
