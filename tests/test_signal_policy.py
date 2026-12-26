import unittest

from decision_engine import DecisionEngine
from signal_policy import MIN_SIGNAL_SCORE
from ultimate_ai import UltimateAI


class SignalPolicyTests(unittest.TestCase):
    def test_all_pipeline_stages_use_one_quality_threshold(self):
        self.assertEqual(MIN_SIGNAL_SCORE, 65.0)
        self.assertEqual(DecisionEngine.SCORE_THRESHOLD, MIN_SIGNAL_SCORE)
        self.assertEqual(UltimateAI.MIN_SIGNAL_SCORE, MIN_SIGNAL_SCORE)


if __name__ == "__main__":
    unittest.main(verbosity=2)
