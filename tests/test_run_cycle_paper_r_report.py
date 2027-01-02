import unittest
from datetime import datetime, timezone, timedelta
from types import SimpleNamespace
from unittest.mock import Mock, patch

RECENT_CANDLE_MS = int((datetime.now(timezone.utc).timestamp() + 3600) * 1000)

import run_cycle


class RunCyclePaperRReportTests(unittest.TestCase):

    def make_bot(self, records):
        return SimpleNamespace(
            MARKETS=("BTC/USD", "XAU/USD"),
            performance=SimpleNamespace(
                records=records,
                statistics=lambda: {
                    "open_signals": 0,
                    "closed_signals": len([
                        item for item in records
                        if isinstance(item, dict)
                        and item.get("status") == "CLOSED"
                    ]),
                    "wins": 1,
                    "losses": 1,
                    "review_required": sum(
                        isinstance(item, dict)
                        and item.get("status") == "REVIEW_REQUIRED"
                        for item in records
                    ),
                },
            ),
            normalize_candles=lambda value: value,
        )

    def test_periodic_report_includes_paper_r_report(self):
        records = [
            {
                "market": "BTC/USD",
                "direction": "LONG",
                "mode": "PAPER_ONLY",
                "status": "CLOSED",
                "result": "WIN",
                "evaluation_status": "TP3_TOUCHED",
                "entry": 100,
                "stop_loss": 95,
                "take_profits": [105, 110, 115],
                "highest_target_hit": 3,
                "exit_price": 115,
            },
            {
                "market": "XAU/USD",
                "direction": "SHORT",
                "mode": "PAPER_ONLY",
                "status": "CLOSED",
                "result": "LOSS",
                "evaluation_status": "STOP_LOSS_TOUCHED",
                "entry": 100,
                "stop_loss": 105,
                "take_profits": [95, 90, 85],
                "highest_target_hit": 0,
                "exit_price": 105,
            },
        ]

        bot = self.make_bot(records)

        report = run_cycle.build_report(
            bot,
            {
                "BTC/USD": {"status": "ERROR"},
                "XAU/USD": {"status": "ERROR"},
            },
        )

        self.assertIn("PAPER ONLY", report)
        self.assertIn("گزارش عملکرد آزمایشی فندق", report)
        self.assertIn("عملکرد کلی", report)
        self.assertIn("بیت‌کوین", report)
        self.assertIn("قرارداد دائمی طلا (XAU-SWAP-USDT)", report)
        self.assertIn("۲٫۰۰R", report)
        self.assertIn("-۱٫۰۰R", report)

    def test_periodic_report_excludes_closed_trade_details_but_keeps_history_stats(self):
        records = [
            {
                "id": "OLD-CLOSED-TRADE-987",
                "market": "BTC/USD",
                "direction": "LONG",
                "mode": "PAPER_ONLY",
                "status": "CLOSED",
                "result": "WIN",
                "evaluation_status": "TP3_TOUCHED",
                "entry": 100,
                "stop_loss": 95,
                "take_profits": [105, 110, 115],
                "highest_target_hit": 3,
                "exit_price": 115,
                "created_at": "2026-12-24T10:00:00Z",
                "closed_at": "2026-12-24T11:00:00Z",
            },
        ]

        bot = self.make_bot(records)

        report = run_cycle.build_report(
            bot,
            {
                "BTC/USD": {"status": "ERROR"},
                "XAU/USD": {"status": "ERROR"},
            },
        )

        self.assertIn("معاملات بسته‌شده: 1", report)
        self.assertIn("عملکرد کلی", report)
        self.assertNotIn("جزئیات آخرین معاملات بسته‌شده", report)
        self.assertNotIn("OLD-CLOSED-TRADE-987", report)
        self.assertNotIn("قیمت خروج ثبت‌شده", report)

    def test_periodic_report_discloses_r_calculation_assumptions(self):
        bot = self.make_bot([])

        report = run_cycle.build_report(
            bot,
            {
                "BTC/USD": {"status": "ERROR"},
                "XAU/USD": {"status": "ERROR"},
            },
        )

        self.assertIn("حجم خروج هر هدف مطابق گام و حداقل حجم معتبر قرارداد", report)
        self.assertIn("کارمزد و لغزش قیمت", report)
        self.assertIn("تضمین عملکرد آینده نیست", report)

    def test_report_due_uses_two_hour_utc_buckets(self):
        state = {}
        before_boundary = datetime(2026, 12, 27, 1, 59, tzinfo=timezone.utc)
        at_boundary = datetime(2026, 12, 27, 2, 0, tzinfo=timezone.utc)

        first_bucket, first_due = run_cycle.report_due(state, before_boundary)
        second_bucket, second_due = run_cycle.report_due(
            {"last_report_bucket": first_bucket},
            before_boundary,
        )
        next_bucket, next_due = run_cycle.report_due(
            {"last_report_bucket": first_bucket},
            at_boundary,
        )

        self.assertEqual(first_bucket, "2026-12-27T00:00:00+00:00")
        self.assertTrue(first_due)
        self.assertFalse(second_due)
        self.assertEqual(next_bucket, "2026-12-27T02:00:00+00:00")
        self.assertTrue(next_due)

    def test_report_due_normalizes_timezone_offsets_to_utc(self):
        local_time = datetime(
            2026, 12, 27, 5, 30,
            tzinfo=timezone(timedelta(hours=3, minutes=30)),
        )
        bucket, due = run_cycle.report_due({}, local_time)

        self.assertEqual(bucket, "2026-12-27T02:00:00+00:00")
        self.assertTrue(due)

    def test_periodic_report_persists_bucket_only_after_successful_delivery(self):
        bot = SimpleNamespace(
            telegram=SimpleNamespace(send_status=Mock(return_value=True))
        )
        now = datetime(2026, 12, 27, 2, 5, tzinfo=timezone.utc)

        with (
            patch.object(run_cycle, "load_report_state", return_value={}),
            patch.object(run_cycle, "save_report_state") as save_state,
            patch.object(run_cycle, "build_report", side_effect=AssertionError("historical report must not be used")),
            patch.object(run_cycle, "build_live_monitor_report", return_value="live report") as build,
        ):
            sent = run_cycle.send_periodic_report(bot, {}, now=now)

        self.assertTrue(sent)
        bot.telegram.send_status.assert_called_once_with("live report")
        build.assert_called_once_with(bot, {})
        save_state.assert_called_once_with({
            "last_report_bucket": "2026-12-27T02:00:00+00:00",
            "last_report_sent_at": "2026-12-27T02:05:00+00:00",
        })

    def test_failed_periodic_delivery_does_not_advance_bucket(self):
        bot = SimpleNamespace(
            telegram=SimpleNamespace(send_status=Mock(return_value=False))
        )
        now = datetime(2026, 12, 27, 2, 5, tzinfo=timezone.utc)

        with (
            patch.object(run_cycle, "load_report_state", return_value={}),
            patch.object(run_cycle, "save_report_state") as save_state,
            patch.object(run_cycle, "build_report", side_effect=AssertionError("historical report must not be used")),
            patch.object(run_cycle, "build_live_monitor_report", return_value="live report"),
        ):
            sent = run_cycle.send_periodic_report(bot, {}, now=now)

        self.assertFalse(sent)
        bot.telegram.send_status.assert_called_once_with("live report")
        save_state.assert_not_called()

    def test_report_due_schedule_bucket_is_logged_for_delivery_audit(self):
        now = datetime(2026, 12, 27, 2, 5, tzinfo=timezone.utc)
        bucket, due = run_cycle.report_due({}, now)

        self.assertEqual(bucket, "2026-12-27T02:00:00+00:00")
        self.assertTrue(due)

        already_sent_bucket, already_due = run_cycle.report_due(
            {"last_report_bucket": bucket},
            now,
        )
        self.assertEqual(already_sent_bucket, bucket)
        self.assertFalse(already_due)

    def test_periodic_report_is_not_resent_in_same_two_hour_bucket(self):
        bucket = "2026-12-27T02:00:00+00:00"
        bot = SimpleNamespace(
            telegram=SimpleNamespace(send_status=Mock(return_value=True))
        )
        now = datetime(2026, 12, 27, 2, 55, tzinfo=timezone.utc)

        with (
            patch.object(
                run_cycle, "load_report_state",
                return_value={"last_report_bucket": bucket},
            ),
            patch.object(run_cycle, "save_report_state") as save_state,
            patch.object(run_cycle, "build_report") as build,
        ):
            sent = run_cycle.send_periodic_report(bot, {}, now=now)

        self.assertFalse(sent)
        bot.telegram.send_status.assert_not_called()
        build.assert_not_called()
        save_state.assert_not_called()

    def test_closed_history_shows_only_latest_five_closed_records(self):
        records = [
            {
                "id": index,
                "status": "CLOSED",
                "closed_at": f"2026-12-{index:02d}T12:00:00+00:00",
                "take_profits": [],
            }
            for index in range(1, 8)
        ]

        report = run_cycle.closed_history_report(
            self.make_bot(records),
            limit=5,
        )

        self.assertIn("معامله #7", report)
        self.assertIn("معامله #3", report)
        self.assertNotIn("معامله #2", report)
        self.assertNotIn("معامله #1", report)

    def test_closed_history_excludes_open_and_review_records(self):
        records = [
            {
                "id": "CLOSED-1",
                "status": "CLOSED",
                "closed_at": "2026-12-24T12:00:00Z",
                "take_profits": [],
            },
            {
                "id": "OPEN-1",
                "status": "OPEN",
                "closed_at": "2026-12-24T13:00:00Z",
                "take_profits": [],
            },
            {
                "id": "REVIEW-1",
                "status": "REVIEW_REQUIRED",
                "closed_at": "2026-12-24T14:00:00Z",
                "take_profits": [],
            },
        ]

        report = run_cycle.closed_history_report(
            self.make_bot(records)
        )

        self.assertIn("CLOSED-1", report)
        self.assertNotIn("OPEN-1", report)
        self.assertNotIn("REVIEW-1", report)

    def test_closed_history_sorts_iso_and_numeric_timestamps(self):
        records = [
            {
                "id": "OLDER",
                "status": "CLOSED",
                "closed_at": "2026-12-24T10:00:00Z",
                "take_profits": [],
            },
            {
                "id": "NEWER",
                "status": "CLOSED",
                "closed_at": 1798113600,
                "take_profits": [],
            },
            {
                "id": "INVALID",
                "status": "CLOSED",
                "closed_at": "not-a-date",
                "take_profits": [],
            },
        ]

        report = run_cycle.closed_history_report(
            self.make_bot(records)
        )

        self.assertLess(
            report.index("معامله #NEWER"),
            report.index("معامله #OLDER"),
        )
        self.assertLess(
            report.index("معامله #OLDER"),
            report.index("معامله #INVALID"),
        )

    def test_monitoring_report_shows_exact_instrument_metadata_evidence(self):
        record = {
            "id": 78,
            "market": "BTC/USD",
            "direction": "LONG",
            "status": "REVIEW_REQUIRED",
            "entry": 50000,
            "stop_loss": 49000,
            "take_profits": [51500, 52000, 53000],
            "highest_target_hit": 0,
            "evaluation_status": "INSTRUMENT_SOURCE_MISMATCH",
            "market_context": {
                "data_source": "TOOBIT_SPOT",
                "contract_symbol": "BTCUSDT",
                "instrument_type": "SPOT",
                "contract_multiplier": 1.0,
            },
            "position_size": {
                "risk_budget": 10.0,
                "symbol": "BTCUSDT",
                "instrument_type": "SPOT",
                "quantity_unit": "BASE_ASSET",
                "sizing_mode": "LEGACY",
                "contract_multiplier": 1.0,
            },
        }
        bot = self.make_bot([record])
        market_results = {
            "BTC/USD": {
                "status": "OK",
                "data_source": "TOOBIT_PERPETUAL",
                "source_symbol": "BTC-SWAP-USDT",
                "trading_rules": {
                    "instrument_type": "USDT_PERPETUAL",
                    "contract_multiplier": 0.001,
                },
            }
        }

        report = run_cycle.monitoring_report(bot, market_results)

        self.assertIn("TOOBIT_SPOT", report)
        self.assertIn("BTCUSDT", report)
        self.assertIn("BASE_ASSET", report)
        self.assertIn("LEGACY", report)
        self.assertIn("BTC-SWAP-USDT", report)
        self.assertIn("USDT_PERPETUAL", report)
        self.assertIn("ریسک PAPER آن تا بررسی دستی آزاد نمی‌شود", report)
        self.assertEqual(record["status"], "REVIEW_REQUIRED")
        self.assertEqual(record["position_size"]["risk_budget"], 10.0)

    def test_monitoring_report_explains_ambiguous_signal(self):
        records = [
            {
                "id": 77,
                "market": "BTC/USD",
                "direction": "LONG",
                "status": "REVIEW_REQUIRED",
                "entry": 100,
                "stop_loss": 95,
                "take_profits": [105, 110, 115],
                "highest_target_hit": 0,
                "evaluation_status": "AMBIGUOUS_SAME_CANDLE",
                "ambiguous_candle_time": RECENT_CANDLE_MS,
                "last_evaluated_candle_time": RECENT_CANDLE_MS,
            }
        ]

        bot = self.make_bot(records)

        report = run_cycle.monitoring_report(bot, {})

        self.assertIn("نیازمند بررسی", report)
        self.assertIn("سیگنال شماره #77", report)
        self.assertIn("حد سود و حد ضرر در یک کندل لمس شده‌اند", report)
        self.assertIn("ترتیب برخورد از داده OHLC قابل تشخیص نیست", report)
        self.assertNotIn("سیگنال شماره #77 — باز", report)


if __name__ == "__main__":
    unittest.main(verbosity=2)
