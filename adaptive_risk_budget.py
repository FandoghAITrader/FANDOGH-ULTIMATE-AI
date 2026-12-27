"""Conservative adaptive risk scaling for PAPER-only futures signals.

This module scales an already validated portfolio risk allowance. It never
increases the supplied allowance and fails closed when daily-loss telemetry
or regime context is malformed.
"""
import math


class AdaptiveRiskBudget:
    REGIME_MULTIPLIERS = {
        "TRENDING": 1.0,
        "RANGING": 0.75,
        "HIGH_VOLATILITY": 0.50,
        "TRANSITIONAL": 0.65,
        "UNKNOWN": 0.50,
    }

    def __init__(self, regime_multipliers=None, minimum_daily_multiplier=0.25):
        self.regime_multipliers = dict(
            self.REGIME_MULTIPLIERS if regime_multipliers is None
            else regime_multipliers
        )
        if set(self.regime_multipliers) != set(self.REGIME_MULTIPLIERS):
            raise ValueError("Regime multiplier configuration is incomplete")
        for value in self.regime_multipliers.values():
            if isinstance(value, bool):
                raise ValueError("Invalid regime multiplier")
            try:
                number = float(value)
            except (TypeError, ValueError, OverflowError):
                raise ValueError("Invalid regime multiplier")
            if not math.isfinite(number) or not 0 < number <= 1:
                raise ValueError("Regime multipliers must be in (0, 1]")
        if isinstance(minimum_daily_multiplier, bool):
            raise ValueError("Invalid minimum daily multiplier")
        self.minimum_daily_multiplier = float(minimum_daily_multiplier)
        if (
            not math.isfinite(self.minimum_daily_multiplier)
            or not 0 < self.minimum_daily_multiplier <= 1
        ):
            raise ValueError("Minimum daily multiplier must be in (0, 1]")

    @staticmethod
    def _number(value):
        if isinstance(value, bool) or value is None:
            return None
        try:
            number = float(value)
        except (TypeError, ValueError, OverflowError):
            return None
        return number if math.isfinite(number) else None

    def calculate(self, base_risk_amount, market_regime, daily_loss):
        base = self._number(base_risk_amount)
        if base is None or base <= 0:
            return {
                "blocked": True, "reason": "INVALID_BASE_RISK_BUDGET",
                "risk_amount": None, "risk_multiplier": 0.0,
            }
        if not isinstance(market_regime, dict) or not isinstance(daily_loss, dict):
            return {
                "blocked": True, "reason": "RISK_CONTEXT_UNAVAILABLE",
                "risk_amount": None, "risk_multiplier": 0.0,
            }

        regime = str(market_regime.get("regime", "UNKNOWN")).strip().upper()
        if regime not in self.regime_multipliers:
            regime = "UNKNOWN"
        regime_multiplier = float(self.regime_multipliers[regime])

        daily_pnl = self._number(daily_loss.get("daily_pnl"))
        limit_amount = self._number(daily_loss.get("limit_amount"))
        if daily_pnl is None or limit_amount is None or limit_amount <= 0:
            return {
                "blocked": True, "reason": "DAILY_LOSS_TELEMETRY_UNAVAILABLE",
                "risk_amount": None, "risk_multiplier": 0.0,
                "regime": regime,
            }
        if daily_loss.get("blocked") is True:
            return {
                "blocked": True, "reason": daily_loss.get("reason") or "DAILY_LOSS_GUARD_BLOCKED",
                "risk_amount": None, "risk_multiplier": 0.0,
                "regime": regime,
            }

        loss_utilization = min(1.0, max(0.0, -daily_pnl / limit_amount))
        daily_multiplier = max(
            self.minimum_daily_multiplier,
            1.0 - (1.0 - self.minimum_daily_multiplier) * loss_utilization,
        )
        multiplier = min(regime_multiplier, daily_multiplier)
        risk_amount = base * multiplier
        if not math.isfinite(risk_amount) or risk_amount <= 0:
            return {
                "blocked": True, "reason": "INVALID_ADAPTIVE_RISK_AMOUNT",
                "risk_amount": None, "risk_multiplier": 0.0,
                "regime": regime,
            }
        return {
            "blocked": False,
            "reason": None,
            "risk_amount": round(risk_amount, 8),
            "base_risk_amount": round(base, 8),
            "risk_multiplier": round(multiplier, 6),
            "regime_multiplier": regime_multiplier,
            "daily_loss_multiplier": round(daily_multiplier, 6),
            "daily_loss_utilization": round(loss_utilization, 6),
            "regime": regime,
            "mode": "PAPER_ONLY",
        }
