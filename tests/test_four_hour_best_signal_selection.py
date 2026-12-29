import unittest

from run_cycle import filter_four_hour_candidates


class FourHourCandidatePoolTests(unittest.TestCase):
    def candidate(self, market, score, timeframe="4h", **extra):
        return {
            "market": market,
            "signal": "LONG",
            "quality_score": score,
            "timeframe": timeframe,
            **extra,
        }

    def test_keeps_all_four_hour_candidates_for_shared_ranker(self):
        btc = self.candidate("BTC/USD", 91.0)
        gold = self.candidate("XAU/USD", 84.0)
        result = filter_four_hour_candidates([btc, gold])
        self.assertEqual(result, [btc, gold])

    def test_excludes_one_hour_candidates(self):
        four_hour = self.candidate("BTC/USD", 88.0)
        one_hour = self.candidate("XAU/USD", 99.0, timeframe="1h")
        self.assertEqual(filter_four_hour_candidates([four_hour, one_hour]), [four_hour])

    def test_preserves_watch_only_top_candidate_and_lower_ranked_fallback(self):
        watch_only = self.candidate("BTC/USD", 95.0, watch_only=True)
        fallback = self.candidate("XAU/USD", 89.0)
        self.assertEqual(
            filter_four_hour_candidates([watch_only, fallback]),
            [watch_only, fallback],
        )

    def test_does_not_prejudge_quality_or_market_validation(self):
        # The downstream shared dispatcher owns score and market validation.
        low_score = self.candidate("BTC/USD", 20.0)
        unsupported = self.candidate("ETH/USD", 99.0)
        self.assertEqual(
            filter_four_hour_candidates([low_score, unsupported]),
            [low_score, unsupported],
        )

    def test_empty_and_malformed_inputs_fail_closed(self):
        self.assertEqual(filter_four_hour_candidates([]), [])
        self.assertEqual(filter_four_hour_candidates(None), [])
        self.assertEqual(filter_four_hour_candidates([None, "bad"]), [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
