import unittest
from unittest.mock import patch
from datetime import datetime, timezone
from unittest.mock import Mock

from run_cycle import (
    build_cycle_health_summary,
    log_portfolio_risk_snapshot,
    monitoring_report,
    register_approved_candidates,
    finalize_cycle,
    save_performance_state_or_fail,
)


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


class CycleFinalizationTests(unittest.TestCase):
    def test_telegram_is_closed_even_when_performance_save_fails(self):
        bot = Mock()
        bot.performance.save.side_effect = OSError("disk unavailable")

        with self.assertRaisesRegex(RuntimeError, "refusing a successful cycle"):
            finalize_cycle(bot)

        bot.telegram.close.assert_called_once_with()

    def test_telegram_is_closed_when_an_existing_error_is_active(self):
        bot = Mock()
        bot.performance.save.side_effect = OSError("disk unavailable")

        finalize_cycle(bot, exception_active=True)

        bot.performance.save.assert_called_once_with()
        bot.telegram.close.assert_called_once_with()

    def test_saved_performance_is_not_saved_twice_but_transport_is_closed(self):
        bot = Mock()

        finalize_cycle(bot, performance_saved_before_report=True)

        bot.performance.save.assert_not_called()
        bot.telegram.close.assert_called_once_with()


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

    def test_untrusted_market_error_cannot_inject_markdown_table_rows(self):
        summary = build_cycle_health_summary(
            {
                "BTC/USD": {
                    "status": "ERROR",
                    "error": "timeout\n| INJECTED | [click](https://example.invalid)",
                },
                "XAU/USD": {"status": "ERROR", "error": "unavailable"},
            },
            ["BTC/USD", "XAU/USD"],
            analyzed_timeframes=0,
        )
        self.assertNotIn("\n| INJECTED |", summary)
        self.assertIn("timeout / INJECTED / [click](https://example.invalid)", summary)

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

    def test_non_sequence_candidates_fail_closed(self):
        for candidates in (None, {}, "not-a-candidate-list"):
            with self.subTest(candidates=candidates):
                self.assertEqual(register_approved_candidates(self.bot, candidates), [])
        self.bot.register_and_send.assert_not_called()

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


class MonitoringReportCorruptRecordTests(unittest.TestCase):
    def test_invalid_target_counter_does_not_abort_open_position_report(self):
        bot = Mock()
        bot.performance.records = [{
            "id": "bad-counter",
            "market": "BTC/USD",
            "direction": "LONG",
            "status": "OPEN",
            "timeframe": "1h",
            "entry": 100.0,
            "stop_loss": 95.0,
            "take_profits": [105.0, 110.0, 115.0],
            "highest_target_hit": "not-an-integer",
            "confidence": 80.0,
            "position_size": {"risk_budget": 10.0},
        }]
        with patch("run_cycle.audit_instrument_consistency", return_value={"findings": []}):
            report = monitoring_report(bot, {})

        self.assertIn("سیگنال شماره #bad-counter", report)
        self.assertIn("هنوز هدفی ثبت نشده", report)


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



class PerpetualMarketInputGateTests(unittest.TestCase):
    def setUp(self):
        from run_cycle import has_valid_perpetual_market_data
        self.validate = has_valid_perpetual_market_data

    @staticmethod
    def valid_item(symbol="BTC-SWAP-USDT", source="TOOBIT_PERPETUAL",
                   instrument_type="USDT_PERPETUAL", multiplier=1):
        return {
            "status": "OK",
            "data_source": source,
            "source_symbol": symbol,
            "trading_rules": {
                "instrument_type": instrument_type,
                "contract_multiplier": multiplier,
            },
        }

    def test_accepts_exact_btc_perpetual_contract(self):
        self.assertTrue(self.validate("BTC/USD", self.valid_item()))

    def test_accepts_exact_xau_perpetual_contract(self):
        self.assertTrue(self.validate(
            "XAU/USD", self.valid_item(symbol="XAU-SWAP-USDT", multiplier="1")
        ))

    def test_rejects_spot_source(self):
        self.assertFalse(self.validate(
            "BTC/USD", self.valid_item(source="TOOBIT_SPOT")
        ))

    def test_rejects_cross_market_contract_symbol(self):
        self.assertFalse(self.validate(
            "BTC/USD", self.valid_item(symbol="XAU-SWAP-USDT")
        ))

    def test_rejects_wrong_instrument_type(self):
        self.assertFalse(self.validate(
            "BTC/USD", self.valid_item(instrument_type="SPOT")
        ))

    def test_rejects_missing_or_invalid_contract_multiplier(self):
        for multiplier in (None, 0, -1, float("nan"), True, "invalid"):
            with self.subTest(multiplier=multiplier):
                self.assertFalse(self.validate(
                    "BTC/USD", self.valid_item(multiplier=multiplier)
                ))

    def test_rejects_unknown_market_and_non_ok_payload(self):
        self.assertFalse(self.validate("ETH/USD", self.valid_item()))
        invalid = self.valid_item()
        invalid["status"] = "ERROR"
        self.assertFalse(self.validate("BTC/USD", invalid))


if __name__ == "__main__":
    unittest.main(verbosity=2)
