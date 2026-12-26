import unittest

from market_intelligence import MarketIntelligence


class MarketIntelligenceSwingTrendTests(unittest.TestCase):

    def test_higher_high_and_higher_low_is_bullish(self):
        result = MarketIntelligence.classify_swing_trend(
            100.0, 102.0, 90.0, 92.0, 2.0
        )
        self.assertEqual(result, "BULLISH")

    def test_lower_high_and_lower_low_is_bearish(self):
        result = MarketIntelligence.classify_swing_trend(
            102.0, 100.0, 92.0, 90.0, 2.0
        )
        self.assertEqual(result, "BEARISH")

    def test_small_movement_on_both_boundaries_is_ranging(self):
        result = MarketIntelligence.classify_swing_trend(
            100.0, 100.4, 90.0, 90.3, 1.0
        )
        self.assertEqual(result, "RANGING")

    def test_mixed_swing_progression_is_not_mislabeled_as_range(self):
        result = MarketIntelligence.classify_swing_trend(
            100.0, 102.0, 90.0, 89.0, 1.0
        )
        self.assertEqual(result, "MIXED")

    def test_invalid_atr_is_rejected(self):
        with self.assertRaises(ValueError):
            MarketIntelligence.classify_swing_trend(
                100.0, 101.0, 90.0, 91.0, 0.0
            )


if __name__ == "__main__":
    unittest.main(verbosity=2)
