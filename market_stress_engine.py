"""Abnormal-market circuit breaker for verified Toobit perpetual market data.

This module is deterministic and deliberately conservative. It detects price,
volatility, liquidity and derivatives-stress conditions. It does not infer
news sentiment or claim to monitor the whole world; external macro-event feeds
are a separate, explicitly sourced layer.
"""
import math
import pandas as pd


class MarketStressEngine:
    """Classify market stress as NORMAL, WATCH or HALT for PAPER entries."""

    def __init__(
        self,
        lookback=30,
        watch_shock_atr=3.0,
        halt_shock_atr=4.5,
        watch_range_ratio=3.5,
        halt_range_ratio=6.0,
        watch_spread_bps=25.0,
        halt_spread_bps=50.0,
        watch_funding_abs=0.001,
        halt_funding_abs=0.003,
        watch_risk_multiplier=0.5,
        require_live_context=False,
        watch_mark_basis_bps=25.0,
        halt_mark_basis_bps=50.0,
        watch_depth_imbalance=0.85,
    ):
        self.lookback = int(lookback)
        self.watch_shock_atr = float(watch_shock_atr)
        self.halt_shock_atr = float(halt_shock_atr)
        self.watch_range_ratio = float(watch_range_ratio)
        self.halt_range_ratio = float(halt_range_ratio)
        self.watch_spread_bps = float(watch_spread_bps)
        self.halt_spread_bps = float(halt_spread_bps)
        self.watch_funding_abs = float(watch_funding_abs)
        self.halt_funding_abs = float(halt_funding_abs)
        self.watch_risk_multiplier = float(watch_risk_multiplier)
        self.require_live_context = bool(require_live_context)
        self.watch_mark_basis_bps = float(watch_mark_basis_bps)
        self.halt_mark_basis_bps = float(halt_mark_basis_bps)
        self.watch_depth_imbalance = float(watch_depth_imbalance)
        values = (
            self.watch_shock_atr, self.halt_shock_atr,
            self.watch_range_ratio, self.halt_range_ratio,
            self.watch_spread_bps, self.halt_spread_bps,
            self.watch_funding_abs, self.halt_funding_abs,
            self.watch_risk_multiplier, self.watch_mark_basis_bps,
            self.halt_mark_basis_bps, self.watch_depth_imbalance,
        )
        if (
            self.lookback < 10
            or any(not math.isfinite(v) for v in values)
            or not 0 < self.watch_shock_atr < self.halt_shock_atr
            or not 1 < self.watch_range_ratio < self.halt_range_ratio
            or not 0 < self.watch_spread_bps < self.halt_spread_bps
            or not 0 < self.watch_funding_abs < self.halt_funding_abs
            or not 0 < self.watch_risk_multiplier <= 1
            or not 0 < self.watch_mark_basis_bps < self.halt_mark_basis_bps
            or not 0 < self.watch_depth_imbalance < 1
        ):
            raise ValueError("Invalid market stress configuration")

    @staticmethod
    def _number(value):
        if isinstance(value, bool) or value is None:
            return None
        try:
            number = float(value)
        except (TypeError, ValueError, OverflowError):
            return None
        return number if math.isfinite(number) else None

    @staticmethod
    def _result(status, reasons, metrics=None, multiplier=1.0):
        return {
            "status": status,
            "allow_new_signals": status != "HALT",
            "risk_multiplier": float(multiplier),
            "reasons": list(reasons),
            "metrics": dict(metrics or {}),
            "mode": "PAPER_ONLY",
        }

    def analyze(self, candles, market_context=None):
        if not isinstance(candles, pd.DataFrame):
            return self._result("WATCH", ["STRESS_CANDLES_UNAVAILABLE"], multiplier=0.5)
        required = ("open", "high", "low", "close")
        if any(c not in candles.columns for c in required):
            return self._result("WATCH", ["STRESS_OHLC_COLUMNS_MISSING"], multiplier=0.5)
        data = candles.loc[:, required].copy()
        for col in required:
            data[col] = pd.to_numeric(data[col], errors="coerce")
        if data.isna().any().any():
            return self._result("WATCH", ["STRESS_INVALID_OHLC"], multiplier=0.5)
        if len(data) < self.lookback + 2:
            return self._result("WATCH", ["STRESS_HISTORY_INSUFFICIENT"], multiplier=0.75)
        vals = data.to_numpy(dtype=float)
        if not all(math.isfinite(float(x)) for x in vals.flatten()):
            return self._result("WATCH", ["STRESS_NON_FINITE_OHLC"], multiplier=0.5)
        if (
            (data["low"] <= 0).any()
            or (data["high"] < data["low"]).any()
            or (data["open"] < data["low"]).any()
            or (data["open"] > data["high"]).any()
            or (data["close"] < data["low"]).any()
            or (data["close"] > data["high"]).any()
        ):
            return self._result("WATCH", ["STRESS_INVALID_OHLC_STRUCTURE"], multiplier=0.5)

        prev_close = data["close"].shift(1)
        true_range = pd.concat([
            data["high"] - data["low"],
            (data["high"] - prev_close).abs(),
            (data["low"] - prev_close).abs(),
        ], axis=1).max(axis=1)
        baseline = float(true_range.iloc[-self.lookback-1:-1].median())
        current_range = float(true_range.iloc[-1])
        last_close = float(data["close"].iloc[-1])
        previous_close = float(data["close"].iloc[-2])
        last_open = float(data["open"].iloc[-1])
        if not math.isfinite(baseline) or baseline <= 0 or last_close <= 0:
            return self._result("WATCH", ["STRESS_INVALID_VOLATILITY_BASELINE"], multiplier=0.5)

        shock_atr = abs(last_close - previous_close) / baseline
        range_ratio = current_range / baseline
        gap_atr = abs(last_open - previous_close) / baseline

        # Multi-candle expansion catches volatility that builds over several
        # bars even when no single candle crosses the one-bar shock threshold.
        recent_three_range = float(true_range.iloc[-3:].sum())
        three_bar_range_ratio = recent_three_range / (3.0 * baseline)

        metrics = {
            "shock_atr": round(shock_atr, 3),
            "range_ratio": round(range_ratio, 3),
            "gap_atr": round(gap_atr, 3),
            "three_bar_range_ratio": round(three_bar_range_ratio, 3),
        }
        reasons = []
        halt = False
        watch = False

        if three_bar_range_ratio >= 4.0:
            halt = True
            reasons.append("EXTREME_MULTI_CANDLE_VOLATILITY_EXPANSION")
        elif three_bar_range_ratio >= 2.5:
            watch = True
            reasons.append("MULTI_CANDLE_VOLATILITY_EXPANSION")

        # Futures volume is normalized against the same contract's recent
        # median, not compared across BTC and XAU. Missing volume is unknown,
        # not fabricated as a zero or treated as a market anomaly.
        if "volume" in candles.columns:
            volume = pd.to_numeric(candles["volume"], errors="coerce")
            if volume.isna().any() or (volume < 0).any():
                return self._result(
                    "WATCH", ["STRESS_INVALID_VOLUME_DATA"], metrics,
                    multiplier=0.5,
                )
            if len(volume) >= self.lookback + 1:
                volume_baseline = float(
                    volume.iloc[-self.lookback-1:-1].median()
                )
                current_volume = float(volume.iloc[-1])
                if math.isfinite(volume_baseline) and volume_baseline > 0:
                    volume_ratio = current_volume / volume_baseline
                    metrics["volume_ratio"] = round(volume_ratio, 3)
                    if volume_ratio >= 8.0 and shock_atr >= self.watch_shock_atr:
                        halt = True
                        reasons.append("EXTREME_VOLUME_CONFIRMED_PRICE_SHOCK")
                    elif volume_ratio >= 4.0:
                        watch = True
                        reasons.append("ABNORMAL_FUTURES_VOLUME_SPIKE")

        # Large rejection wicks in an already-expanded candle are a warning
        # of unstable auction/stop-run conditions, not directional evidence.
        candle_span = float(data["high"].iloc[-1] - data["low"].iloc[-1])
        if candle_span > 0:
            upper_wick = float(
                data["high"].iloc[-1]
                - max(data["open"].iloc[-1], data["close"].iloc[-1])
            )
            lower_wick = float(
                min(data["open"].iloc[-1], data["close"].iloc[-1])
                - data["low"].iloc[-1]
            )
            rejection_wick_ratio = max(upper_wick, lower_wick) / candle_span
            metrics["rejection_wick_ratio"] = round(
                rejection_wick_ratio, 3
            )
            if range_ratio >= 2.5 and rejection_wick_ratio >= 0.75:
                watch = True
                reasons.append("EXPANDED_CANDLE_WITH_EXTREME_REJECTION_WICK")

        if shock_atr >= self.halt_shock_atr:
            halt = True
            reasons.append("EXTREME_CLOSE_TO_CLOSE_SHOCK")
        elif shock_atr >= self.watch_shock_atr:
            watch = True
            reasons.append("ABNORMAL_CLOSE_TO_CLOSE_SHOCK")

        if range_ratio >= self.halt_range_ratio:
            halt = True
            reasons.append("EXTREME_CANDLE_RANGE_EXPANSION")
        elif range_ratio >= self.watch_range_ratio:
            watch = True
            reasons.append("ABNORMAL_CANDLE_RANGE_EXPANSION")

        if gap_atr >= 3.0:
            halt = True
            reasons.append("EXTREME_PRICE_GAP")
        elif gap_atr >= 2.0:
            watch = True
            reasons.append("ABNORMAL_PRICE_GAP")

        context = market_context if isinstance(market_context, dict) else {}
        bid = self._number(context.get("best_bid"))
        ask = self._number(context.get("best_ask"))
        if bid is not None and ask is not None:
            if bid <= 0 or ask <= 0 or ask < bid:
                halt = True
                reasons.append("INVALID_ORDER_BOOK_QUOTES")
            else:
                mid = (bid + ask) / 2.0
                spread_bps = ((ask - bid) / mid) * 10000.0
                metrics["spread_bps"] = round(spread_bps, 2)
                if spread_bps >= self.halt_spread_bps:
                    halt = True
                    reasons.append("EXTREME_ORDER_BOOK_SPREAD")
                elif spread_bps >= self.watch_spread_bps:
                    watch = True
                    reasons.append("WIDE_ORDER_BOOK_SPREAD")

        quote_age = self._number(context.get("book_age_seconds"))
        if quote_age is not None:
            metrics["book_age_seconds"] = round(quote_age, 2)
            if quote_age < 0 or quote_age > 120:
                halt = True
                reasons.append("STALE_ORDER_BOOK_QUOTE")
            elif quote_age > 45:
                watch = True
                reasons.append("AGING_ORDER_BOOK_QUOTE")

        funding = self._number(context.get("funding_rate"))
        if funding is not None:
            metrics["funding_rate"] = funding
            if abs(funding) >= self.halt_funding_abs:
                halt = True
                reasons.append("EXTREME_PERPETUAL_FUNDING")
            elif abs(funding) >= self.watch_funding_abs:
                watch = True
                reasons.append("ELEVATED_PERPETUAL_FUNDING")

        # Live perpetual context is mandatory in production. Missing feeds are
        # UNKNOWN, never silently interpreted as a calm/normal market.
        if self.require_live_context:
            if bid is None or ask is None or quote_age is None:
                watch = True
                reasons.append("LIVE_ORDER_BOOK_CONTEXT_UNAVAILABLE")
            if funding is None:
                watch = True
                reasons.append("LIVE_FUNDING_CONTEXT_UNAVAILABLE")

        mark_basis = self._number(context.get("mark_basis_bps"))
        if mark_basis is not None:
            metrics["mark_basis_bps"] = round(mark_basis, 2)
            if abs(mark_basis) >= self.halt_mark_basis_bps:
                halt = True
                reasons.append("EXTREME_MARK_PRICE_BASIS")
            elif abs(mark_basis) >= self.watch_mark_basis_bps:
                watch = True
                reasons.append("ABNORMAL_MARK_PRICE_BASIS")

        depth_imbalance = self._number(context.get("depth_imbalance_5"))
        if depth_imbalance is not None:
            metrics["depth_imbalance_5"] = round(depth_imbalance, 4)
            if abs(depth_imbalance) > 1:
                halt = True
                reasons.append("INVALID_ORDER_BOOK_IMBALANCE")
            elif abs(depth_imbalance) >= self.watch_depth_imbalance:
                watch = True
                reasons.append("EXTREME_ORDER_BOOK_IMBALANCE")

        if halt:
            return self._result("HALT", reasons, metrics, multiplier=0.0)
        if watch:
            return self._result(
                "WATCH", reasons, metrics,
                multiplier=self.watch_risk_multiplier,
            )
        return self._result("NORMAL", ["NO_ABNORMAL_STRESS_DETECTED"], metrics, 1.0)
