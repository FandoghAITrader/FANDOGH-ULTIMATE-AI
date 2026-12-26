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

    def test_extremely_weak_adx_below_hard_floor_is_blocked(self):
        indicators = dict(self.indicators, adx=7.99)
        result = self.analyze(indicators=indicators)
        self.assertEqual(result["direction"], "NONE")
        self.assertEqual(result["status"], "RANGE_FILTER")

    def test_low_adx_above_hard_floor_is_scored_instead_of_hard_blocked(self):
        indicators = dict(self.indicators, adx=8.64)
        result = self.analyze(indicators=indicators)
        self.assertNotEqual(result["status"], "RANGE_FILTER")
        self.assertIn("adx", result["score_breakdown"])
        self.assertLess(result["score_breakdown"]["adx"]["factor"], 0.30)

    def test_adx_quality_score_increases_monotonically(self):
        scores = []
        for adx in (8.64, 12.0, 16.0, 25.0):
            indicators = dict(self.indicators, adx=adx)
            result = self.analyze(indicators=indicators)
            scores.append(result["score_breakdown"]["adx"]["factor"])
        self.assertEqual(scores, sorted(scores))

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


if __name__ == "__main__":
    unittest.main(verbosity=2)
