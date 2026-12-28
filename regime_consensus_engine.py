"""Higher-timeframe regime consensus for PAPER risk adjustment.

The 4h and 1h regimes are the decision anchors. The 15m regime is a
lower-timeframe risk modifier only; it cannot overrule both higher frames.
"""
from __future__ import annotations


class RegimeConsensusEngine:
    REQUIRED_TIMEFRAMES = ("4h", "1h")
    OPTIONAL_TIMEFRAMES = ("15m",)

    @staticmethod
    def _unknown(reason, regimes=None):
        return {
            "status": "UNKNOWN",
            "risk_multiplier": 1.0,
            "reasons": [reason],
            "timeframe_regimes": dict(regimes or {}),
            "required_timeframes": ["4h", "1h"],
            "mode": "PAPER_ONLY",
        }

    @staticmethod
    def _snapshot(value):
        if not isinstance(value, dict) or value.get("status") != "OK":
            return None
        regime = str(value.get("regime", "UNKNOWN")).upper()
        direction = str(value.get("direction", "UNKNOWN")).upper()
        if regime not in {
            "TRENDING", "RANGING", "HIGH_VOLATILITY",
            "TRANSITIONAL", "VOLATILITY_COMPRESSION",
        }:
            return None
        if direction not in {"BULLISH", "BEARISH", "UNKNOWN"}:
            return None
        return {"regime": regime, "direction": direction}

    def analyze(self, timeframe_regimes):
        if not isinstance(timeframe_regimes, dict):
            return self._unknown("REGIME_TIMEFRAME_DATA_UNAVAILABLE")

        snapshots = {}
        for timeframe in (*self.REQUIRED_TIMEFRAMES, *self.OPTIONAL_TIMEFRAMES):
            snapshot = self._snapshot(timeframe_regimes.get(timeframe))
            if snapshot is not None:
                snapshots[timeframe] = snapshot

        missing = [
            timeframe for timeframe in self.REQUIRED_TIMEFRAMES
            if timeframe not in snapshots
        ]
        if missing:
            return self._unknown(
                "HIGHER_TIMEFRAME_REGIME_UNAVAILABLE:" + ",".join(missing),
                snapshots,
            )

        four_hour = snapshots["4h"]
        one_hour = snapshots["1h"]
        multiplier = 1.0
        reasons = []

        high_count = sum(
            snapshot["regime"] == "HIGH_VOLATILITY"
            for snapshot in (four_hour, one_hour)
        )
        if high_count == 2:
            multiplier = min(multiplier, 0.50)
            reasons.append("BOTH_HIGHER_TIMEFRAMES_HIGH_VOLATILITY")
        elif high_count == 1:
            multiplier = min(multiplier, 0.75)
            reasons.append("ONE_HIGHER_TIMEFRAME_HIGH_VOLATILITY")

        if (
            four_hour["regime"] == "TRENDING"
            and one_hour["regime"] == "TRENDING"
            and four_hour["direction"] in {"BULLISH", "BEARISH"}
            and one_hour["direction"] in {"BULLISH", "BEARISH"}
            and four_hour["direction"] != one_hour["direction"]
        ):
            multiplier = min(multiplier, 0.50)
            reasons.append("FOUR_HOUR_ONE_HOUR_TREND_DIRECTION_CONFLICT")
        elif four_hour["regime"] != one_hour["regime"]:
            multiplier = min(multiplier, 0.80)
            reasons.append("FOUR_HOUR_ONE_HOUR_REGIME_MISMATCH")
        elif (
            four_hour["regime"] == "TRENDING"
            and four_hour["direction"] != one_hour["direction"]
        ):
            multiplier = min(multiplier, 0.80)
            reasons.append("HIGHER_TIMEFRAME_DIRECTION_UNCONFIRMED")

        fifteen = snapshots.get("15m")
        if fifteen is not None:
            if fifteen["regime"] == "HIGH_VOLATILITY":
                multiplier = min(multiplier, 0.75)
                reasons.append("FIFTEEN_MINUTE_HIGH_VOLATILITY")
            if (
                four_hour["regime"] == "TRENDING"
                and one_hour["regime"] == "TRENDING"
                and fifteen["regime"] == "TRENDING"
                and fifteen["direction"] in {"BULLISH", "BEARISH"}
                and four_hour["direction"] == one_hour["direction"]
                and fifteen["direction"] != four_hour["direction"]
            ):
                multiplier = min(multiplier, 0.85)
                reasons.append("FIFTEEN_MINUTE_TREND_OPPOSES_HIGHER_TIMEFRAMES")
            if (
                fifteen["regime"] == "VOLATILITY_COMPRESSION"
                and four_hour["regime"] == "TRENDING"
                and one_hour["regime"] == "TRENDING"
            ):
                multiplier = min(multiplier, 0.90)
                reasons.append("LOWER_TIMEFRAME_VOLATILITY_COMPRESSION")

        if not reasons:
            reasons.append("HIGHER_TIMEFRAME_REGIMES_ALIGNED")
        return {
            "status": "ALIGNED" if multiplier == 1.0 else "WATCH",
            "risk_multiplier": round(multiplier, 4),
            "reasons": reasons,
            "timeframe_regimes": snapshots,
            "required_timeframes": ["4h", "1h"],
            "optional_timeframes": ["15m"],
            "mode": "PAPER_ONLY",
        }
