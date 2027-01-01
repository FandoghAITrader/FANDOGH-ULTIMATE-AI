import unittest

from decision_engine import DecisionEngine
from signal_policy import (
    MIN_SIGNAL_SCORE,
    ONE_HOUR_MIN_VALID_TIMEFRAMES,
    FOUR_HOUR_MIN_VALID_TIMEFRAMES,
)
from ultimate_ai import UltimateAI


class SignalPolicyTests(unittest.TestCase):
    def test_all_pipeline_stages_use_one_quality_threshold(self):
        self.assertEqual(MIN_SIGNAL_SCORE, 65.0)
        self.assertEqual(DecisionEngine.SCORE_THRESHOLD, MIN_SIGNAL_SCORE)
        self.assertEqual(UltimateAI.MIN_SIGNAL_SCORE, MIN_SIGNAL_SCORE)

    def test_one_hour_uses_one_directional_context_and_four_hour_keeps_two(self):
        self.assertEqual(ONE_HOUR_MIN_VALID_TIMEFRAMES, 1)
        self.assertEqual(FOUR_HOUR_MIN_VALID_TIMEFRAMES, 2)
        self.assertEqual(
            UltimateAI.ONE_HOUR_MIN_VALID_TIMEFRAMES,
            ONE_HOUR_MIN_VALID_TIMEFRAMES,
        )
        self.assertEqual(
            UltimateAI.FOUR_HOUR_MIN_VALID_TIMEFRAMES,
            FOUR_HOUR_MIN_VALID_TIMEFRAMES,
        )


if __name__ == "__main__":
    unittest.main(verbosity=2)
