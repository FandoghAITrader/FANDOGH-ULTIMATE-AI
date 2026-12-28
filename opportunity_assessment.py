"""Read-only unified opportunity evidence for PAPER perpetual signals.

This score is diagnostic telemetry only. It never approves/rejects a signal,
changes risk, or creates/updates an order.
"""
import math


class OpportunityAssessmentEngine:
    WEIGHTS = {
        "liquidity": 0.30,
        "regime": 0.40,
        "execution_cost": 0.30,
    }
    MODE = "PAPER_ONLY"

    @staticmethod
    def _number(value):
        if isinstance(value, bool) or value is None:
            return None
        try:
            number = float(value)
        except (TypeError, ValueError, OverflowError):
            return None
        return number if math.isfinite(number) else None

    @classmethod
    def _liquidity(cls, direction, liquidity):
        if not isinstance(liquidity, dict) or liquidity.get("status") != "OK":
            return {"status": "UNAVAILABLE", "score": None, "reason": "LIQUIDITY_DATA_UNAVAILABLE"}
        sweep = str(liquidity.get("liquidity_sweep", "NONE")).upper()
        if sweep == "NONE":
            return {"status": "UNAVAILABLE", "score": None, "reason": "NO_DIRECTIONAL_SWEEP"}
        if sweep == "BOTH_SWEEP":
            return {"status": "UNAVAILABLE", "score": None, "reason": "AMBIGUOUS_BOTH_SIDES"}
        expected_direction = "SHORT" if sweep == "HIGH_SWEEP" else "LONG" if sweep == "LOW_SWEEP" else None
        if expected_direction is None:
            return {"status": "UNAVAILABLE", "score": None, "reason": "UNKNOWN_SWEEP_TYPE"}
        quality = str(liquidity.get("sweep_quality", "UNAVAILABLE")).upper()
        quality_scores = {
            "STRONG_CONFIRMED": 100.0,
            "MODERATE_CONFIRMED": 75.0,
            "PENDING_VOLUME_CONFIRMATION": 45.0,
            "UNCONFIRMED_VOLUME": 35.0,
            "WEAK_RECLAIM": 20.0,
        }
        if quality not in quality_scores:
            return {"status": "UNAVAILABLE", "score": None, "reason": "SWEEP_QUALITY_UNAVAILABLE"}
        aligned = direction == expected_direction
        score = quality_scores[quality] if aligned else 0.0
        return {
            "status": "OK",
            "score": score,
            "reason": "DIRECTION_ALIGNED_" + quality if aligned else "SWEEP_OPPOSES_SIGNAL",
            "sweep": sweep,
            "sweep_quality": quality,
        }

    @classmethod
    def _regime(cls, direction, regime_consensus):
        if not isinstance(regime_consensus, dict):
            return {"status": "UNAVAILABLE", "score": None, "reason": "REGIME_CONSENSUS_MISSING"}
        snapshots = regime_consensus.get("timeframe_regimes")
        if not isinstance(snapshots, dict):
            return {"status": "UNAVAILABLE", "score": None, "reason": "REGIME_SNAPSHOTS_MISSING"}
        expected = "BULLISH" if direction == "LONG" else "BEARISH"
        observed = []
        for timeframe in ("4h", "1h"):
            snapshot = snapshots.get(timeframe)
            if not isinstance(snapshot, dict):
                return {"status": "UNAVAILABLE", "score": None, "reason": "HIGHER_TIMEFRAME_REGIME_MISSING"}
            observed.append(str(snapshot.get("direction", "UNKNOWN")).upper())
        valid = [value for value in observed if value in {"BULLISH", "BEARISH"}]
        if len(valid) != 2:
            return {"status": "UNAVAILABLE", "score": None, "reason": "DIRECTIONAL_REGIME_EVIDENCE_INCOMPLETE"}
        matches = sum(value == expected for value in valid)
        score = 100.0 if matches == 2 else 50.0 if matches == 1 else 0.0
        return {
            "status": "OK",
            "score": score,
            "reason": "BOTH_HIGHER_TIMEFRAMES_ALIGNED" if matches == 2 else "MIXED_HIGHER_TIMEFRAME_DIRECTION" if matches == 1 else "BOTH_HIGHER_TIMEFRAMES_OPPOSE_SIGNAL",
            "timeframe_directions": {"4h": observed[0], "1h": observed[1]},
        }

    @classmethod
    def _execution_cost(cls, execution_cost):
        if not isinstance(execution_cost, dict) or execution_cost.get("entry_quote_status") != "OK":
            return {"status": "UNAVAILABLE", "score": None, "reason": "FRESH_ENTRY_QUOTE_UNAVAILABLE"}
        spread_atr = cls._number(execution_cost.get("entry_spread_atr"))
        raw_adverse_atr = execution_cost.get("entry_adverse_vs_plan_atr")
        adverse_atr = cls._number(raw_adverse_atr)
        if spread_atr is None or spread_atr < 0:
            return {"status": "UNAVAILABLE", "score": None, "reason": "SPREAD_ATR_UNAVAILABLE"}
        if raw_adverse_atr is not None and adverse_atr is None:
            return {"status": "UNAVAILABLE", "score": None, "reason": "INVALID_ADVERSE_ATR"}
        if adverse_atr is None:
            return {"status": "UNAVAILABLE", "score": None, "reason": "ADVERSE_ATR_UNAVAILABLE"}
        if adverse_atr < 0:
            return {"status": "UNAVAILABLE", "score": None, "reason": "INVALID_ADVERSE_ATR"}
        normalized_cost = max(spread_atr, adverse_atr)
        if normalized_cost <= 0.02:
            score = 100.0
        elif normalized_cost <= 0.05:
            score = 85.0
        elif normalized_cost <= 0.10:
            score = 65.0
        elif normalized_cost <= 0.20:
            score = 35.0
        else:
            score = 0.0
        return {
            "status": "OK",
            "score": score,
            "reason": "COST_WITHIN_DIAGNOSTIC_BAND",
            "spread_atr": spread_atr,
            "adverse_vs_plan_atr": adverse_atr,
            "normalized_cost_atr": round(normalized_cost, 8),
        }

    def evaluate(self, direction, liquidity, regime_consensus, execution_cost):
        if direction not in {"LONG", "SHORT"}:
            return {
                "engine": "UNIFIED_PAPER_OPPORTUNITY_ASSESSMENT_V1",
                "mode": self.MODE,
                "status": "INVALID_DIRECTION",
                "score": None,
                "coverage": 0.0,
                "components": {},
                "read_only": True,
                "signal_impact": False,
                "live_orders": False,
            }
        components = {
            "liquidity": self._liquidity(direction, liquidity),
            "regime": self._regime(direction, regime_consensus),
            "execution_cost": self._execution_cost(execution_cost),
        }
        available = {
            name: result for name, result in components.items()
            if result.get("status") == "OK" and self._number(result.get("score")) is not None
        }
        coverage = len(available) / len(self.WEIGHTS)
        # Do not publish a composite score from partial evidence.
        score = None
        status = "UNAVAILABLE" if not available else "PARTIAL"
        if len(available) == len(self.WEIGHTS):
            score = round(sum(
                float(available[name]["score"]) * weight
                for name, weight in self.WEIGHTS.items()
            ), 2)
            status = "COMPLETE"
        return {
            "engine": "UNIFIED_PAPER_OPPORTUNITY_ASSESSMENT_V1",
            "mode": self.MODE,
            "status": status,
            "score": score,
            "scale": "0_TO_100_DIAGNOSTIC_ONLY",
            "coverage": round(coverage, 4),
            "available_components": sorted(available),
            "component_weights": dict(self.WEIGHTS),
            "components": components,
            "read_only": True,
            "signal_impact": False,
            "automatic_adaptation": False,
            "live_orders": False,
            "policy": "Descriptive PAPER evidence only; never gates signals or changes risk, sizing, thresholds, or order state.",
        }
