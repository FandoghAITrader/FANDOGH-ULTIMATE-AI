import os
import tempfile
import unittest
from unittest.mock import patch

from run_shadow_series import run_shadow_series


class ShadowSeriesTests(unittest.TestCase):
    def test_collects_snapshots_and_summarizes_rejections(self):
        snapshots = [
            {
                "markets": {
                    "BTC/USD": {"data_status": "OK", "analysis_status": "OK", "candidate_signal": False},
                },
                "opportunity_audit": [{
                    "opportunity_id": "BTC/USD|LONG|2026-12-27T10:00:00Z",
                    "market": "BTC/USD",
                    "events": [
                        {"status": "STRATEGY_DIRECTION", "reason": "direction"},
                        {"status": "REJECTED_ENTRY_CONFIRMATION", "reason": "5M_RECOVERY"},
                    ],
                }],
            },
            {
                "markets": {
                    "BTC/USD": {"data_status": "OK", "analysis_status": "OK", "candidate_signal": True},
                },
                "opportunity_audit": [{
                    "opportunity_id": "BTC/USD|LONG|2026-12-27T10:00:00Z",
                    "market": "BTC/USD",
                    "events": [
                        {"status": "REJECTED_ENTRY_CONFIRMATION", "reason": "5M_RECOVERY"},
                    ],
                }],
            },
        ]
        runner = unittest.mock.Mock(side_effect=snapshots)

        with tempfile.TemporaryDirectory() as directory:
            output = os.path.join(directory, "series.json")
            with patch("run_shadow_series.time.sleep") as sleeper:
                result = run_shadow_series(
                    cycles=2,
                    interval_seconds=300,
                    cycle_runner=runner,
                    output_path=output,
                )
                self.assertTrue(os.path.exists(output))

        self.assertEqual(result["cycle_count"], 2)
        self.assertEqual(result["markets"]["BTC/USD"]["data_ok_cycles"], 2)
        self.assertEqual(result["markets"]["BTC/USD"]["candidate_cycles"], 1)
        self.assertEqual(result["markets"]["BTC/USD"]["unique_directional_opportunities"], 1)
        self.assertEqual(result["markets"]["BTC/USD"]["opportunity_records_seen_across_snapshots"], 2)
        self.assertEqual(
            result["markets"]["BTC/USD"]["rejection_reason_counts"]["5M_RECOVERY"], 2
        )
        sleeper.assert_called_once_with(300)

    def test_rejects_excessive_cycle_count(self):
        with self.assertRaises(ValueError):
            run_shadow_series(cycles=7, interval_seconds=0)


if __name__ == "__main__":
    unittest.main()
