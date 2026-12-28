import unittest

from regime_consensus_engine import RegimeConsensusEngine


class RegimeConsensusEngineTests(unittest.TestCase):
    def setUp(self):
        self.engine = RegimeConsensusEngine()

    @staticmethod
    def regime(name="TRENDING", direction="BULLISH"):
        return {"status": "OK", "regime": name, "direction": direction}

    def test_aligned_higher_timeframes_keep_full_risk(self):
        result = self.engine.analyze({
            "4h": self.regime(),
            "1h": self.regime(),
            "15m": self.regime(),
        })
        self.assertEqual(result["status"], "ALIGNED")
        self.assertEqual(result["risk_multiplier"], 1.0)

    def test_opposing_four_hour_and_one_hour_trends_cut_risk(self):
        result = self.engine.analyze({
            "4h": self.regime("TRENDING", "BULLISH"),
            "1h": self.regime("TRENDING", "BEARISH"),
        })
        self.assertEqual(result["status"], "WATCH")
        self.assertEqual(result["risk_multiplier"], 0.5)
        self.assertIn(
            "FOUR_HOUR_ONE_HOUR_TREND_DIRECTION_CONFLICT",
            result["reasons"],
        )

    def test_high_volatility_on_both_higher_frames_cuts_risk_more(self):
        result = self.engine.analyze({
            "4h": self.regime("HIGH_VOLATILITY"),
            "1h": self.regime("HIGH_VOLATILITY"),
        })
        self.assertEqual(result["risk_multiplier"], 0.5)
        self.assertIn(
            "BOTH_HIGHER_TIMEFRAMES_HIGH_VOLATILITY",
            result["reasons"],
        )

    def test_single_higher_timeframe_volatility_reduces_risk(self):
        result = self.engine.analyze({
            "4h": self.regime("HIGH_VOLATILITY"),
            "1h": self.regime("TRENDING"),
        })
        self.assertEqual(result["risk_multiplier"], 0.75)

    def test_mismatched_regimes_reduce_risk(self):
        result = self.engine.analyze({
            "4h": self.regime("TRENDING"),
            "1h": self.regime("VOLATILITY_COMPRESSION"),
        })
        self.assertEqual(result["risk_multiplier"], 0.8)

    def test_lower_timeframe_stress_cannot_overrule_higher_timeframes(self):
        result = self.engine.analyze({
            "4h": self.regime("TRENDING"),
            "1h": self.regime("TRENDING"),
            "15m": self.regime("HIGH_VOLATILITY"),
        })
        self.assertEqual(result["risk_multiplier"], 0.75)
        self.assertEqual(result["status"], "WATCH")

    def test_lower_timeframe_conflict_is_a_smaller_penalty(self):
        result = self.engine.analyze({
            "4h": self.regime("TRENDING", "BULLISH"),
            "1h": self.regime("TRENDING", "BULLISH"),
            "15m": self.regime("TRENDING", "BEARISH"),
        })
        self.assertEqual(result["risk_multiplier"], 0.85)
        self.assertIn(
            "FIFTEEN_MINUTE_TREND_OPPOSES_HIGHER_TIMEFRAMES",
            result["reasons"],
        )

    def test_missing_higher_timeframe_is_unknown_not_aligned(self):
        result = self.engine.analyze({"4h": self.regime()})
        self.assertEqual(result["status"], "UNKNOWN")
        self.assertEqual(result["risk_multiplier"], 1.0)

    def test_invalid_or_unknown_regime_is_not_used(self):
        result = self.engine.analyze({
            "4h": self.regime("UNKNOWN"),
            "1h": self.regime(),
        })
        self.assertEqual(result["status"], "UNKNOWN")

    def test_lower_timeframe_compression_reduces_risk_slightly(self):
        result = self.engine.analyze({
            "4h": self.regime(),
            "1h": self.regime(),
            "15m": self.regime("VOLATILITY_COMPRESSION"),
        })
        self.assertEqual(result["risk_multiplier"], 0.9)


if __name__ == "__main__":
    unittest.main(verbosity=2)
