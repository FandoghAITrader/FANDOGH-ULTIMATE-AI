import unittest

from run_cycle import select_best_four_hour_candidate
from signal_policy import DAILY_TIMEFRAME_MINIMUM_SCORES


class FourHourBestSignalSelectionTests(unittest.TestCase):
    def candidate(self, market, score, direction="LONG", timeframe="4h", **extra):
        return {
            "market": market,
            "signal": direction,
            "quality_score": score,
            "timeframe": timeframe,
            **extra,
        }

    def test_selects_single_highest_quality_candidate_across_btc_and_gold(self):
        btc = self.candidate("BTC/USD", 82.0)
        gold = self.candidate("XAU/USD", 91.0, "SHORT")
        selected = select_best_four_hour_candidate([btc, gold])
        self.assertEqual(selected, gold)

    def test_ignores_one_hour_candidates_for_four_hour_dispatch(self):
        one_hour = self.candidate("XAU/USD", 99.0, timeframe="1h")
        four_hour = self.candidate("BTC/USD", 84.0)
        self.assertEqual(
            select_best_four_hour_candidate([one_hour, four_hour]),
            four_hour,
        )

    def test_does_not_lower_four_hour_quality_threshold(self):
        threshold = DAILY_TIMEFRAME_MINIMUM_SCORES["4h"]
        below = self.candidate("BTC/USD", threshold - 0.01)
        self.assertIsNone(select_best_four_hour_candidate([below]))

    def test_rejects_invalid_scores_and_unsupported_markets(self):
        candidates = [
            self.candidate("BTC/USD", True),
            self.candidate("XAU/USD", float("nan")),
            self.candidate("BTC/USD", 101.0),
            self.candidate("ETH/USD", 99.0),
        ]
        self.assertIsNone(select_best_four_hour_candidate(candidates))

    def test_ties_are_resolved_deterministically(self):
        gold = self.candidate("XAU/USD", 90.0, "SHORT")
        btc = self.candidate("BTC/USD", 90.0, "LONG")
        self.assertEqual(
            select_best_four_hour_candidate([gold, btc]),
            btc,
        )

    def test_empty_or_malformed_candidate_collections_fail_closed(self):
        self.assertIsNone(select_best_four_hour_candidate([]))
        self.assertIsNone(select_best_four_hour_candidate(None))
        self.assertIsNone(select_best_four_hour_candidate([None, "bad"]))


if __name__ == "__main__":
    unittest.main(verbosity=2)
