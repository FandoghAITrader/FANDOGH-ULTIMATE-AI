import pytest

from opportunity_assessment import OpportunityAssessmentEngine


def evidence(direction="LONG", sweep="LOW_SWEEP", quality="STRONG_CONFIRMED",
             four_hour="BULLISH", one_hour="BULLISH", spread=0.01, adverse=0.01):
    liquidity = {
        "status": "OK",
        "liquidity_sweep": sweep,
        "sweep_quality": quality,
    }
    regime = {
        "status": "ALIGNED",
        "timeframe_regimes": {
            "4h": {"direction": four_hour},
            "1h": {"direction": one_hour},
        },
    }
    cost = {
        "entry_quote_status": "OK",
        "entry_spread_atr": spread,
        "entry_adverse_vs_plan_atr": adverse,
    }
    return direction, liquidity, regime, cost


def test_complete_assessment_is_weighted_and_read_only():
    engine = OpportunityAssessmentEngine()
    result = engine.evaluate(*evidence())

    assert result["status"] == "COMPLETE"
    assert result["score"] == 100.0
    assert result["coverage"] == 1.0
    assert result["read_only"] is True
    assert result["signal_impact"] is False
    assert result["live_orders"] is False


def test_opposing_liquidity_sweep_scores_zero_without_reversing_signal():
    engine = OpportunityAssessmentEngine()
    args = evidence(direction="LONG", sweep="HIGH_SWEEP")
    result = engine.evaluate(*args)

    assert result["components"]["liquidity"]["score"] == 0.0
    assert result["status"] == "COMPLETE"


def test_partial_evidence_never_publishes_composite_score():
    engine = OpportunityAssessmentEngine()
    direction, liquidity, regime, cost = evidence()
    cost["entry_quote_status"] = "STALE_OR_FUTURE_BOOK"

    result = engine.evaluate(direction, liquidity, regime, cost)

    assert result["status"] == "PARTIAL"
    assert result["score"] is None
    assert result["coverage"] == pytest.approx(2 / 3)


def test_missing_sweep_is_not_misclassified_as_bearish_or_bullish():
    engine = OpportunityAssessmentEngine()
    direction, liquidity, regime, cost = evidence()
    liquidity["liquidity_sweep"] = "NONE"

    result = engine.evaluate(direction, liquidity, regime, cost)

    assert result["components"]["liquidity"]["score"] is None
    assert result["score"] is None
    assert result["status"] == "PARTIAL"


def test_conflicting_higher_timeframes_are_neutral_not_directional():
    engine = OpportunityAssessmentEngine()
    direction, liquidity, regime, cost = evidence(one_hour="BEARISH")

    result = engine.evaluate(direction, liquidity, regime, cost)

    assert result["components"]["regime"]["score"] == 50.0
    assert result["score"] == 80.0


def test_invalid_direction_fails_closed():
    result = OpportunityAssessmentEngine().evaluate(
        "WAIT", {}, {}, {}
    )

    assert result["status"] == "INVALID_DIRECTION"
    assert result["score"] is None
    assert result["signal_impact"] is False


def test_invalid_execution_cost_is_unavailable():
    engine = OpportunityAssessmentEngine()
    direction, liquidity, regime, cost = evidence()
    cost["entry_spread_atr"] = float("nan")

    result = engine.evaluate(direction, liquidity, regime, cost)

    assert result["components"]["execution_cost"]["status"] == "UNAVAILABLE"
    assert result["score"] is None


def test_invalid_adverse_cost_is_not_silently_ignored():
    engine = OpportunityAssessmentEngine()
    direction, liquidity, regime, cost = evidence()
    cost["entry_adverse_vs_plan_atr"] = float("nan")

    result = engine.evaluate(direction, liquidity, regime, cost)

    assert result["components"]["execution_cost"]["status"] == "UNAVAILABLE"
    assert result["components"]["execution_cost"]["reason"] == "INVALID_ADVERSE_ATR"
    assert result["score"] is None
