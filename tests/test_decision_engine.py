import unittest

from decision_engine import DecisionEngine


class DecisionEngineTests(unittest.TestCase):

    def setUp(self):
        self.engine = DecisionEngine(
            minimum_strategy_votes=1,
            minimum_timeframe_votes=2,
        )

        self.indicators = {
            "price": 100.0,
            "ema20": 99.0,
            "ema50": 98.0,
            "ema200": 95.0,
            "atr": 1.0,
            "adx": 25.0,
            "rsi": 58.0,
            "macd_histogram": 0.5,
            "plus_di": 30.0,
            "minus_di": 15.0,
        }

        self.strategy = {
            "signal": "LONG",
            "long_score": 6,
            "short_score": 0,
            "long_votes": 3,
            "short_votes": 0,
        }

        self.structure = {
            "trend": "BULLISH",
            "structure": "BULLISH",
        }

        self.timeframes = {
            "timeframes": {
                "5m": {"trend": "BULLISH"},
                "15m": {"trend": "BULLISH"},
                "1h": {"trend": "BULLISH"},
                "4h": {"trend": "BULLISH"},
            }
        }

    def analyze(self, **overrides):
        args = {
            "indicators": dict(self.indicators),
            "strategy": dict(self.strategy),
            "market_structure": dict(self.structure),
            "liquidity": {},
            "order_blocks": {},
            "multi_timeframe": {
                "timeframes": {
                    key: dict(value)
                    for key, value in self.timeframes["timeframes"].items()
                }
            },
        }

        args.update(overrides)
        return self.engine.analyze(**args)

    def test_aligned_bullish_setup_passes_with_production_thresholds(self):
        result = self.analyze()
        self.assertEqual(result["direction"], "LONG")
        self.assertEqual(result["status"], "PAPER_SIGNAL_CANDIDATE")
        self.assertEqual(
            result["confidence_type"],
            "CONFIRMATION_SCORE_NOT_PROBABILITY",
        )

    def test_opposing_trend_regime_reduces_strategy_quality(self):
        baseline = self.analyze()
        opposed = self.analyze(
            market_regime={
                "status": "OK",
                "regime": "TRENDING",
                "direction": "BEARISH",
            }
        )
        self.assertEqual(baseline["direction"], "LONG")
        self.assertEqual(opposed["direction"], "LONG")
        self.assertLess(
            opposed["score_breakdown"]["strategy"]["factor"],
            baseline["score_breakdown"]["strategy"]["factor"],
        )
        self.assertEqual(
            opposed["score_breakdown"]["market_regime"]["factor"],
            0.70,
        )

    def test_high_volatility_regime_reduces_strategy_quality(self):
        baseline = self.analyze()
        volatile = self.analyze(
            market_regime={
                "status": "OK",
                "regime": "HIGH_VOLATILITY",
                "direction": "UNKNOWN",
            }
        )
        self.assertLess(
            volatile["confidence"],
            baseline["confidence"],
        )
        self.assertEqual(
            volatile["score_breakdown"]["market_regime"]["factor"],
            0.75,
        )

    def test_volatility_compression_keeps_directional_conviction_cautious(self):
        baseline = self.analyze()
        compressed = self.analyze(
            market_regime={
                "status": "OK",
                "regime": "VOLATILITY_COMPRESSION",
                "direction": "UNKNOWN",
            }
        )
        self.assertEqual(compressed["direction"], "LONG")
        self.assertLess(compressed["confidence"], baseline["confidence"])
        self.assertEqual(
            compressed["score_breakdown"]["market_regime"]["factor"],
            0.90,
        )

    def test_missing_regime_context_preserves_existing_score(self):
        baseline = self.analyze()
        explicit_unknown = self.analyze(
            market_regime={
                "status": "INSUFFICIENT_DATA",
                "regime": "UNKNOWN",
                "direction": "UNKNOWN",
            }
        )
        self.assertEqual(
            explicit_unknown["confidence"],
            baseline["confidence"],
        )

    def test_very_weak_adx_is_blocked(self):
        indicators = dict(self.indicators, adx=8.64)
        result = self.analyze(indicators=indicators)
        self.assertEqual(result["direction"], "NONE")
        self.assertEqual(result["status"], "RANGE_FILTER")
        self.assertTrue(
            any("ADX 8.64" in reason for reason in result["reasons"])
        )
        self.assertTrue(
            any("minimum 16.00" in reason for reason in result["reasons"])
        )

    def test_missing_indicator_is_rejected(self):
        indicators = dict(self.indicators)
        indicators.pop("plus_di")
        result = self.analyze(indicators=indicators)
        self.assertEqual(result["status"], "INVALID_DATA")

    def test_single_directional_strategy_vote_can_pass_with_strong_confluence(self):
        strategy = dict(self.strategy, long_votes=1)
        result = self.analyze(strategy=strategy)
        self.assertEqual(result["direction"], "LONG")
        self.assertEqual(result["status"], "PAPER_SIGNAL_CANDIDATE")

    def test_two_strategy_votes_can_pass_when_other_filters_align(self):
        strategy = dict(self.strategy, long_votes=2)
        result = self.analyze(strategy=strategy)
        self.assertEqual(result["direction"], "LONG")
        self.assertEqual(result["status"], "PAPER_SIGNAL_CANDIDATE")

    def test_tied_strategy_votes_can_pass_with_clear_score_dominance(self):
        strategy = dict(
            self.strategy,
            long_score=4,
            short_score=2,
            long_votes=1,
            short_votes=1,
        )
        result = self.analyze(strategy=strategy)
        self.assertEqual(result["direction"], "LONG")
        self.assertEqual(result["status"], "PAPER_SIGNAL_CANDIDATE")

    def test_tied_strategy_votes_without_score_dominance_are_blocked(self):
        strategy = dict(
            self.strategy,
            long_score=3,
            short_score=2,
            long_votes=1,
            short_votes=1,
        )
        result = self.analyze(strategy=strategy)
        self.assertEqual(result["direction"], "NONE")
        self.assertEqual(result["status"], "STRATEGY_VOTE_CONFLICT")

    def test_zero_strategy_votes_are_blocked(self):
        strategy = dict(self.strategy, long_votes=0)
        result = self.analyze(strategy=strategy)
        self.assertEqual(result["direction"], "NONE")
        self.assertEqual(result["status"], "INSUFFICIENT_STRATEGY_VOTES")

    def test_ranging_structure_is_blocked(self):
        structure = {
            "trend": "RANGING",
            "structure": "RANGING",
        }
        result = self.analyze(market_structure=structure)
        self.assertEqual(result["status"], "RANGE_STRUCTURE")

    def test_mixed_structure_is_scored_instead_of_hard_blocked(self):
        structure = {
            "trend": "MIXED",
            "structure": "MIXED",
        }
        result = self.analyze(market_structure=structure)
        self.assertNotEqual(result["status"], "RANGE_STRUCTURE")
        self.assertEqual(result["direction"], "LONG")
        self.assertEqual(result["status"], "PAPER_SIGNAL_CANDIDATE")
        self.assertEqual(
            result["score_breakdown"]["structure"]["factor"],
            0.50,
        )

    def test_opposing_structure_evidence_is_scored_not_automatically_blocked(self):
        structure = {
            "trend": "BULLISH",
            "structure": "BEARISH_BOS",
        }
        result = self.analyze(market_structure=structure)
        self.assertEqual(result["direction"], "LONG")
        self.assertEqual(result["status"], "PAPER_SIGNAL_CANDIDATE")
        self.assertLess(result["score_breakdown"]["structure"]["factor"], 1.0)

    def test_short_is_blocked_when_structure_break_is_bullish(self):
        structure = {
            "trend": "BEARISH",
            "structure": "BULLISH_BOS",
        }

        result = self.analyze(
            strategy={
                **self.strategy,
                "signal": "SHORT",
                "long_score": 0,
                "short_score": 6,
                "long_votes": 0,
                "short_votes": 3,
            },
            market_structure=structure,
            indicators={
                **self.indicators,
                "price": 90.0,
                "ema20": 91.0,
                "ema50": 92.0,
                "ema200": 95.0,
                "rsi": 42.0,
                "macd_histogram": -0.5,
                "plus_di": 15.0,
                "minus_di": 30.0,
            },
            multi_timeframe={
                "timeframes": {
                    "1h": {"trend": "BEARISH"},
                    "4h": {"trend": "BEARISH"},
                }
            },
        )

        self.assertEqual(result["direction"], "SHORT")
        self.assertEqual(result["status"], "PAPER_SIGNAL_CANDIDATE")
        self.assertLess(result["score_breakdown"]["structure"]["factor"], 1.0)

    def test_timeframe_conflict_is_scored_when_one_higher_timeframe_agrees(self):
        timeframes = {
            "timeframes": {
                "5m": {"trend": "BULLISH"},
                "15m": {"trend": "BULLISH"},
                "1h": {"trend": "BULLISH"},
                "4h": {"trend": "BEARISH"},
            }
        }
        result = self.analyze(multi_timeframe=timeframes)
        self.assertEqual(result["direction"], "LONG")
        self.assertEqual(result["status"], "PAPER_SIGNAL_CANDIDATE")
        self.assertLess(result["score_breakdown"]["mtf"]["factor"], 1.0)

    def test_both_higher_timeframes_opposing_are_still_blocked(self):
        timeframes = {
            "timeframes": {
                "1h": {"trend": "BEARISH"},
                "4h": {"trend": "BEARISH"},
            }
        }
        result = self.analyze(multi_timeframe=timeframes)
        self.assertEqual(result["direction"], "NONE")
        self.assertEqual(result["status"], "INSUFFICIENT_TIMEFRAMES")

    def test_short_setup_passes_symmetrically(self):
        result = self.analyze(
            strategy={
                **self.strategy,
                "signal": "SHORT",
                "long_score": 0,
                "short_score": 6,
                "long_votes": 0,
                "short_votes": 1,
            },
            market_structure={
                "trend": "BEARISH",
                "structure": "BEARISH",
            },
            indicators={
                **self.indicators,
                "price": 90.0,
                "ema20": 91.0,
                "ema50": 92.0,
                "ema200": 95.0,
                "rsi": 42.0,
                "macd_histogram": -0.5,
                "plus_di": 15.0,
                "minus_di": 30.0,
            },
            multi_timeframe={
                "timeframes": {
                    "1h": {"trend": "BEARISH"},
                    "4h": {"trend": "BEARISH"},
                }
            },
        )
        self.assertEqual(result["direction"], "SHORT")
        self.assertEqual(result["status"], "PAPER_SIGNAL_CANDIDATE")



    def test_confirmed_bullish_reversal_receives_structure_quality_bonus(self):
        structure = {
            "trend": "BEARISH",
            "market_trend": "BEARISH",
            "structure": "BULLISH_BOS",
            "structure_event": "CHOCH_BULLISH",
            "liquidity_sweep": "LOW_SWEEP",
            "entry_confirmation_reason": (
                "15M_REVERSAL_CONFIRMED_BY_CHOCH_BULLISH_AND_LOW_SWEEP_AND_5M"
            ),
        }
        liquidity = {
            "liquidity_sweep": "LOW_SWEEP",
            "relative_volume": 1.8,
        }
        result = self.analyze(
            market_structure=structure,
            liquidity=liquidity,
        )
        self.assertEqual(result["direction"], "LONG")
        self.assertTrue(
            result["score_breakdown"]["reversal_confirmation"]["confirmed"]
        )
        self.assertEqual(result["score_breakdown"]["structure"]["factor"], 0.9)
        self.assertTrue(
            any("Reversal quality bonus" in reason for reason in result["reasons"])
        )

    def test_confirmed_bearish_reversal_receives_symmetric_structure_bonus(self):
        structure = {
            "trend": "BULLISH",
            "market_trend": "BULLISH",
            "structure": "BEARISH_BOS",
            "structure_event": "CHOCH_BEARISH",
            "liquidity_sweep": "HIGH_SWEEP",
            "entry_confirmation_reason": (
                "15M_REVERSAL_CONFIRMED_BY_CHOCH_BEARISH_AND_HIGH_SWEEP_AND_5M"
            ),
        }
        liquidity = {
            "liquidity_sweep": "HIGH_SWEEP",
            "relative_volume": 1.8,
        }
        result = self.analyze(
            strategy={
                **self.strategy,
                "signal": "SHORT",
                "long_score": 0,
                "short_score": 6,
                "long_votes": 0,
                "short_votes": 3,
            },
            market_structure=structure,
            liquidity=liquidity,
            indicators={
                **self.indicators,
                "price": 90.0,
                "ema20": 91.0,
                "ema50": 92.0,
                "ema200": 95.0,
                "rsi": 42.0,
                "macd_histogram": -0.5,
                "plus_di": 15.0,
                "minus_di": 30.0,
            },
            multi_timeframe={
                "timeframes": {
                    "1h": {"trend": "BEARISH"},
                    "4h": {"trend": "BEARISH"},
                }
            },
        )
        self.assertEqual(result["direction"], "SHORT")
        self.assertTrue(
            result["score_breakdown"]["reversal_confirmation"]["confirmed"]
        )
        self.assertEqual(result["score_breakdown"]["structure"]["factor"], 0.9)

    def test_choch_without_validated_entry_trigger_does_not_receive_bonus(self):
        structure = {
            "trend": "BEARISH",
            "market_trend": "BEARISH",
            "structure": "BULLISH_BOS",
            "structure_event": "CHOCH_BULLISH",
            "liquidity_sweep": "LOW_SWEEP",
        }
        result = self.analyze(
            market_structure=structure,
            liquidity={
                "liquidity_sweep": "LOW_SWEEP",
                "relative_volume": 1.8,
            },
        )
        self.assertFalse(
            result["score_breakdown"]["reversal_confirmation"]["confirmed"]
        )
        self.assertEqual(result["score_breakdown"]["structure"]["factor"], 0.55)

    def test_aligned_sweep_quality_increases_with_relative_volume(self):
        ordinary = self.analyze(
            liquidity={
                "liquidity_sweep": "LOW_SWEEP",
                "relative_volume": 1.0,
            }
        )
        strong = self.analyze(
            liquidity={
                "liquidity_sweep": "LOW_SWEEP",
                "relative_volume": 2.0,
            }
        )
        self.assertEqual(
            ordinary["score_breakdown"]["liquidity"]["factor"],
            0.5,
        )
        self.assertEqual(
            strong["score_breakdown"]["liquidity"]["factor"],
            1.0,
        )
        self.assertGreater(strong["confidence"], ordinary["confidence"])
        ordinary_raw = ordinary["score_breakdown"]["raw_weighted_score"]["points"]
        strong_raw = strong["score_breakdown"]["raw_weighted_score"]["points"]
        ordinary_multiplier = ordinary["score_breakdown"]["independent_evidence"]["factor"]
        strong_multiplier = strong["score_breakdown"]["independent_evidence"]["factor"]
        expected_delta = (
            strong_raw * strong_multiplier
            - ordinary_raw * ordinary_multiplier
        )
        self.assertAlmostEqual(
            strong["confidence"] - ordinary["confidence"],
            expected_delta,
            places=1,
        )

    def test_aligned_sweep_without_volume_data_is_not_fully_confirmed(self):
        result = self.analyze(
            liquidity={"liquidity_sweep": "LOW_SWEEP"}
        )
        self.assertEqual(
            result["score_breakdown"]["liquidity"]["factor"],
            0.5,
        )
        self.assertTrue(
            any("no valid relative-volume" in reason for reason in result["reasons"])
        )

    def test_opposing_sweep_remains_a_penalty(self):
        result = self.analyze(
            liquidity={
                "liquidity_sweep": "HIGH_SWEEP",
                "relative_volume": 3.0,
            }
        )
        self.assertEqual(
            result["score_breakdown"]["liquidity"]["factor"],
            0.2,
        )



    def test_independent_evidence_gate_reports_breadth_and_applies_haircut(self):
        result = self.analyze()
        evidence = result["score_breakdown"]["independent_evidence"]
        self.assertEqual(evidence["count"], 2)
        self.assertEqual(evidence["available"], 4)
        self.assertEqual(evidence["factor"], 0.90)
        self.assertLess(
            result["confidence"],
            result["score_breakdown"]["raw_weighted_score"]["points"],
        )

    def test_four_independent_evidence_families_avoid_diversity_haircut(self):
        result = self.analyze(
            liquidity={
                "liquidity_sweep": "LOW_SWEEP",
                "relative_volume": 2.0,
            },
            order_blocks={
                "nearest_demand": {"low": 99.8, "high": 100.2},
            },
        )
        evidence = result["score_breakdown"]["independent_evidence"]
        self.assertEqual(evidence["count"], 4)
        self.assertEqual(evidence["factor"], 1.0)

    def test_correlated_indicator_strength_alone_does_not_increase_evidence_breadth(self):
        result = self.analyze(
            indicators={
                **self.indicators,
                "adx": 45.0,
                "rsi": 62.0,
                "macd_histogram": 1.5,
                "plus_di": 42.0,
                "minus_di": 8.0,
            }
        )
        evidence = result["score_breakdown"]["independent_evidence"]
        self.assertEqual(evidence["count"], 2)
        self.assertEqual(evidence["factor"], 0.90)

if __name__ == "__main__":
    unittest.main(verbosity=2)
