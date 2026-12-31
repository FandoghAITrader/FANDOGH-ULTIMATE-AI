"""Regime-aware strategy weighting and conservative breakout validation.

All outputs are analytical context for PAPER signal generation only.
"""
import math

import pandas as pd

from strategy_ablation import evaluate_strategy_ablation


class FakeBreakoutFilter:
    """Require a completed-candle close beyond a range plus ATR and volume confirmation."""

    def __init__(self, lookback=20, atr_buffer=0.10, minimum_relative_volume=1.20):
        self.lookback = int(lookback)
        self.atr_buffer = float(atr_buffer)
        self.minimum_relative_volume = float(minimum_relative_volume)
        if self.lookback < 5:
            raise ValueError("lookback must be at least 5")
        if not math.isfinite(self.atr_buffer) or self.atr_buffer < 0:
            raise ValueError("atr_buffer must be finite and non-negative")
        if (
            not math.isfinite(self.minimum_relative_volume)
            or self.minimum_relative_volume <= 0
        ):
            raise ValueError("minimum_relative_volume must be positive")

    @staticmethod
    def _number(value):
        if isinstance(value, bool) or value is None:
            return None
        try:
            number = float(value)
        except (TypeError, ValueError, OverflowError):
            return None
        return number if math.isfinite(number) else None

    def evaluate(self, candles, direction, atr):
        if direction not in ("LONG", "SHORT"):
            return {"status": "NOT_APPLICABLE", "confirmed": True, "reasons": []}
        if not isinstance(candles, pd.DataFrame):
            return {"status": "INSUFFICIENT_DATA", "confirmed": False,
                    "reasons": ["Breakout candles unavailable"]}
        required = ("open", "high", "low", "close", "volume")
        if any(column not in candles.columns for column in required):
            return {"status": "INSUFFICIENT_DATA", "confirmed": False,
                    "reasons": ["Breakout OHLCV fields missing"]}
        if len(candles) < self.lookback + 1:
            return {"status": "INSUFFICIENT_DATA", "confirmed": False,
                    "reasons": ["Insufficient candles for breakout validation"]}

        data = candles.loc[:, required].tail(self.lookback + 1).copy()
        for column in required:
            data[column] = pd.to_numeric(data[column], errors="coerce")
        if data.isna().any().any():
            return {"status": "INVALID_DATA", "confirmed": False,
                    "reasons": ["Breakout OHLCV contains missing values"]}
        values = data.to_numpy(dtype=float).flatten()
        if not all(math.isfinite(float(value)) for value in values):
            return {"status": "INVALID_DATA", "confirmed": False,
                    "reasons": ["Breakout OHLCV contains non-finite values"]}
        if (data["volume"] < 0).any() or (data["low"] <= 0).any():
            return {"status": "INVALID_DATA", "confirmed": False,
                    "reasons": ["Breakout OHLCV contains invalid values"]}
        if (
            (data["high"] < data["low"])
            | (data["high"] < data["open"])
            | (data["high"] < data["close"])
            | (data["low"] > data["open"])
            | (data["low"] > data["close"])
        ).any():
            return {"status": "INVALID_DATA", "confirmed": False,
                    "reasons": ["Breakout candle structure is invalid"]}

        atr_value = self._number(atr)
        if atr_value is None or atr_value <= 0:
            return {"status": "INVALID_DATA", "confirmed": False,
                    "reasons": ["Valid ATR is required for breakout buffer"]}

        previous = data.iloc[:-1]
        latest = data.iloc[-1]
        average_volume = float(previous["volume"].mean())
        if not math.isfinite(average_volume) or average_volume <= 0:
            return {"status": "INSUFFICIENT_VOLUME", "confirmed": False,
                    "reasons": ["Historical breakout volume unavailable"]}
        relative_volume = float(latest["volume"]) / average_volume
        buffer = atr_value * self.atr_buffer

        if direction == "LONG":
            boundary = float(previous["high"].max())
            close_confirmed = float(latest["close"]) > boundary + buffer
        else:
            boundary = float(previous["low"].min())
            close_confirmed = float(latest["close"]) < boundary - buffer

        volume_confirmed = relative_volume >= self.minimum_relative_volume
        confirmed = close_confirmed and volume_confirmed
        reasons = [
            "Breakout close confirmed beyond range and ATR buffer"
            if close_confirmed else "No completed-candle close beyond range plus ATR buffer",
            f"Relative volume {relative_volume:.2f}x "
            + ("confirmed" if volume_confirmed else "below required threshold"),
        ]
        return {
            "status": "CONFIRMED" if confirmed else "REJECTED",
            "confirmed": confirmed,
            "direction": direction,
            "boundary": boundary,
            "atr_buffer": buffer,
            "relative_volume": round(relative_volume, 4),
            "reasons": reasons,
        }

    def apply(self, strategy, candles, atr):
        if not isinstance(strategy, dict):
            return strategy, {"status": "INVALID_STRATEGY", "confirmed": False,
                               "reasons": ["Strategy result unavailable"]}
        updated = dict(strategy)
        rows = [dict(item) for item in strategy.get("strategies", [])
                if isinstance(item, dict)]
        breakout = next((item for item in rows if item.get("name") == "BREAKOUT"), None)
        if breakout is None or breakout.get("direction") not in ("LONG", "SHORT"):
            return updated, {"status": "NOT_APPLICABLE", "confirmed": True, "reasons": []}

        result = self.evaluate(candles, breakout["direction"], atr)
        breakout["breakout_validation"] = result
        if not result.get("confirmed"):
            breakout["direction"] = "WAIT"
            breakout["score"] = 0.0
            breakout["long_score"] = 0.0
            breakout["short_score"] = 0.0
            breakout.setdefault("reasons", []).append(
                "BREAKOUT FILTER: rejected to avoid chasing an unconfirmed move"
            )

        self._reaggregate(updated, rows)
        updated["strategies"] = rows
        updated["breakout_validation"] = result
        updated["strategy_ablation"] = evaluate_strategy_ablation(rows)
        return updated, result

    @staticmethod
    def _reaggregate(strategy, rows):
        long_score = sum(int(row.get("long_score", 0) or 0) for row in rows)
        short_score = sum(int(row.get("short_score", 0) or 0) for row in rows)
        long_votes = sum(row.get("direction") == "LONG" for row in rows)
        short_votes = sum(row.get("direction") == "SHORT" for row in rows)
        strategy.update({
            "long_score": int(round(long_score)),
            "short_score": int(round(short_score)),
            "long_votes": int(long_votes),
            "short_votes": int(short_votes),
            "score_difference": int(round(long_score - short_score)),
            "signal": (
                "LONG" if long_score > short_score
                else "SHORT" if short_score > long_score else "WAIT"
            ),
        })


class StrategyRegimeAdapter:
    """Reweight existing strategy evidence by regime without inventing votes."""

    WEIGHTS = {
        "TRENDING": {
            "TREND_FOLLOWING": 1.25, "MOMENTUM": 1.15,
            "BREAKOUT": 1.20, "MEAN_REVERSION": 0.55,
            "VOLUME_CONFIRMATION": 1.00,
        },
        "RANGING": {
            "TREND_FOLLOWING": 0.55, "MOMENTUM": 0.75,
            "BREAKOUT": 0.0, "MEAN_REVERSION": 1.30,
            "VOLUME_CONFIRMATION": 0.90,
        },
        "HIGH_VOLATILITY": {
            "TREND_FOLLOWING": 0.85, "MOMENTUM": 0.80,
            "BREAKOUT": 0.45, "MEAN_REVERSION": 0.80,
            "VOLUME_CONFIRMATION": 0.90,
        },
        "TRANSITIONAL": {
            "TREND_FOLLOWING": 0.80, "MOMENTUM": 0.85,
            "BREAKOUT": 0.60, "MEAN_REVERSION": 0.90,
            "VOLUME_CONFIRMATION": 0.90,
        },
        "VOLATILITY_COMPRESSION": {
            "TREND_FOLLOWING": 0.75, "MOMENTUM": 0.75,
            "BREAKOUT": 1.15, "MEAN_REVERSION": 0.90,
            "VOLUME_CONFIRMATION": 1.05,
        },
    }

    def apply(self, strategy, market_regime):
        if not isinstance(strategy, dict) or not isinstance(market_regime, dict):
            return strategy
        regime = str(market_regime.get("regime", "UNKNOWN")).upper()
        if market_regime.get("status") != "OK" or regime not in self.WEIGHTS:
            unchanged = dict(strategy)
            unchanged["strategy_regime"] = {
                "regime": "UNKNOWN",
                "status": "NO_ADJUSTMENT",
                "reason": "Regime unavailable; original strategy output preserved",
            }
            return unchanged

        updated = dict(strategy)
        rows = [dict(item) for item in strategy.get("strategies", [])
                if isinstance(item, dict)]
        weights = self.WEIGHTS[regime]
        for row in rows:
            name = str(row.get("name", "")).upper()
            weight = weights.get(name, 1.0)
            row["regime_weight"] = weight
            row["raw_direction"] = row.get("direction", "WAIT")
            row["raw_long_score"] = float(row.get("long_score", 0) or 0)
            row["raw_short_score"] = float(row.get("short_score", 0) or 0)
            row["long_score"] = int(round(row["raw_long_score"] * weight))
            row["short_score"] = int(round(row["raw_short_score"] * weight))
            reasons = row.setdefault("reasons", [])
            reasons.append(
                "REGIME-ADJUSTED SCORE: "
                f"LONG {row['long_score']} | SHORT {row['short_score']} "
                f"(raw LONG {row['raw_long_score']} | "
                f"raw SHORT {row['raw_short_score']} | weight {weight})"
            )
            if weight == 0:
                reasons.append(f"REGIME FILTER: {name} disabled in {regime}")
            if row["long_score"] > row["short_score"]:
                row["direction"] = "LONG"
                row["score"] = float(row["long_score"])
            elif row["short_score"] > row["long_score"]:
                row["direction"] = "SHORT"
                row["score"] = -float(row["short_score"])
            else:
                row["direction"] = "WAIT"
                row["score"] = 0.0

        FakeBreakoutFilter._reaggregate(updated, rows)
        updated["strategies"] = rows
        updated["strategy_regime"] = {
            "regime": regime,
            "status": "APPLIED",
            "weights": dict(weights),
        }
        # Recompute after regime weighting; diagnostics remain non-decision metadata.
        updated["strategy_ablation"] = evaluate_strategy_ablation(rows)
        return updated
