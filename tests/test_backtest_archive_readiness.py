import unittest

from scripts.check_backtest_archive_readiness import evaluate_archive_readiness


def report_with_feeds():
    return {
        "feeds": [
            {"market": "BTC_USDT_PERPETUAL", "interval": "5m", "status": "INTEGRITY_OK", "freshness_status": "FRESH", "coverage_days": 12.0},
            {"market": "BTC_USDT_PERPETUAL", "interval": "15m", "status": "INTEGRITY_OK", "freshness_status": "FRESH", "coverage_days": 45.0},
            {"market": "XAU_USDT_PERPETUAL", "interval": "5m", "status": "INTEGRITY_OK", "freshness_status": "FRESH", "coverage_days": 12.0},
            {"market": "XAU_USDT_PERPETUAL", "interval": "15m", "status": "INTEGRITY_OK", "freshness_status": "FRESH", "coverage_days": 45.0},
        ]
    }


class BacktestArchiveReadinessTests(unittest.TestCase):
    def test_1h_21d_requires_fresh_5m_and_15m_for_both_markets(self):
        result = evaluate_archive_readiness(report_with_feeds(), "ALL", "1h", 21)
        self.assertTrue(result["ready"])
        self.assertEqual(len(result["checks"]), 4)

    def test_4h_84d_requires_only_15m_for_selected_market(self):
        result = evaluate_archive_readiness(report_with_feeds(), "BTC/USD", "4h", 84)
        self.assertTrue(result["ready"])
        self.assertEqual(len(result["checks"]), 1)
        self.assertEqual(result["checks"][0]["interval"], "15m")

    def test_90d_target_is_blocked_when_history_is_short(self):
        result = evaluate_archive_readiness(report_with_feeds(), "ALL", "4h", 90)
        self.assertFalse(result["ready"])
        self.assertEqual(result["status"], "WAITING_FOR_HISTORY")
        self.assertTrue(result["deferred"])
        self.assertEqual(readiness_exit_code(result), 2)
        self.assertTrue(result["failures"])

    def test_stale_feed_blocks_even_when_coverage_is_sufficient(self):
        report = report_with_feeds()
        report["feeds"][0]["freshness_status"] = "STALE"
        result = evaluate_archive_readiness(report, "BTC/USD", "1h", 21)
        self.assertFalse(result["ready"])
        self.assertIn("STALE", result["failures"][0])

    def test_invalid_inputs_fail_closed(self):
        for market, timeframe, days in (
            ("BTC/USD", "15m", 16),
            ("BTC/USD", "1h", 0),
            ("SPOT", "1h", 16),
        ):
            with self.subTest(market=market, timeframe=timeframe, days=days):
                with self.assertRaises(ValueError):
                    evaluate_archive_readiness(report_with_feeds(), market, timeframe, days)


if __name__ == "__main__":
    unittest.main()
