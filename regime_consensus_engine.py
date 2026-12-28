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
            # Missing/invalid higher-timeframe context is not evidence of
            # normal conditions. Apply a conservative PAPER-only haircut.
            "risk_multiplier": 0.75,
            "transition_risk_multiplier": 0.75,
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
        transition_state = str(
            value.get("transition_state", "UNKNOWN")
        ).upper()
        transition_direction = str(
            value.get("transition_direction", "UNKNOWN")
        ).upper()
        transition_strength = str(
            value.get("transition_strength", "UNKNOWN")
        ).upper()
        if transition_direction not in {"BULLISH", "BEARISH", "UNKNOWN"}:
            transition_direction = "UNKNOWN"
        if transition_strength not in {"LOW", "MODERATE", "HIGH", "UNKNOWN"}:
            transition_strength = "UNKNOWN"
        return {
            "regime": regime,
            "direction": direction,
            "transition_state": transition_state,
            "transition_direction": transition_direction,
            "transition_strength": transition_strength,
        }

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

        directional_transitions = {
            "DIRECTIONAL_CROSSOVER_CANDIDATE",
            "RANGE_TO_TREND_EARLY",
            "TREND_STRENGTHENING",
        }
        weakening_transitions = {
            "TREND_WEAKENING", "TREND_EXHAUSTION_WARNING",
        }
        high_frames = (four_hour, one_hour)
        transition_alerts = []
        high_frame_states = [
            snapshot["transition_state"] for snapshot in high_frames
        ]
        if any(state in weakening_transitions for state in high_frame_states):
            transition_alerts.append("HIGHER_TIMEFRAME_TREND_WEAKENING_OR_EXHAUSTION")
        high_frame_directions = [
            snapshot["transition_direction"]
            for snapshot in high_frames
            if snapshot["transition_state"] in directional_transitions
            and snapshot["transition_direction"] in {"BULLISH", "BEARISH"}
        ]
        if (
            len(high_frame_directions) == 2
            and high_frame_directions[0] != high_frame_directions[1]
        ):
            transition_alerts.append("HIGHER_TIMEFRAME_TRANSITION_DIRECTION_CONFLICT")
        if all(
            snapshot["transition_state"] == "COMPRESSION_RELEASE"
            for snapshot in high_frames
        ):
            transition_alerts.append("MULTI_TIMEFRAME_COMPRESSION_RELEASE")
        elif any(
            snapshot["transition_state"] == "COMPRESSION_RELEASE"
            for snapshot in high_frames
        ):
            transition_alerts.append("SINGLE_HIGHER_TIMEFRAME_COMPRESSION_RELEASE")
        if all(
            snapshot["transition_state"] == "TREND_STRENGTHENING"
            for snapshot in high_frames
        ):
            transition_alerts.append("MULTI_TIMEFRAME_TREND_STRENGTHENING")

        fifteen_transition = snapshots.get("15m", {}).get("transition_state")
        if fifteen_transition in weakening_transitions:
            transition_alerts.append("LOWER_TIMEFRAME_TREND_WEAKENING_OR_EXHAUSTION")
        elif fifteen_transition == "COMPRESSION_RELEASE":
            transition_alerts.append("LOWER_TIMEFRAME_COMPRESSION_RELEASE")

        # Transition warnings influence PAPER sizing, not only telemetry.
        # Use the minimum haircut to avoid compounding correlated warnings.
        transition_risk_multiplier = 1.0
        weakening_count = sum(
            state in weakening_transitions for state in high_frame_states
        )
        if weakening_count >= 2:
            transition_risk_multiplier = min(transition_risk_multiplier, 0.60)
            reasons.append("BOTH_HIGHER_TIMEFRAMES_TREND_WEAKENING_OR_EXHAUSTION")
        elif weakening_count == 1:
            transition_risk_multiplier = min(transition_risk_multiplier, 0.80)
            reasons.append("ONE_HIGHER_TIMEFRAME_TREND_WEAKENING_OR_EXHAUSTION")

        if "HIGHER_TIMEFRAME_TRANSITION_DIRECTION_CONFLICT" in transition_alerts:
            transition_risk_multiplier = min(transition_risk_multiplier, 0.65)
            reasons.append("HIGHER_TIMEFRAME_TRANSITION_CONFLICT_RISK_HAIRCUT")

        # A volatility release is a regime hand-off, not yet proof of a
        # stable breakout. Reduce PAPER exposure until price action confirms.
        compression_release_count = sum(
            state == "COMPRESSION_RELEASE" for state in high_frame_states
        )
        if compression_release_count == 2:
            transition_risk_multiplier = min(transition_risk_multiplier, 0.85)
            reasons.append("BOTH_HIGHER_TIMEFRAMES_COMPRESSION_RELEASE_RISK_HAIRCUT")
        elif compression_release_count == 1:
            transition_risk_multiplier = min(transition_risk_multiplier, 0.90)
            reasons.append("ONE_HIGHER_TIMEFRAME_COMPRESSION_RELEASE_RISK_HAIRCUT")

        # Early directional changes are useful to detect, but one isolated
        # timeframe crossover should not be sized like an established trend.
        early_states = {
            "DIRECTIONAL_CROSSOVER_CANDIDATE", "RANGE_TO_TREND_EARLY",
        }
        early_directions = [
            snapshot["transition_direction"]
            for snapshot in high_frames
            if snapshot["transition_state"] in early_states
            and snapshot["transition_direction"] in {"BULLISH", "BEARISH"}
        ]
        if len(early_directions) == 2 and early_directions[0] == early_directions[1]:
            transition_risk_multiplier = min(transition_risk_multiplier, 0.90)
            reasons.append("BOTH_HIGHER_TIMEFRAMES_EARLY_TREND_RISK_HAIRCUT")
        elif len(early_directions) == 1:
            transition_risk_multiplier = min(transition_risk_multiplier, 0.95)
            reasons.append("SINGLE_HIGHER_TIMEFRAME_EARLY_TREND_RISK_HAIRCUT")

        if fifteen_transition in weakening_transitions:
            transition_risk_multiplier = min(transition_risk_multiplier, 0.90)
            reasons.append("LOWER_TIMEFRAME_TREND_WEAKENING_RISK_HAIRCUT")

        final_risk_multiplier = min(multiplier, transition_risk_multiplier)
        transition_consensus_status = (
            "WATCH" if transition_alerts else "NO_CONFIRMED_ALERT"
        )
        timeframe_transitions = {
            timeframe: {
                "state": snapshot["transition_state"],
                "direction": snapshot["transition_direction"],
                "strength": snapshot["transition_strength"],
            }
            for timeframe, snapshot in snapshots.items()
        }
        return {
            "status": "ALIGNED" if final_risk_multiplier == 1.0 else "WATCH",
            "transition_consensus_status": transition_consensus_status,
            "transition_alerts": transition_alerts,
            "timeframe_transitions": timeframe_transitions,
            "risk_multiplier": round(final_risk_multiplier, 4),
            "transition_risk_multiplier": round(transition_risk_multiplier, 4),
            "reasons": reasons,
            "timeframe_regimes": snapshots,
            "required_timeframes": ["4h", "1h"],
            "optional_timeframes": ["15m"],
            "mode": "PAPER_ONLY",
        }
