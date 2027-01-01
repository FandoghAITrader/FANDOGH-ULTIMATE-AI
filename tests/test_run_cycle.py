import unittest
from datetime import datetime, timezone

import pandas as pd
from unittest.mock import Mock, patch

from run_cycle import (
    build_cycle_health_summary,
    filter_best_timeframe_candidates,
    log_portfolio_risk_snapshot,
    register_approved_candidates,
    save_performance_state_or_fail,
    perpetual_market_result_error,
    assess_global_crisis_context,
    assess_and_attach_environment_contexts,
    recover_lifecycle_candle_history,
    _has_watch_only_slot_status,
    _send_watch_only_candidate,
)


class BestTimeframeCandidateFilterTests(unittest.TestCase):
    def test_hourly_filter_keeps_only_hourly_candidates(self):
        candidates = [
            {"market": "BTC/USD", "timeframe": "1h", "quality_score": 88},
            {"market": "XAU/USD", "timeframe": "4h", "quality_score": 96},
            {"market": "XAU/USD", "timeframe": "1h", "quality_score": 91},
        ]
        self.assertEqual(
            filter_best_timeframe_candidates(candidates, "1h"),
            [candidates[0], candidates[2]],
        )

    def test_four_hour_filter_keeps_only_four_hour_candidates(self):
        candidates = [
            {"market": "BTC/USD", "timeframe": "1h"},
            {"market": "XAU/USD", "timeframe": "4h"},
        ]
        self.assertEqual(
            filter_best_timeframe_candidates(candidates, "4h"),
            [candidates[1]],
        )

    def test_unknown_timeframe_fails_closed(self):
        with self.assertRaisesRegex(ValueError, "timeframe must be 1h or 4h"):
            filter_best_timeframe_candidates([], "15m")


class LifecycleCandleBackfillTests(unittest.TestCase):
    def setUp(self):
        self.performance = Mock()

    @staticmethod
    def candle(stamp):
        return {
            "time": stamp,
            "open": 100.0,
            "high": 101.0,
            "low": 99.0,
            "close": 100.5,
            "volume": 1.0,
        }

    def prefix(self, start, count=250):
        return [
            self.candle(start - (count - index) * 60_000)
            for index in range(count)
        ]

    def test_backfills_prefix_and_internal_gaps_with_exact_full_window(self):
        start = (1_700_000_000_000 // 60_000) * 60_000
        latest = start + 4 * 60_000
        self.performance.records_snapshot.return_value = [{
            "id": 7,
            "market": "BTC/USD",
            "status": "OPEN",
            "last_evaluated_candle_time": start - 60_000,
        }]
        full_history = [
            self.candle(start + minute * 60_000)
            for minute in range(5)
        ]
        current = [
            self.candle(start + 60_000),
            self.candle(start + 180_000),
            self.candle(latest),
        ]
        fetcher = Mock(return_value=full_history)

        recovered = recover_lifecycle_candle_history(
            "BTC/USD", current, self.performance, fetcher=fetcher
        )

        self.assertEqual(
            [item["time"] for item in recovered],
            [start + minute * 60_000 for minute in range(5)],
        )
        fetcher.assert_called_once_with(
            "BTC/USD", "1m", start, latest + 60_000,
            limit=1000, max_pages=1,
        )

    def test_missing_checkpoint_backfills_from_entry_candle(self):
        start = (1_700_000_000_000 // 60_000) * 60_000
        latest = start + 2 * 60_000
        self.performance.records_snapshot.return_value = [{
            "id": 8,
            "market": "BTC/USD",
            "status": "OPEN",
            "last_evaluated_candle_time": None,
            "created_at": datetime.fromtimestamp(
                (start + 30_000) / 1000, tz=timezone.utc
            ).isoformat(),
        }]
        full_history = [
            self.candle(start),
            self.candle(start + 60_000),
            self.candle(latest),
        ]
        fetcher = Mock(return_value=pd.DataFrame(full_history))

        current = self.prefix(start) + [self.candle(latest)]
        recovered = recover_lifecycle_candle_history(
            "BTC/USD", current, self.performance, fetcher=fetcher,
        )

        self.assertGreaterEqual(len(recovered), 250)
        self.assertEqual(
            [item["time"] for item in recovered[-3:]],
            [start, start + 60_000, latest],
        )
        fetcher.assert_called_once_with(
            "BTC/USD", "1m", start, latest + 60_000,
            limit=1000, max_pages=1,
        )

    def test_open_position_with_prior_target_progress_triggers_history_recovery(self):
        start = (1_700_000_000_000 // 60_000) * 60_000
        latest = start + 60_000
        self.performance.records_snapshot.return_value = [{
            "id": 11,
            "market": "BTC/USD",
            "status": "OPEN",
            "highest_target_hit": 1,
            "last_evaluated_candle_time": start - 60_000,
        }]
        full_history = [self.candle(start), self.candle(latest)]
        fetcher = Mock(return_value=full_history)

        current = self.prefix(start) + [self.candle(latest)]
        recovered = recover_lifecycle_candle_history(
            "BTC/USD", current, self.performance, fetcher=fetcher,
        )

        self.assertGreaterEqual(len(recovered), 250)
        self.assertEqual([item["time"] for item in recovered[-2:]], [start, latest])
        fetcher.assert_called_once()

    def test_incomplete_backfill_is_discarded_instead_of_partially_used(self):
        start = (1_700_000_000_000 // 60_000) * 60_000
        latest = start + 3 * 60_000
        self.performance.records_snapshot.return_value = [{
            "id": 9,
            "market": "BTC/USD",
            "status": "OPEN",
            "last_evaluated_candle_time": start - 60_000,
        }]
        current = [self.candle(start + 60_000), self.candle(latest)]
        fetcher = Mock(return_value=[
            self.candle(start),
            self.candle(start + 120_000),
            self.candle(latest),
        ])

        recovered = recover_lifecycle_candle_history(
            "BTC/USD", current, self.performance, fetcher=fetcher
        )

        self.assertEqual(recovered, current)

    def test_backfill_window_is_bounded(self):
        start = (1_700_000_000_000 // 60_000) * 60_000
        latest = start + 10_001 * 60_000
        self.performance.records_snapshot.return_value = [{
            "id": 10,
            "market": "BTC/USD",
            "status": "OPEN",
            "last_evaluated_candle_time": start - 60_000,
        }]
        fetcher = Mock()
        current = [self.candle(latest)]

        recovered = recover_lifecycle_candle_history(
            "BTC/USD", current, self.performance, fetcher=fetcher
        )

        self.assertEqual(recovered, current)
        fetcher.assert_not_called()

    def test_old_checkpoint_does_not_block_recovery_for_newer_active_position(self):
        start = (1_700_000_000_000 // 60_000) * 60_000
        latest = start + 10_005 * 60_000
        newer_start = latest - 60_000
        self.performance.records_snapshot.return_value = [
            {
                "id": 14,
                "market": "BTC/USD",
                "status": "OPEN",
                "last_evaluated_candle_time": start - 60_000,
            },
            {
                "id": 15,
                "market": "BTC/USD",
                "status": "OPEN",
                "highest_target_hit": 1,
                "last_evaluated_candle_time": newer_start - 60_000,
            },
        ]
        fetcher = Mock(return_value=[
            self.candle(newer_start),
            self.candle(latest),
        ])
        current = self.prefix(newer_start) + [self.candle(latest)]

        recovered = recover_lifecycle_candle_history(
            "BTC/USD", current, self.performance, fetcher=fetcher,
        )

        self.assertGreaterEqual(len(recovered), 250)
        self.assertEqual(
            [item["time"] for item in recovered[-2:]], [newer_start, latest]
        )
        fetcher.assert_called_once_with(
            "BTC/USD", "1m", newer_start, latest + 60_000,
            limit=1000, max_pages=1,
        )

    def test_short_exit_only_live_window_does_not_require_strategy_250_rows(self):
        start = (1_700_000_000_000 // 60_000) * 60_000
        self.performance.records_snapshot.return_value = []
        current = [
            self.candle(start + index * 60_000)
            for index in range(120)
        ]
        fetcher = Mock()

        recovered = recover_lifecycle_candle_history(
            "BTC/USD", current, self.performance, fetcher=fetcher
        )

        self.assertEqual(len(recovered), 120)
        self.assertEqual(recovered, current)
        fetcher.assert_not_called()

    def test_contiguous_current_history_does_not_make_network_request(self):
        start = (1_700_000_000_000 // 60_000) * 60_000
        self.performance.records_snapshot.return_value = [{
            "id": 12,
            "market": "BTC/USD",
            "status": "OPEN",
            "last_evaluated_candle_time": start - 60_000,
        }]
        current = [self.candle(start), self.candle(start + 60_000)]
        fetcher = Mock()

        recovered = recover_lifecycle_candle_history(
            "BTC/USD", current, self.performance, fetcher=fetcher
        )

        self.assertEqual(recovered, current)
        fetcher.assert_not_called()

    def test_review_required_position_is_never_reopened_by_backfill(self):
        start = (1_700_000_000_000 // 60_000) * 60_000
        current = [self.candle(start + 120_000)]
        self.performance.records_snapshot.return_value = [{
            "id": 13,
            "market": "BTC/USD",
            "status": "REVIEW_REQUIRED",
            "last_evaluated_candle_time": start - 60_000,
        }]
        fetcher = Mock()

        recovered = recover_lifecycle_candle_history(
            "BTC/USD", current, self.performance, fetcher=fetcher
        )

        self.assertEqual(recovered, current)
        fetcher.assert_not_called()


class WatchOnlyDeduplicationTests(unittest.TestCase):
    def candidate(self):
        return {
            "market": "BTC/USD", "timeframe": "4h", "signal": "LONG",
            "quality_score": 91, "watch_only": True,
            "signal_candle_time": 1700000000000,
            "risk": {"entry": 100.0, "stop_loss": 95.0,
                     "take_profits": [105.0, 110.0, 115.0]},
        }

    def test_deferred_watch_only_id_is_stable_and_duplicate_queue_is_not_reported(self):
        bot = Mock()
        queued = set()
        observed = []
        def queue(message, notification_id, kind):
            observed.append(notification_id)
            if notification_id in queued:
                return False
            queued.add(notification_id)
            return True
        first, second = self.candidate(), self.candidate()
        second["risk"]["entry"] = 100.25
        with patch.dict("os.environ", {"PAPER_DEFER_TELEGRAM_DELIVERY": "1"}):
            with patch("run_cycle.queue_deferred_status_notification", side_effect=queue):
                self.assertTrue(_send_watch_only_candidate(bot, first, "occupied", 123))
                self.assertFalse(_send_watch_only_candidate(bot, second, "occupied", 123))
        self.assertEqual(observed[0], observed[1])
        self.assertEqual(len(queued), 1)

    def test_watch_only_id_changes_for_a_new_slot(self):
        bot, ids = Mock(), []
        with patch.dict("os.environ", {"PAPER_DEFER_TELEGRAM_DELIVERY": "1"}):
            with patch("run_cycle.queue_deferred_status_notification",
                       side_effect=lambda message, notification_id, kind: ids.append(notification_id) or True):
                self.assertTrue(_send_watch_only_candidate(bot, self.candidate(), "reason", 123))
                self.assertTrue(_send_watch_only_candidate(bot, self.candidate(), "reason", 124))
        self.assertNotEqual(ids[0], ids[1])

    def test_queued_watch_only_status_suppresses_duplicate(self):
        audit = Mock()
        audit.has_timeframe_slot_status.side_effect = lambda timeframe, slot, status: status == "WATCH_ONLY_QUEUED"
        self.assertTrue(_has_watch_only_slot_status(audit, "4h", 123))
        self.assertEqual([c.args[2] for c in audit.has_timeframe_slot_status.call_args_list],
                         ["WATCH_ONLY_SENT", "WATCH_ONLY_QUEUED"])

    def test_audit_error_fails_closed(self):
        audit = Mock()
        audit.has_timeframe_slot_status.side_effect = RuntimeError("audit unavailable")
        self.assertTrue(_has_watch_only_slot_status(audit, "4h", 123))


class PerformancePersistenceSafetyTests(unittest.TestCase):
    def test_save_failure_fails_the_cycle_when_no_other_error_is_active(self):
        performance = Mock()
        performance.save.side_effect = OSError("disk unavailable")
        with self.assertRaisesRegex(RuntimeError, "refusing a successful cycle"):
            save_performance_state_or_fail(performance)
        performance.save.assert_called_once_with()

    def test_save_failure_does_not_mask_an_existing_cycle_error(self):
        performance = Mock()
        performance.save.side_effect = OSError("disk unavailable")
        save_performance_state_or_fail(performance, exception_active=True)
        performance.save.assert_called_once_with()


class CycleHealthSummaryTests(unittest.TestCase):
    def test_all_markets_unavailable_is_failed_not_green(self):
        summary = build_cycle_health_summary(
            {"BTC/USD": {"status": "ERROR", "error": "timeout"},
             "XAU/USD": {"status": "ERROR", "error": "stale"}},
            ["BTC/USD", "XAU/USD"],
            analyzed_timeframes=0,
        )
        self.assertIn("Overall status: **FAILED**", summary)
        self.assertIn("BTC/USD | ERROR | timeout", summary)
        self.assertIn("XAU/USD | ERROR | stale", summary)

    def test_partial_market_availability_is_degraded(self):
        summary = build_cycle_health_summary(
            {"BTC/USD": {"status": "OK"},
             "XAU/USD": {"status": "ERROR", "error": "market closed"}},
            ["BTC/USD", "XAU/USD"],
            analyzed_timeframes=2,
        )
        self.assertIn("Overall status: **DEGRADED**", summary)
        self.assertIn("1/2", summary)

    def test_incomplete_timeframe_analysis_is_degraded(self):
        summary = build_cycle_health_summary(
            {"BTC/USD": {"status": "OK"}, "XAU/USD": {"status": "OK"}},
            ["BTC/USD", "XAU/USD"],
            analyzed_timeframes=1,
        )
        self.assertIn("Overall status: **DEGRADED**", summary)

    def test_unavailable_risk_budget_is_reported_as_degraded(self):
        summary = build_cycle_health_summary(
            {"BTC/USD": {"status": "OK"}, "XAU/USD": {"status": "OK"}},
            ["BTC/USD", "XAU/USD"],
            analyzed_timeframes=4,
            risk_budget_available=False,
            funding_reconciliation={"eligible": 0, "updated": 0, "failed": 0},
        )
        self.assertIn("Overall status: **DEGRADED**", summary)
        self.assertIn("UNAVAILABLE / NOT VERIFIED", summary)

    def test_funding_reconciliation_failure_is_reported_as_degraded(self):
        summary = build_cycle_health_summary(
            {"BTC/USD": {"status": "OK"}, "XAU/USD": {"status": "OK"}},
            ["BTC/USD", "XAU/USD"],
            analyzed_timeframes=4,
            risk_budget_available=True,
            funding_reconciliation={"eligible": 2, "updated": 1, "failed": 1},
        )
        self.assertIn("Overall status: **DEGRADED**", summary)
        self.assertIn("Funding reconciliation failures: **1**", summary)

    def test_both_markets_with_successful_analysis_are_healthy(self):
        summary = build_cycle_health_summary(
            {"BTC/USD": {"status": "OK"}, "XAU/USD": {"status": "OK"}},
            ["BTC/USD", "XAU/USD"],
            analyzed_timeframes=4,
        )
        self.assertIn("Overall status: **HEALTHY**", summary)
        self.assertIn("2/2", summary)


class RegisterApprovedCandidatesTests(unittest.TestCase):

    def setUp(self):
        self.bot = Mock()
        self.bot.MARKETS = ["BTC/USD", "XAU/USD"]
        self.bot.register_and_send.side_effect = [11, 12]

    def test_both_market_candidates_are_registered(self):
        candidates = [
            {"market": "BTC/USD", "signal": "LONG", "quality_score": 86},
            {"market": "XAU/USD", "signal": "SHORT", "quality_score": 81},
        ]

        result = register_approved_candidates(self.bot, candidates)

        self.assertEqual(result, [11, 12])
        self.assertEqual(self.bot.register_and_send.call_count, 2)
        self.assertEqual(
            [call.args[0]["market"] for call in self.bot.register_and_send.call_args_list],
            ["BTC/USD", "XAU/USD"],
        )

    def test_duplicate_candidate_does_not_stop_other_market(self):
        self.bot.register_and_send.side_effect = [None, 12]
        candidates = [
            {"market": "BTC/USD", "signal": "LONG", "quality_score": 86},
            {"market": "XAU/USD", "signal": "SHORT", "quality_score": 81},
        ]

        result = register_approved_candidates(self.bot, candidates)

        self.assertEqual(result, [12])
        self.assertEqual(self.bot.register_and_send.call_count, 2)

    def test_invalid_candidate_is_skipped(self):
        candidates = [
            {"market": "ETH/USD", "signal": "LONG", "quality_score": 90},
            {"market": "BTC/USD", "signal": "BUY", "quality_score": 90},
            {"market": "BTC/USD", "signal": "LONG", "quality_score": 86},
        ]

        result = register_approved_candidates(self.bot, candidates)

        self.assertEqual(result, [11])
        self.bot.register_and_send.assert_called_once_with(candidates[2])

    def test_empty_candidates_register_nothing(self):
        self.assertEqual(register_approved_candidates(self.bot, []), [])
        self.bot.register_and_send.assert_not_called()

    def _timeframe_bot(self, records=None):
        bot = Mock()
        bot.MARKETS = ["BTC/USD", "XAU/USD"]
        bot.performance.records_snapshot.return_value = records or []
        bot.register_and_send.side_effect = [101, 102, 103, 104]
        return bot

    def test_selects_one_best_candidate_globally_for_each_timeframe_slot(self):
        bot = self._timeframe_bot()
        now = datetime(2026, 12, 28, 12, 30, tzinfo=timezone.utc)
        candidates = [
            {"market": "BTC/USD", "signal": "LONG", "timeframe": "4h", "quality_score": 82, "signal_candle_time": "2026-12-28T08:00:00Z"},
            {"market": "XAU/USD", "signal": "SHORT", "timeframe": "4h", "quality_score": 91, "signal_candle_time": "2026-12-28T08:00:00Z"},
            {"market": "BTC/USD", "signal": "SHORT", "timeframe": "1h", "quality_score": 80, "signal_candle_time": "2026-12-28T12:00:00Z"},
            {"market": "XAU/USD", "signal": "LONG", "timeframe": "1h", "quality_score": 88, "signal_candle_time": "2026-12-28T12:00:00Z"},
        ]

        result = register_approved_candidates(bot, candidates, now=now)

        self.assertEqual(result, [101, 102])
        self.assertEqual(
            [(call.args[0]["market"], call.args[0]["timeframe"]) for call in bot.register_and_send.call_args_list],
            [("XAU/USD", "4h"), ("XAU/USD", "1h")],
        )

    def test_existing_four_hour_slot_blocks_only_four_hour_stream(self):
        bot = self._timeframe_bot([{
            "id": 8, "market": "BTC/USD", "timeframe": "4h",
            "created_at": "2026-12-28T12:05:00Z",
        }])
        now = datetime(2026, 12, 28, 12, 30, tzinfo=timezone.utc)
        candidates = [
            {"market": "XAU/USD", "signal": "LONG", "timeframe": "4h", "quality_score": 95},
            {"market": "BTC/USD", "signal": "SHORT", "timeframe": "1h", "quality_score": 80},
        ]

        result = register_approved_candidates(bot, candidates, now=now)

        self.assertEqual(result, [101])
        bot.register_and_send.assert_called_once_with(candidates[1])

    def test_new_four_hour_slot_allows_new_best_candidate(self):
        bot = self._timeframe_bot([{
            "id": 8, "market": "BTC/USD", "timeframe": "4h",
            "created_at": "2026-12-28T11:59:00Z",
        }])
        now = datetime(2026, 12, 28, 12, 0, tzinfo=timezone.utc)
        candidate = {
            "market": "XAU/USD", "signal": "SHORT", "timeframe": "4h",
            "quality_score": 90, "signal_candle_time": "2026-12-28T12:00:00Z",
        }

        result = register_approved_candidates(bot, [candidate], now=now)

        self.assertEqual(result, [101])
        bot.register_and_send.assert_called_once_with(candidate)

    def test_same_signal_candle_is_not_reused_in_a_later_slot(self):
        bot = self._timeframe_bot([{
            "id": 8, "market": "BTC/USD", "timeframe": "4h",
            "created_at": "2026-12-28T08:10:00Z",
            "signal_candle_time": "2026-12-28T08:00:00Z",
        }])
        now = datetime(2026, 12, 28, 12, 10, tzinfo=timezone.utc)
        candidate = {
            "market": "BTC/USD", "signal": "LONG", "timeframe": "4h",
            "quality_score": 90, "signal_candle_time": "2026-12-28T08:00:00Z",
        }

        result = register_approved_candidates(bot, [candidate], now=now)

        self.assertEqual(result, [])
        bot.register_and_send.assert_not_called()


class PortfolioRiskTelemetryTests(unittest.TestCase):

    def test_snapshot_is_requested_even_when_no_budget_is_available(self):
        bot = Mock()
        bot.portfolio_risk_budget.return_value = None

        result = log_portfolio_risk_snapshot(bot)

        self.assertIsNone(result)
        bot.portfolio_risk_budget.assert_called_once_with()

    def test_snapshot_reports_available_budget_without_mutating_positions(self):
        bot = Mock()
        expected = {
            "active_reserved": 12.0,
            "aggregate_cap": 20.0,
            "available": 8.0,
            "active_positions": [{"id": 7, "status": "OPEN"}],
        }
        bot.portfolio_risk_budget.return_value = expected

        result = log_portfolio_risk_snapshot(bot)

        self.assertIs(result, expected)
        bot.portfolio_risk_budget.assert_called_once_with()

    def test_missing_risk_reader_fails_closed(self):
        bot = object()

        self.assertIsNone(log_portfolio_risk_snapshot(bot))


    def test_global_macro_monitor_failure_is_conservative(self):
        from run_cycle import assess_global_macro_context
        bot = Mock()
        bot.global_macro_monitor.assess.side_effect = RuntimeError("macro feed down")

        result = assess_global_macro_context(bot)

        self.assertEqual(result["status"], "UNKNOWN")
        self.assertEqual(result["risk_multiplier"], 0.75)
        self.assertIn("MONITOR_EXCEPTION", result["failed_sources"])
        self.assertEqual(result["mode"], "PAPER_ONLY")

    def test_global_macro_invalid_multiplier_is_degraded(self):
        from run_cycle import assess_global_macro_context
        bot = Mock()
        bot.global_macro_monitor.assess.return_value = {
            "status": "NORMAL", "risk_multiplier": float("nan"),
            "events": [], "failed_sources": [],
        }

        result = assess_global_macro_context(bot)

        self.assertEqual(result["status"], "DEGRADED")
        self.assertEqual(result["risk_multiplier"], 0.75)

    def test_cross_market_stress_receives_only_configured_markets(self):
        from run_cycle import assess_cross_market_stress_context
        bot = Mock()
        bot.MARKETS = ("BTC/USD", "XAU/USD")
        bot.cross_market_stress_engine.analyze.return_value = {
            "status": "HALT", "risk_multiplier": 0.0,
            "reasons": ["SYNCHRONIZED_STRESS"], "metrics": {},
        }
        payloads = {
            "BTC/USD": {"status": "OK", "data_source": "TOOBIT_PERPETUAL"},
            "XAU/USD": {"status": "OK", "data_source": "TOOBIT_PERPETUAL"},
            "ETH/USD": {"status": "OK", "data_source": "UNEXPECTED"},
        }

        result = assess_cross_market_stress_context(bot, payloads)

        self.assertEqual(result["status"], "HALT")
        self.assertEqual(result["risk_multiplier"], 0.0)
        bot.cross_market_stress_engine.analyze.assert_called_once_with({
            "BTC/USD": payloads["BTC/USD"],
            "XAU/USD": payloads["XAU/USD"],
        })

    def test_invalid_multiplier_cannot_downgrade_cross_market_halt(self):
        from run_cycle import assess_cross_market_stress_context
        bot = Mock()
        bot.MARKETS = ("BTC/USD", "XAU/USD")
        bot.cross_market_stress_engine.analyze.return_value = {
            "status": "HALT",
            "risk_multiplier": float("nan"),
            "reasons": ["SYNCHRONIZED_EXTREME_BTC_XAU_VOLATILITY"],
        }

        result = assess_cross_market_stress_context(bot, {})

        self.assertEqual(result["status"], "HALT")
        self.assertEqual(result["risk_multiplier"], 0.0)
        self.assertIn("INVALID_RISK_MULTIPLIER_HALT_PRESERVED", result["reasons"])

    def test_cross_market_stress_failure_is_conservative(self):
        from run_cycle import assess_cross_market_stress_context
        bot = Mock()
        bot.MARKETS = ("BTC/USD", "XAU/USD")
        bot.cross_market_stress_engine.analyze.side_effect = RuntimeError("stress failed")

        result = assess_cross_market_stress_context(bot, {})

        self.assertEqual(result["status"], "UNKNOWN")
        self.assertEqual(result["risk_multiplier"], 0.75)
        self.assertIn("MONITOR_EXCEPTION", result["reasons"])


class LiveCycleEnvironmentContextIntegrationTests(unittest.TestCase):
    def test_shared_contexts_are_assessed_once_and_attached_only_to_healthy_markets(self):
        bot = Mock()
        bot.MARKETS = ("BTC/USD", "XAU/USD")
        bot.global_crisis_monitor.assess.return_value = {
            "status": "WATCH", "risk_multiplier": 0.55, "events": []
        }
        bot.global_macro_monitor.assess.return_value = {
            "status": "WATCH", "risk_multiplier": 0.75, "events": []
        }
        bot.cross_market_stress_engine.analyze.return_value = {
            "status": "NORMAL", "risk_multiplier": 1.0, "reasons": []
        }
        market_results = {
            "BTC/USD": {"status": "OK", "data_source": "TOOBIT_PERPETUAL"},
            "XAU/USD": {"status": "ERROR", "error": "stale feed"},
        }

        contexts = assess_and_attach_environment_contexts(bot, market_results)

        self.assertEqual(contexts["global_crisis"]["risk_multiplier"], 0.55)
        self.assertEqual(contexts["global_macro"]["risk_multiplier"], 0.75)
        self.assertEqual(contexts["cross_market_stress"]["status"], "NORMAL")
        self.assertEqual(
            market_results["BTC/USD"]["global_crisis"]["risk_multiplier"], 0.55
        )
        self.assertEqual(
            market_results["BTC/USD"]["global_macro"]["risk_multiplier"], 0.75
        )
        self.assertEqual(
            market_results["BTC/USD"]["cross_market_stress"]["status"], "NORMAL"
        )
        self.assertNotIn("global_crisis", market_results["XAU/USD"])
        self.assertNotIn("global_macro", market_results["XAU/USD"])
        self.assertNotIn("cross_market_stress", market_results["XAU/USD"])
        bot.global_crisis_monitor.assess.assert_called_once_with()
        bot.global_macro_monitor.assess.assert_called_once_with()
        bot.cross_market_stress_engine.analyze.assert_called_once_with(market_results)

class LiveCycleGlobalCrisisRadarTests(unittest.TestCase):
    def test_assesses_radar_once_and_preserves_valid_context(self):
        expected = {
            "status": "WATCH",
            "risk_multiplier": 0.55,
            "events": [{"category": "ARMED_CONFLICT"}],
            "successful_sources": ["BBC_WORLD", "UN_NEWS"],
            "failed_sources": [],
        }
        bot = Mock()
        bot.global_crisis_monitor.assess.return_value = expected

        result = assess_global_crisis_context(bot)

        self.assertEqual(result["status"], "WATCH")
        self.assertEqual(result["risk_multiplier"], 0.55)
        self.assertEqual(result["events"], expected["events"])
        self.assertEqual(result["mode"], "PAPER_ONLY")
        bot.global_crisis_monitor.assess.assert_called_once_with()

    def test_monitor_exception_fails_closed_to_unknown(self):
        bot = Mock()
        bot.global_crisis_monitor.assess.side_effect = RuntimeError("feed timeout")

        result = assess_global_crisis_context(bot)

        self.assertEqual(result["status"], "UNKNOWN")
        self.assertEqual(result["risk_multiplier"], 0.9)
        self.assertIn("MONITOR_EXCEPTION", result["failed_sources"])
        self.assertEqual(result["mode"], "PAPER_ONLY")

    def test_missing_monitor_fails_closed_to_unknown(self):
        result = assess_global_crisis_context(object())

        self.assertEqual(result["status"], "UNKNOWN")
        self.assertEqual(result["risk_multiplier"], 0.9)
        self.assertIn("MONITOR_UNAVAILABLE", result["failed_sources"])

    def test_invalid_multiplier_is_degraded_not_normal(self):
        bot = Mock()
        bot.global_crisis_monitor.assess.return_value = {
            "status": "NORMAL", "risk_multiplier": float("nan"),
            "events": [], "successful_sources": ["BBC_WORLD"],
            "failed_sources": [],
        }

        result = assess_global_crisis_context(bot)

        self.assertEqual(result["status"], "DEGRADED")
        self.assertEqual(result["risk_multiplier"], 0.9)
        self.assertIn("INVALID_RISK_MULTIPLIER", result["failed_sources"])


if __name__ == "__main__":
    unittest.main(verbosity=2)



class PerpetualMarketResultGateTests(unittest.TestCase):
    def valid_item(self, market="BTC/USD"):
        symbol = {
            "BTC/USD": "BTC-SWAP-USDT",
            "XAU/USD": "XAU-SWAP-USDT",
        }[market]
        return {
            "status": "OK",
            "data_source": "TOOBIT_PERPETUAL",
            "source_symbol": symbol,
            "trading_rules": {
                "market": market,
                "symbol": symbol,
                "instrument_type": "USDT_PERPETUAL",
                "quantity_unit": "CONTRACTS",
                "lot_size_unit": "BASE_ASSET",
                "contract_multiplier": "0.001",
            },
        }

    def test_accepts_exact_btc_perpetual_metadata(self):
        self.assertIsNone(perpetual_market_result_error("BTC/USD", self.valid_item()))

    def test_accepts_exact_gold_perpetual_metadata(self):
        self.assertIsNone(perpetual_market_result_error("XAU/USD", self.valid_item("XAU/USD")))

    def test_rejects_spot_source_even_when_status_is_ok(self):
        item = self.valid_item()
        item["data_source"] = "TOOBIT_SPOT"
        self.assertIn("data_source", perpetual_market_result_error("BTC/USD", item))

    def test_rejects_spot_symbol_even_when_source_claims_perpetual(self):
        item = self.valid_item()
        item["source_symbol"] = "BTCUSDT"
        self.assertIn("source_symbol", perpetual_market_result_error("BTC/USD", item))

    def test_rejects_wrong_contract_symbol_in_trading_rules(self):
        item = self.valid_item()
        item["trading_rules"]["symbol"] = "BTCUSDT"
        self.assertIn("trading rule symbol", perpetual_market_result_error("BTC/USD", item))

    def test_rejects_wrong_instrument_type(self):
        item = self.valid_item()
        item["trading_rules"]["instrument_type"] = "SPOT"
        self.assertIn("instrument_type", perpetual_market_result_error("BTC/USD", item))

    def test_rejects_missing_or_non_positive_multiplier(self):
        for multiplier in (None, 0, -1, "nan", "inf", "invalid"):
            with self.subTest(multiplier=multiplier):
                item = self.valid_item()
                item["trading_rules"]["contract_multiplier"] = multiplier
                self.assertIn("Contract multiplier", perpetual_market_result_error("BTC/USD", item))

    def test_rejects_unknown_market(self):
        self.assertIn("Unsupported", perpetual_market_result_error("ETH/USD", self.valid_item()))

