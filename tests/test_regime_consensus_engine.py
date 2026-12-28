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
        self.assertEqual(result["risk_multiplier"], 0.75)
        self.assertIn("HIGHER_TIMEFRAME_REGIME_UNAVAILABLE:1h", result["reasons"])

    def test_non_dictionary_timeframe_payload_is_conservatively_unknown(self):
        result = self.engine.analyze(None)
        self.assertEqual(result["status"], "UNKNOWN")
        self.assertEqual(result["risk_multiplier"], 0.75)
        self.assertIn("REGIME_TIMEFRAME_DATA_UNAVAILABLE", result["reasons"])

    def test_invalid_or_unknown_regime_is_not_used(self):
        result = self.engine.analyze({
            "4h": self.regime("UNKNOWN"),
            "1h": self.regime(),
        })
        self.assertEqual(result["status"], "UNKNOWN")

    def test_higher_timeframe_trend_weakening_reduces_paper_risk(self):
        four_hour = self.regime()
        one_hour = self.regime()
        four_hour.update({
            "transition_state": "TREND_WEAKENING",
            "transition_direction": "UNKNOWN",
            "transition_strength": "MODERATE",
        })
        result = self.engine.analyze({
            "4h": four_hour,
            "1h": one_hour,
        })
        self.assertEqual(result["transition_consensus_status"], "WATCH")
        self.assertIn(
            "HIGHER_TIMEFRAME_TREND_WEAKENING_OR_EXHAUSTION",
            result["transition_alerts"],
        )
        self.assertEqual(result["risk_multiplier"], 0.8)
        self.assertEqual(result["transition_risk_multiplier"], 0.8)
        self.assertEqual(result["status"], "WATCH")

    def test_detects_conflicting_transition_directions(self):
        four_hour = self.regime()
        one_hour = self.regime()
        four_hour.update({
            "transition_state": "RANGE_TO_TREND_EARLY",
            "transition_direction": "BULLISH",
            "transition_strength": "HIGH",
        })
        one_hour.update({
            "transition_state": "TREND_STRENGTHENING",
            "transition_direction": "BEARISH",
            "transition_strength": "MODERATE",
        })
        result = self.engine.analyze({"4h": four_hour, "1h": one_hour})
        self.assertIn(
            "HIGHER_TIMEFRAME_TRANSITION_DIRECTION_CONFLICT",
            result["transition_alerts"],
        )
        self.assertEqual(result["risk_multiplier"], 0.65)
        self.assertEqual(result["transition_risk_multiplier"], 0.65)

    def test_both_higher_timeframe_weakening_warnings_cut_risk_more(self):
        four_hour = self.regime()
        one_hour = self.regime()
        for snapshot in (four_hour, one_hour):
            snapshot.update({
                "transition_state": "TREND_EXHAUSTION_WARNING",
                "transition_direction": "UNKNOWN",
                "transition_strength": "MODERATE",
            })
        result = self.engine.analyze({"4h": four_hour, "1h": one_hour})
        self.assertEqual(result["risk_multiplier"], 0.6)
        self.assertIn(
            "BOTH_HIGHER_TIMEFRAMES_TREND_WEAKENING_OR_EXHAUSTION",
            result["reasons"],
        )

    def test_lower_timeframe_weakening_gets_only_a_small_haircut(self):
        fifteen = self.regime()
        fifteen.update({
            "transition_state": "TREND_WEAKENING",
            "transition_direction": "UNKNOWN",
            "transition_strength": "LOW",
        })
        result = self.engine.analyze({
            "4h": self.regime(), "1h": self.regime(), "15m": fifteen,
        })
        self.assertEqual(result["risk_multiplier"], 0.9)
        self.assertEqual(result["transition_risk_multiplier"], 0.9)

    def test_transition_snapshot_is_reported_for_each_available_timeframe(self):
        four_hour = self.regime()
        one_hour = self.regime()
        fifteen = self.regime("TRENDING", "BULLISH")
        four_hour.update({
            "transition_state": "COMPRESSION_RELEASE",
            "transition_direction": "UNKNOWN",
            "transition_strength": "HIGH",
        })
        one_hour.update({
            "transition_state": "COMPRESSION_RELEASE",
            "transition_direction": "UNKNOWN",
            "transition_strength": "HIGH",
        })
        fifteen.update({
            "transition_state": "STABLE",
            "transition_direction": "UNKNOWN",
            "transition_strength": "LOW",
        })
        result = self.engine.analyze({
            "4h": four_hour, "1h": one_hour, "15m": fifteen,
        })
        self.assertIn(
            "MULTI_TIMEFRAME_COMPRESSION_RELEASE",
            result["transition_alerts"],
        )
        self.assertEqual(
            result["timeframe_transitions"]["4h"]["state"],
            "COMPRESSION_RELEASE",
        )

    def test_single_higher_timeframe_compression_release_reduces_risk(self):
        four_hour = self.regime()
        four_hour.update({
            "transition_state": "COMPRESSION_RELEASE",
            "transition_direction": "UNKNOWN",
            "transition_strength": "HIGH",
        })
        result = self.engine.analyze({
            "4h": four_hour,
            "1h": self.regime(),
        })
        self.assertEqual(result["transition_risk_multiplier"], 0.9)
        self.assertEqual(result["risk_multiplier"], 0.9)
        self.assertIn(
            "ONE_HIGHER_TIMEFRAME_COMPRESSION_RELEASE_RISK_HAIRCUT",
            result["reasons"],
        )

    def test_multi_timeframe_compression_release_reduces_risk_more(self):
        snapshots = []
        for _ in range(2):
            snapshot = self.regime()
            snapshot.update({
                "transition_state": "COMPRESSION_RELEASE",
                "transition_direction": "UNKNOWN",
                "transition_strength": "HIGH",
            })
            snapshots.append(snapshot)
        result = self.engine.analyze({"4h": snapshots[0], "1h": snapshots[1]})
        self.assertEqual(result["transition_risk_multiplier"], 0.85)
        self.assertEqual(result["risk_multiplier"], 0.85)

    def test_single_early_directional_transition_gets_small_haircut(self):
        four_hour = self.regime()
        four_hour.update({
            "transition_state": "RANGE_TO_TREND_EARLY",
            "transition_direction": "BULLISH",
            "transition_strength": "MODERATE",
        })
        result = self.engine.analyze({
            "4h": four_hour,
            "1h": self.regime(),
        })
        self.assertEqual(result["transition_risk_multiplier"], 0.95)
        self.assertIn(
            "SINGLE_HIGHER_TIMEFRAME_EARLY_TREND_RISK_HAIRCUT",
            result["reasons"],
        )

    def test_lower_timeframe_compression_reduces_risk_slightly(self):
        result = self.engine.analyze({
            "4h": self.regime(),
            "1h": self.regime(),
            "15m": self.regime("VOLATILITY_COMPRESSION"),
        })
        self.assertEqual(result["risk_multiplier"], 0.9)


if __name__ == "__main__":
    unittest.main(verbosity=2)
