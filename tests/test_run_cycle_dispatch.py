import unittest
import time
from types import SimpleNamespace
from unittest.mock import Mock, patch

import run_cycle


class RunCycleDispatchTests(unittest.TestCase):

    def setUp(self):
        self.bot = SimpleNamespace(
            MARKETS=("BTC/USD", "XAU/USD"),
            performance=Mock(),
            telegram=Mock(),
        )

        self.bot.performance.records_snapshot.return_value = []
        self.bot.telegram.send_status.return_value = True
        self.bot.normalize_candles = Mock(side_effect=lambda candles: candles)
        self.bot.evaluate_market_performance = Mock()
        self.bot.analyze_market = Mock()
        self.bot.register_and_send = Mock()
        self.bot.deliver_pending_notifications = Mock()

        now_ms = int(time.time() * 1000)

        def candle(open_time, price):
            return {
                "time": open_time, "open": price, "high": price + 1,
                "low": price - 1, "close": price, "volume": 10,
            }

        self.market_results = {
            "BTC/USD": {
                "status": "OK",
                "candles": [candle(now_ms - 960_000, 100)],
                "timeframes": {
                    "1h": [candle(now_ms - 3_660_000, 100)],
                    "4h": [candle(now_ms - 14_460_000, 100)],
                },
            },
            "XAU/USD": {
                "status": "OK",
                "candles": [candle(now_ms - 960_000, 200)],
                "timeframes": {
                    "1h": [candle(now_ms - 3_660_000, 200)],
                    "4h": [candle(now_ms - 14_460_000, 200)],
                },
            },
        }

        patches = [
            patch("run_cycle.UltimateAI", return_value=self.bot),
            patch("run_cycle.fetch_market_data", return_value=self.market_results),
            patch("run_cycle.load_report_state", return_value={}),
            patch("run_cycle.report_due", return_value=("TEST_BUCKET", False)),
        ]

        for item in patches:
            item.start()
            self.addCleanup(item.stop)

    def test_registers_approved_candidates_for_both_markets_and_timeframes(self):
        btc_candidate = {
            "market": "BTC/USD", "signal": "LONG",
            "quality_score": 75, "timeframe": "4h",
        }
        gold_candidate = {
            "market": "XAU/USD", "signal": "SHORT",
            "quality_score": 90, "timeframe": "1h",
        }

        self.bot.analyze_market.side_effect = [
            btc_candidate, None, None, gold_candidate,
        ]

        run_cycle.run_cycle()

        self.assertEqual(self.bot.analyze_market.call_count, 4)
        self.assertEqual(self.bot.evaluate_market_performance.call_count, 6)
        self.assertEqual(self.bot.register_and_send.call_count, 2)
        self.bot.register_and_send.assert_any_call(btc_candidate)
        self.bot.register_and_send.assert_any_call(gold_candidate)

        self.bot.telegram.send_status.assert_not_called()
        self.bot.deliver_pending_notifications.assert_called_once()
        self.bot.performance.save.assert_called_once()
        self.bot.telegram.close.assert_called_once()

    def test_only_highest_quality_candidate_is_registered_per_timeframe(self):
        candidates = [
            {"market": "BTC/USD", "signal": "LONG", "quality_score": 72, "timeframe": "4h"},
            {"market": "XAU/USD", "signal": "SHORT", "quality_score": 91, "timeframe": "4h"},
            {"market": "BTC/USD", "signal": "SHORT", "quality_score": 80, "timeframe": "1h"},
            {"market": "XAU/USD", "signal": "LONG", "quality_score": 86, "timeframe": "1h"},
        ]
        self.bot.register_and_send.side_effect = [11, 12]
        registered = run_cycle.register_approved_candidates(self.bot, candidates)
        self.assertEqual(registered, [11, 12])
        self.assertEqual(self.bot.register_and_send.call_count, 2)
        self.bot.register_and_send.assert_any_call(candidates[1])
        self.bot.register_and_send.assert_any_call(candidates[3])

    def test_selector_rejects_scores_below_timeframe_threshold(self):
        candidates = [
            {"market": "BTC/USD", "signal": "LONG", "quality_score": 69.9, "timeframe": "4h"},
            {"market": "XAU/USD", "signal": "SHORT", "quality_score": 64.9, "timeframe": "1h"},
        ]
        self.assertEqual(run_cycle.register_approved_candidates(self.bot, candidates), [])
        self.bot.register_and_send.assert_not_called()

    def test_selector_rejects_boolean_and_out_of_range_scores(self):
        candidates = [
            {"market": "BTC/USD", "signal": "LONG", "quality_score": True, "timeframe": "1h"},
            {"market": "XAU/USD", "signal": "SHORT", "quality_score": 101.0, "timeframe": "1h"},
        ]
        self.assertEqual(run_cycle.register_approved_candidates(self.bot, candidates), [])
        self.bot.register_and_send.assert_not_called()

    def test_selector_tries_next_ranked_candidate_after_registration_rejection(self):
        first = {"market": "BTC/USD", "signal": "LONG", "quality_score": 90, "timeframe": "1h"}
        second = {"market": "XAU/USD", "signal": "SHORT", "quality_score": 85, "timeframe": "1h"}
        self.bot.register_and_send.side_effect = [None, 22]
        self.assertEqual(run_cycle.register_approved_candidates(self.bot, [first, second]), [22])
        self.assertEqual(self.bot.register_and_send.call_count, 2)
        self.bot.register_and_send.assert_any_call(first)
        self.bot.register_and_send.assert_any_call(second)

    def test_daily_timeframe_slot_prevents_another_candidate(self):
        from datetime import datetime, timezone
        self.bot.performance.records_snapshot.return_value = [{
            "timeframe": "4h",
            "created_at": datetime.now(timezone.utc).isoformat(),
        }]
        candidate = {"market": "BTC/USD", "signal": "LONG", "quality_score": 90, "timeframe": "4h"}
        self.assertEqual(run_cycle.register_approved_candidates(self.bot, [candidate]), [])
        self.bot.register_and_send.assert_not_called()

    def test_no_candidate_does_not_send_repetitive_status(self):
        self.bot.analyze_market.return_value = None

        run_cycle.run_cycle()

        self.assertEqual(self.bot.analyze_market.call_count, 4)
        self.assertEqual(self.bot.evaluate_market_performance.call_count, 6)
        self.bot.register_and_send.assert_not_called()
        self.bot.telegram.send_status.assert_not_called()

        self.bot.performance.save.assert_called_once()
        self.bot.telegram.close.assert_called_once()


if __name__ == "__main__":
    unittest.main(verbosity=2)
