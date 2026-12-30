"""Isolated FANDOGH PLUS live shadow observer.

Fetches canonical Toobit USDT-perpetual snapshots and runs research-only
diagnostics. It never invokes production signal generation, PAPER position
management, Telegram delivery, or exchange order endpoints.
"""
import argparse
import json
import math
import os
from datetime import datetime, timezone
from pathlib import Path

from plus_research import (
    evaluate_filters,
    fetch_verified_snapshot,
    shadow_sweep_fvg,
)

APPROVED_MARKETS = ("BTC/USD", "XAU/USD")
MIN_REPLAY_ROWS = 30
MIN_FILTER_ROWS = 250


def _write_json_atomic(destination, payload):
    path = Path(destination)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    try:
        with temporary.open("w", encoding="utf-8") as handle:
            json.dump(payload, handle, ensure_ascii=False, indent=2, allow_nan=False)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    finally:
        if temporary.exists():
            temporary.unlink()
    return str(path)


def _validate_costs(fee_rate, slippage_bps):
    for value, name, upper in (
        (fee_rate, "fee_rate", 0.05),
        (slippage_bps, "slippage_bps", 500.0),
    ):
        if isinstance(value, bool):
            raise ValueError(f"{name} must be finite and within its allowed range")
        try:
            number = float(value)
        except (TypeError, ValueError, OverflowError) as error:
            raise ValueError(f"{name} must be finite and within its allowed range") from error
        if not math.isfinite(number) or number < 0 or number >= upper if name == "fee_rate" else not math.isfinite(number) or number < 0 or number > upper:
            raise ValueError(f"{name} must be finite and within its allowed range")


def run_plus_shadow_cycle(
    fee_rate,
    slippage_bps,
    markets=APPROVED_MARKETS,
    interval="15m",
    snapshot_fetcher=None,
    output_path="plus_shadow_observation.json",
):
    """Run independent PLUS diagnostics against verified fresh snapshots."""
    _validate_costs(fee_rate, slippage_bps)
    if not isinstance(markets, (tuple, list)) or not markets:
        raise ValueError("markets must be a non-empty list")
    if any(market not in APPROVED_MARKETS for market in markets):
        raise ValueError("only approved Toobit USDT-perpetual markets are allowed")
    fetcher = snapshot_fetcher or fetch_verified_snapshot

    observation = {
        "mode": "PAPER_RESEARCH_ONLY",
        "decision_effect": "NONE",
        "orders_submitted": 0,
        "telegram_messages_sent": 0,
        "production_signals_changed": False,
        "started_at": datetime.now(timezone.utc).isoformat(),
        "timeframe": interval,
        "cost_assumptions": {
            "fee_rate_per_side": float(fee_rate),
            "slippage_bps_per_side": float(slippage_bps),
        },
        "markets": {},
    }

    for market in markets:
        result = {
            "status": "SKIPPED",
            "market": market,
            "data_source": "TOOBIT_PERPETUAL_REQUIRED",
            "filters": {},
            "sweep_fvg": None,
        }
        try:
            snapshot = fetcher(market, interval=interval)
            if (
                not isinstance(snapshot, dict)
                or snapshot.get("market") != market
                or snapshot.get("timeframe") != interval
                or snapshot.get("mode") != "PAPER_RESEARCH_ONLY"
                or snapshot.get("decision_effect") != "NONE"
                or not isinstance(snapshot.get("candles"), object)
                or snapshot.get("candles") is None
            ):
                raise ValueError("verified PAPER research snapshot is required")
            context = snapshot.get("market_context")
            candles = snapshot["candles"]
            if not isinstance(context, dict) or context.get("data_source") != "TOOBIT_PERPETUAL":
                raise ValueError("verified Toobit perpetual context is required")
            result.update({
                "status": "OK",
                "data_source": context["data_source"],
                "source_symbol": context.get("source_symbol"),
                "instrument_type": context.get("instrument_type"),
                "candle_count": int(len(candles)),
            })

            if len(candles) >= MIN_FILTER_ROWS:
                for side in ("LONG", "SHORT"):
                    result["filters"][side] = evaluate_filters(
                        candles, side, market, context,
                    )
            else:
                result["filters_status"] = "INSUFFICIENT_HISTORY"
                result["filters_required_rows"] = MIN_FILTER_ROWS

            if len(candles) >= MIN_REPLAY_ROWS:
                replay = shadow_sweep_fvg(
                    candles,
                    market=market,
                    market_context=context,
                    fee_rate=fee_rate,
                    slippage_bps=slippage_bps,
                )
                if not isinstance(replay, dict):
                    raise ValueError("PLUS shadow replay returned an invalid report")
                result["sweep_fvg"] = replay
            else:
                result["sweep_fvg_status"] = "INSUFFICIENT_HISTORY"
                result["sweep_fvg_required_rows"] = MIN_REPLAY_ROWS

        except Exception as error:
            result["status"] = "ERROR"
            result["error"] = f"{type(error).__name__}: {error}"
        observation["markets"][market] = result

    observation["completed_at"] = datetime.now(timezone.utc).isoformat()
    observation["output_path"] = _write_json_atomic(output_path, observation)
    return observation


def main():
    parser = argparse.ArgumentParser(
        description="FANDOGH PLUS live Toobit perpetual shadow diagnostics (PAPER only)"
    )
    parser.add_argument("--timeframe", choices=("1m", "5m", "15m", "1h", "4h", "1d"), default="15m")
    parser.add_argument("--fee-rate", type=float, required=True, help="fee rate per side")
    parser.add_argument("--slippage-bps", type=float, required=True, help="slippage basis points per side")
    parser.add_argument("--output", default="artifacts/plus_shadow_observation.json")
    args = parser.parse_args()
    try:
        _validate_costs(args.fee_rate, args.slippage_bps)
    except ValueError as error:
        parser.error(str(error))
    report = run_plus_shadow_cycle(
        fee_rate=args.fee_rate,
        slippage_bps=args.slippage_bps,
        interval=args.timeframe,
        output_path=args.output,
    )
    print(json.dumps({
        "mode": report["mode"],
        "decision_effect": report["decision_effect"],
        "orders_submitted": report["orders_submitted"],
        "markets": {
            market: {
                "status": item["status"],
                "candle_count": item.get("candle_count"),
                "filters_status": item.get("filters_status", "OK" if item["filters"] else "NOT_RUN"),
                "error": item.get("error"),
            }
            for market, item in report["markets"].items()
        },
        "output_path": report["output_path"],
    }, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
