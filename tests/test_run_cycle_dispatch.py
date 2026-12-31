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
                "data_source": "TOOBIT_PERPETUAL",
                "source_symbol": "BTC-SWAP-USDT",
                "trading_rules": {
                    "market": "BTC/USD",
                    "symbol": "BTC-SWAP-USDT",
                    "instrument_type": "USDT_PERPETUAL",
                    "quantity_unit": "CONTRACTS",
                    "lot_size_unit": "BASE_ASSET",
                    "contract_multiplier": 0.001,
                },
                "best_bid": 99.9,
                "best_ask": 100.1,
                "book_mid_price": 100.0,
                "book_time": now_ms - 1000,
                "book_age_seconds": 1.0,
                "book_source": "TOOBIT_PERPETUAL_BEST_BID_ASK",
                "candles": [candle(now_ms - 960_000, 100)],
                "timeframes": {
                    "1m": [candle(now_ms - 120_000, 100)],
                    "1h": [candle(now_ms - 3_660_000, 100)],
                    "4h": [candle(now_ms - 14_460_000, 100)],
                },
            },
            "XAU/USD": {
                "status": "OK",
                "data_source": "TOOBIT_PERPETUAL",
                "source_symbol": "XAU-SWAP-USDT",
                "trading_rules": {
                    "market": "XAU/USD",
                    "symbol": "XAU-SWAP-USDT",
                    "instrument_type": "USDT_PERPETUAL",
                    "quantity_unit": "CONTRACTS",
                    "lot_size_unit": "BASE_ASSET",
                    "contract_multiplier": 1.0,
                },
                "best_bid": 199.9,
                "best_ask": 200.1,
                "book_mid_price": 200.0,
                "book_time": now_ms - 1000,
                "book_age_seconds": 1.0,
                "book_source": "TOOBIT_PERPETUAL_BEST_BID_ASK",
                "candles": [candle(now_ms - 960_000, 200)],
                "timeframes": {
                    "1m": [candle(now_ms - 120_000, 200)],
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

    def test_missing_1m_feed_never_settles_open_positions_from_coarse_candles(self):
        for item in self.market_results.values():
            item["timeframes"].pop("1m", None)

        run_cycle.run_cycle()

        self.assertEqual(self.bot.evaluate_market_performance.call_count, 6)
        for call in self.bot.evaluate_market_performance.call_args_list:
            self.assertEqual(call.args[1], [])
            self.assertEqual(call.kwargs["interval_ms"], run_cycle.INTERVALS["1m"])
            self.assertIsNone(call.kwargs.get("instrument_context"))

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

    def test_full_run_cycle_sends_best_watch_only_candidate_without_registering_risk(self):
        audit_record = Mock()
        slot_check = Mock(return_value=False)
        self.bot.opportunity_audit = SimpleNamespace(
            record=audit_record,
            has_timeframe_slot_status=slot_check,
        )
        now_ms = int(time.time() * 1000)
        btc_watch = {
            "market": "BTC/USD",
            "signal": "LONG",
            "quality_score": 91.5,
            "timeframe": "4h",
            "signal_candle_time": now_ms,
            "watch_only": True,
            "risk": {
                "entry": 50000.0,
                "stop_loss": 49000.0,
                "take_profits": [51500.0, 52000.0, 53000.0],
            },
        }
        xau_watch = {
            "market": "XAU/USD",
            "signal": "SHORT",
            "quality_score": 94.0,
            "timeframe": "4h",
            "signal_candle_time": now_ms,
            "watch_only": True,
            "risk": {
                "entry": 2000.0,
                "stop_loss": 2020.0,
                "take_profits": [1970.0, 1960.0, 1940.0],
            },
        }
        self.bot.analyze_market.side_effect = [
            btc_watch, None, xau_watch, None,
        ]

        run_cycle.run_cycle()

        self.bot.register_and_send.assert_not_called()
        self.bot.telegram.send_status.assert_called_once()
        message = self.bot.telegram.send_status.call_args.args[0]
        self.assertIn("WATCH ONLY", message)
        self.assertIn("XAU/USD", message)
        self.assertIn("94.0/100", message)
        self.assertIn("2,000.0000", message)
        self.assertIn("2,020.0000", message)
        self.assertIn("1,940.0000", message)
        self.assertIn("معامله‌ای ثبت نمی‌شود", message)
        self.assertEqual(slot_check.call_count, 2)
        statuses = [call.args[3] for call in audit_record.call_args_list]
        self.assertEqual(statuses.count("RANKED_WATCH_ONLY"), 2)
        self.assertEqual(statuses.count("WATCH_ONLY_SENT"), 1)
        self.bot.performance.save.assert_called_once()
        self.bot.telegram.close.assert_called_once()

    def test_active_duplicate_candidate_is_reported_watch_only_without_registration(self):
        audit_record = Mock()
        slot_check = Mock(return_value=False)
        self.bot.opportunity_audit = SimpleNamespace(
            record=audit_record,
            has_timeframe_slot_status=slot_check,
        )
        self.bot.performance.records_snapshot.return_value = [{
            "id": 7,
            "market": "BTC/USD",
            "timeframe": "4h",
            "status": "REVIEW_REQUIRED",
            "created_at": "2026-12-27T08:29:51+00:00",
        }]
        candidate = {
            "market": "BTC/USD",
            "signal": "SHORT",
            "quality_score": 81.0,
            "timeframe": "4h",
            "signal_candle_time": int(time.time() * 1000),
            "risk": {
                "entry": 50000.0,
                "stop_loss": 51000.0,
                "take_profits": [48500.0, 48000.0, 47000.0],
            },
        }

        registered = run_cycle.register_approved_candidates(
            self.bot, [candidate]
        )

        self.assertEqual(registered, [])
        self.bot.register_and_send.assert_not_called()
        self.bot.telegram.send_status.assert_called_once()
        message = self.bot.telegram.send_status.call_args.args[0]
        self.assertIn("WATCH ONLY", message)
        self.assertIn("BTC/USD", message)
        self.assertIn("81.0/100", message)
        self.assertIn("شناسه 7", message)
        self.assertIn("REVIEW_REQUIRED", message)
        self.assertIn("هیچ معامله یا ریسک جدیدی ثبت نمی‌شود", message)
        statuses = [call.args[3] for call in audit_record.call_args_list]
        self.assertIn("RANKED_DUPLICATE_BLOCKED_WATCH_ONLY", statuses)
        self.assertIn("WATCH_ONLY_SENT", statuses)
        self.assertEqual(slot_check.call_count, 2)

    def test_open_duplicate_candidate_is_reported_watch_only(self):
        audit_record = Mock()
        self.bot.opportunity_audit = SimpleNamespace(
            record=audit_record,
            has_timeframe_slot_status=Mock(return_value=False),
        )
        self.bot.performance.records_snapshot.return_value = [{
            "id": 12,
            "market": "XAU/USD",
            "timeframe": "1h",
            "status": "OPEN",
            "created_at": "2026-12-27T08:29:51+00:00",
        }]
        candidate = {
            "market": "XAU/USD",
            "signal": "LONG",
            "quality_score": 88.0,
            "timeframe": "1h",
            "signal_candle_time": int(time.time() * 1000),
            "risk": {
                "entry": 2000.0,
                "stop_loss": 1980.0,
                "take_profits": [2030.0, 2040.0, 2060.0],
            },
        }

        registered = run_cycle.register_approved_candidates(self.bot, [candidate])

        self.assertEqual(registered, [])
        self.bot.register_and_send.assert_not_called()
        self.bot.telegram.send_status.assert_called_once()
        message = self.bot.telegram.send_status.call_args.args[0]
        self.assertIn("WATCH ONLY", message)
        self.assertIn("شناسه 12", message)
        self.assertIn("OPEN", message)
        self.assertIn("هیچ معامله یا ریسک جدیدی ثبت نمی‌شود", message)

    def test_duplicate_watch_only_does_not_prevent_other_market_registration(self):
        audit_record = Mock()
        self.bot.opportunity_audit = SimpleNamespace(
            record=audit_record,
            has_timeframe_slot_status=Mock(return_value=False),
        )
        self.bot.performance.records_snapshot.return_value = [{
            "id": 7,
            "market": "BTC/USD",
            "timeframe": "4h",
            "status": "REVIEW_REQUIRED",
            "created_at": "2026-12-27T08:29:51+00:00",
        }]
        duplicate_btc = {
            "market": "BTC/USD",
            "signal": "SHORT",
            "quality_score": 94.0,
            "timeframe": "4h",
            "signal_candle_time": int(time.time() * 1000),
        }
        valid_xau = {
            "market": "XAU/USD",
            "signal": "LONG",
            "quality_score": 89.0,
            "timeframe": "4h",
            "signal_candle_time": int(time.time() * 1000),
        }
        self.bot.register_and_send.return_value = 21

        registered = run_cycle.register_approved_candidates(
            self.bot, [duplicate_btc, valid_xau]
        )

        self.assertEqual(registered, [21])
        self.bot.register_and_send.assert_called_once_with(valid_xau)
        self.bot.telegram.send_status.assert_not_called()
        statuses = [call.args[3] for call in audit_record.call_args_list]
        self.assertIn("RANKED_DUPLICATE_BLOCKED_WATCH_ONLY", statuses)
        self.assertNotIn("WATCH_ONLY_SENT", statuses)

    def test_opportunity_audit_exception_does_not_block_paper_signal_analysis(self):
        capture = Mock(side_effect=RuntimeError("simulated audit failure"))
        self.bot.opportunity_audit = SimpleNamespace(
            capture_forward_candles=capture
        )
        candidate = {
            "market": "BTC/USD",
            "signal": "LONG",
            "quality_score": 90.0,
            "timeframe": "4h",
        }
        self.bot.analyze_market.side_effect = [candidate, None, None, None]

        run_cycle.run_cycle()

        self.assertEqual(self.bot.analyze_market.call_count, 4)
        self.bot.register_and_send.assert_called_once_with(candidate)
        self.assertEqual(capture.call_count, 4)
        self.bot.performance.save.assert_called_once()
        self.bot.telegram.close.assert_called_once()

    def test_invalid_opportunity_audit_result_does_not_block_paper_analysis(self):
        capture = Mock(return_value=None)
        self.bot.opportunity_audit = SimpleNamespace(
            capture_forward_candles=capture
        )
        candidate = {
            "market": "XAU/USD",
            "signal": "SHORT",
            "quality_score": 92.0,
            "timeframe": "4h",
        }
        self.bot.analyze_market.side_effect = [None, None, candidate, None]

        run_cycle.run_cycle()

        self.assertEqual(self.bot.analyze_market.call_count, 4)
        self.bot.register_and_send.assert_called_once_with(candidate)
        self.assertEqual(capture.call_count, 4)
        self.bot.performance.save.assert_called_once()
        self.bot.telegram.close.assert_called_once()

    def test_spot_identity_rejection_skips_analysis_and_lifecycle_for_that_market(self):
        self.market_results["BTC/USD"]["data_source"] = "TOOBIT_SPOT"

        run_cycle.run_cycle()

        self.assertEqual(self.bot.analyze_market.call_count, 2)
        self.assertTrue(all(call.args[0] == "XAU/USD"
                            for call in self.bot.analyze_market.call_args_list))
        self.assertEqual(self.bot.evaluate_market_performance.call_count, 3)
        self.assertTrue(all(call.args[0] == "XAU/USD"
                            for call in self.bot.evaluate_market_performance.call_args_list))
        self.bot.register_and_send.assert_not_called()

    def test_wrong_contract_symbol_skips_analysis_and_lifecycle_for_that_market(self):
        self.market_results["BTC/USD"]["trading_rules"]["symbol"] = "BTCUSDT"

        run_cycle.run_cycle()

        self.assertEqual(self.bot.analyze_market.call_count, 2)
        self.assertTrue(all(call.args[0] == "XAU/USD"
                            for call in self.bot.analyze_market.call_args_list))
        self.assertEqual(self.bot.evaluate_market_performance.call_count, 3)
        self.assertTrue(all(call.args[0] == "XAU/USD"
                            for call in self.bot.evaluate_market_performance.call_args_list))
        self.bot.register_and_send.assert_not_called()

    def test_verified_perpetual_quote_context_is_forwarded_to_all_lifecycle_checks(self):
        run_cycle.run_cycle()
        calls = self.bot.evaluate_market_performance.call_args_list
        self.assertEqual(len(calls), 6)
        btc_call = next(
            call for call in calls
            if call.args[0] == "BTC/USD" and call.kwargs.get("timeframe") == "15m"
        )
        context = btc_call.kwargs["instrument_context"]
        self.assertEqual(context["data_source"], "TOOBIT_PERPETUAL")
        self.assertEqual(context["contract_symbol"], "BTC-SWAP-USDT")
        self.assertEqual(context["best_bid"], 99.9)
        self.assertEqual(context["best_ask"], 100.1)
        self.assertEqual(context["book_mid_price"], 100.0)
        self.assertEqual(context["book_time"], self.market_results["BTC/USD"]["book_time"])

    def test_only_highest_quality_candidate_is_registered_globally_per_timeframe(self):
        candidates = [
            {"market": "BTC/USD", "signal": "LONG", "quality_score": 72, "timeframe": "4h"},
            {"market": "XAU/USD", "signal": "SHORT", "quality_score": 91, "timeframe": "4h"},
            {"market": "BTC/USD", "signal": "SHORT", "quality_score": 80, "timeframe": "1h"},
            {"market": "XAU/USD", "signal": "LONG", "quality_score": 86, "timeframe": "1h"},
        ]
        self.bot.register_and_send.side_effect = [11, 12, 13, 14]
        registered = run_cycle.register_approved_candidates(self.bot, candidates)
        self.assertEqual(registered, [11, 12])
        self.assertEqual(self.bot.register_and_send.call_count, 2)
        self.assertEqual(
            self.bot.register_and_send.call_args_list,
            [
                unittest.mock.call(candidates[1]),
                unittest.mock.call(candidates[3]),
            ],
        )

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
            "market": "BTC/USD",
            "timeframe": "4h",
            "created_at": datetime.now(timezone.utc).isoformat(),
        }]
        candidate = {"market": "BTC/USD", "signal": "LONG", "quality_score": 90, "timeframe": "4h"}
        self.assertEqual(run_cycle.register_approved_candidates(self.bot, [candidate]), [])
        self.bot.register_and_send.assert_not_called()

    def test_occupied_global_slot_surfaces_best_candidate_as_deduplicated_watch_only(self):
        from datetime import datetime, timezone

        audit_record = Mock()
        slot_check = Mock(return_value=False)
        self.bot.opportunity_audit = SimpleNamespace(
            record=audit_record,
            has_timeframe_slot_status=slot_check,
        )
        self.bot.performance.records_snapshot.return_value = [{
            "id": 31,
            "market": "BTC/USD",
            "timeframe": "4h",
            "status": "OPEN",
            "created_at": datetime.now(timezone.utc).isoformat(),
        }]
        lower = {
            "market": "BTC/USD", "signal": "LONG", "quality_score": 82.0,
            "timeframe": "4h", "signal_candle_time": int(time.time() * 1000),
            "risk": {"entry": 50000, "stop_loss": 49000,
                     "take_profits": [51000, 52000, 53000]},
        }
        best = {
            "market": "XAU/USD", "signal": "SHORT", "quality_score": 94.0,
            "timeframe": "4h", "signal_candle_time": int(time.time() * 1000),
            "risk": {"entry": 2000, "stop_loss": 2020,
                     "take_profits": [1980, 1960, 1940]},
        }

        registered = run_cycle.register_approved_candidates(self.bot, [lower, best])

        self.assertEqual(registered, [])
        self.bot.register_and_send.assert_not_called()
        self.bot.telegram.send_status.assert_called_once()
        message = self.bot.telegram.send_status.call_args.args[0]
        self.assertIn("WATCH ONLY", message)
        self.assertIn("XAU/USD", message)
        self.assertIn("94.0/100", message)
        self.assertIn("سهمیه جهانی 4h", message)
        self.assertIn("هیچ معامله یا ریسک PAPER ثبت نمی‌شود", message)
        self.assertEqual(slot_check.call_count, 2)
        statuses = [call.args[3] for call in audit_record.call_args_list]
        self.assertIn("RANKED_SLOT_BLOCKED_WATCH_ONLY", statuses)
        self.assertIn("WATCH_ONLY_SENT", statuses)

    def test_occupied_global_slot_suppresses_duplicate_watch_only_alert(self):
        from datetime import datetime, timezone

        self.bot.opportunity_audit = SimpleNamespace(
            record=Mock(),
            has_timeframe_slot_status=Mock(return_value=True),
        )
        self.bot.performance.records_snapshot.return_value = [{
            "id": 32,
            "market": "BTC/USD",
            "timeframe": "1h",
            "status": "OPEN",
            "created_at": datetime.now(timezone.utc).isoformat(),
        }]
        candidate = {
            "market": "XAU/USD", "signal": "SHORT", "quality_score": 90.0,
            "timeframe": "1h", "signal_candle_time": int(time.time() * 1000),
            "risk": {"entry": 2000, "stop_loss": 2020,
                     "take_profits": [1980, 1960, 1940]},
        }

        registered = run_cycle.register_approved_candidates(self.bot, [candidate])

        self.assertEqual(registered, [])
        self.bot.register_and_send.assert_not_called()
        self.bot.telegram.send_status.assert_not_called()

    def test_daily_slot_blocker_log_identifies_the_exact_record(self):
        from datetime import datetime, timezone

        blocker = {
            "id": 17,
            "market": "XAU/USD",
            "direction": "SHORT",
            "status": "CLOSED",
            "timeframe": "4h",
            "created_at": datetime.now(timezone.utc).isoformat(),
            "closed_at": "2026-12-27T14:00:00+00:00",
            "evaluation_status": "STOP_LOSS",
        }
        self.bot.performance.records_snapshot.return_value = [blocker]
        candidate = {
            "market": "XAU/USD", "signal": "LONG",
            "quality_score": 90, "timeframe": "4h",
        }

        with self.assertLogs("FANDOGH_CYCLE", level="INFO") as captured:
            registered = run_cycle.register_approved_candidates(self.bot, [candidate])

        self.assertEqual(registered, [])
        self.bot.register_and_send.assert_not_called()
        diagnostic = "\\n".join(captured.output)
        self.assertIn("TIMEFRAME_SLOT_OCCUPIED", diagnostic)
        self.assertIn("record_id=17", diagnostic)
        self.assertIn("market=XAU/USD", diagnostic)

    def test_no_candidate_does_not_send_repetitive_status(self):
        self.bot.analyze_market.return_value = None

        run_cycle.run_cycle()

        self.assertEqual(self.bot.analyze_market.call_count, 4)
        self.assertEqual(self.bot.evaluate_market_performance.call_count, 6)
        self.bot.register_and_send.assert_not_called()
        self.bot.telegram.send_status.assert_not_called()

        self.bot.performance.save.assert_called_once()
        self.bot.telegram.close.assert_called_once()


    def test_selects_best_candidate_globally_for_each_market_timeframe(self):
        audit_record = Mock()
        self.bot.opportunity_audit = SimpleNamespace(record=audit_record)
        candidates = [
            {"market": "BTC/USD", "signal": "LONG", "quality_score": 74, "timeframe": "4h"},
            {"market": "XAU/USD", "signal": "SHORT", "quality_score": 88, "timeframe": "4h"},
            {"market": "BTC/USD", "signal": "SHORT", "quality_score": 80, "timeframe": "1h"},
            {"market": "XAU/USD", "signal": "LONG", "quality_score": 93, "timeframe": "1h"},
        ]
        self.bot.register_and_send.side_effect = [41, 42, 43, 44]

        registered = run_cycle.register_approved_candidates(self.bot, candidates)

        self.assertEqual(registered, [41, 42])
        self.assertEqual(
            self.bot.register_and_send.call_args_list,
            [
                unittest.mock.call(candidates[1]),
                unittest.mock.call(candidates[3]),
            ],
        )
        statuses = [call.args[3] for call in audit_record.call_args_list]
        self.assertEqual(statuses.count("SELECTED_TIMEFRAME_CANDIDATE"), 2)

    def test_registration_exception_on_best_candidate_falls_back_and_is_audited(self):
        audit_record = Mock()
        self.bot.opportunity_audit = SimpleNamespace(record=audit_record)
        best = {
            "market": "BTC/USD", "signal": "LONG",
            "quality_score": 91, "timeframe": "1h",
        }
        fallback = {
            "market": "BTC/USD", "signal": "SHORT",
            "quality_score": 84, "timeframe": "1h",
        }
        self.bot.register_and_send.side_effect = [RuntimeError("simulated failure"), 52]

        registered = run_cycle.register_approved_candidates(
            self.bot, [best, fallback]
        )

        self.assertEqual(registered, [52])
        self.assertEqual(self.bot.register_and_send.call_count, 2)
        statuses = [call.args[3] for call in audit_record.call_args_list]
        self.assertIn("REGISTRATION_FAILED", statuses)
        self.assertIn("SELECTED_TIMEFRAME_CANDIDATE", statuses)
        selected = next(
            call for call in audit_record.call_args_list
            if call.args[3] == "SELECTED_TIMEFRAME_CANDIDATE"
        )
        self.assertEqual(selected.kwargs["context"]["rank"], 2)

    def test_occupied_four_hour_slot_does_not_block_one_hour_selection(self):
        from datetime import datetime, timezone

        audit_record = Mock()
        self.bot.opportunity_audit = SimpleNamespace(record=audit_record)
        self.bot.performance.records_snapshot.return_value = [{
            "market": "BTC/USD",
            "timeframe": "4h",
            "created_at": datetime.now(timezone.utc).isoformat(),
        }]
        four_hour = {
            "market": "BTC/USD", "signal": "LONG",
            "quality_score": 90, "timeframe": "4h",
        }
        one_hour = {
            "market": "XAU/USD", "signal": "SHORT",
            "quality_score": 86, "timeframe": "1h",
        }
        self.bot.register_and_send.return_value = 61

        registered = run_cycle.register_approved_candidates(
            self.bot, [four_hour, one_hour]
        )

        self.assertEqual(registered, [61])
        self.bot.register_and_send.assert_called_once_with(one_hour)
        statuses = [call.args[3] for call in audit_record.call_args_list]
        self.assertIn("SKIPPED_TIMEFRAME_SLOT", statuses)
        self.assertIn("SELECTED_TIMEFRAME_CANDIDATE", statuses)

    def test_invalid_candidate_scores_are_audited_without_blocking_valid_candidate(self):
        audit_record = Mock()
        self.bot.opportunity_audit = SimpleNamespace(record=audit_record)
        invalid_nan = {
            "market": "BTC/USD", "signal": "LONG",
            "quality_score": float("nan"), "timeframe": "1h",
        }
        invalid_bool = {
            "market": "XAU/USD", "signal": "SHORT",
            "quality_score": True, "timeframe": "1h",
        }
        below_minimum = {
            "market": "BTC/USD", "signal": "SHORT",
            "quality_score": 64.9, "timeframe": "1h",
        }
        valid = {
            "market": "XAU/USD", "signal": "LONG",
            "quality_score": 76, "timeframe": "1h",
        }
        self.bot.register_and_send.return_value = 71

        registered = run_cycle.register_approved_candidates(
            self.bot, [invalid_nan, invalid_bool, below_minimum, valid]
        )

        self.assertEqual(registered, [71])
        self.bot.register_and_send.assert_called_once_with(valid)
        statuses = [call.args[3] for call in audit_record.call_args_list]
        self.assertEqual(statuses.count("REJECTED_SELECTOR_VALIDATION"), 2)
        self.assertIn("SELECTED_TIMEFRAME_CANDIDATE", statuses)

    def test_existing_trade_blocks_the_global_timeframe_slot(self):
        from datetime import datetime, timezone
        self.bot.performance.records_snapshot.return_value = [{
            "id": 99,
            "market": "XAU/USD",
            "timeframe": "4h",
            "status": "OPEN",
            "created_at": datetime.now(timezone.utc).isoformat(),
        }]
        btc = {"market": "BTC/USD", "signal": "LONG", "quality_score": 90, "timeframe": "4h"}
        gold = {"market": "XAU/USD", "signal": "SHORT", "quality_score": 92, "timeframe": "4h"}
        self.bot.register_and_send.return_value = 101

        registered = run_cycle.register_approved_candidates(self.bot, [btc, gold])

        self.assertEqual(registered, [])
        self.bot.register_and_send.assert_not_called()

    def test_budget_blocked_best_candidate_is_sent_as_watch_only_without_registration(self):
        audit_record = Mock()
        slot_check = Mock(return_value=False)
        self.bot.opportunity_audit = SimpleNamespace(
            record=audit_record,
            has_timeframe_slot_status=slot_check,
        )
        candidate = {
            "market": "BTC/USD",
            "signal": "LONG",
            "quality_score": 91.5,
            "timeframe": "4h",
            "signal_candle_time": int(time.time() * 1000),
            "watch_only": True,
            "risk": {
                "entry": 50000.0,
                "stop_loss": 49000.0,
                "take_profits": [51500.0, 52000.0, 53000.0],
            },
        }

        registered = run_cycle.register_approved_candidates(self.bot, [candidate])

        self.assertEqual(registered, [])
        self.bot.register_and_send.assert_not_called()
        self.bot.telegram.send_status.assert_called_once()
        message = self.bot.telegram.send_status.call_args.args[0]
        self.assertIn("WATCH ONLY", message)
        self.assertIn("سقف ریسک تجمیعی PAPER تکمیل شده است", message)
        self.assertIn("معامله‌ای ثبت نمی‌شود", message)
        self.assertIn("50,000.0000", message)
        self.assertIn("49,000.0000", message)
        self.assertIn("51,500.0000", message)
        statuses = [call.args[3] for call in audit_record.call_args_list]
        self.assertIn("WATCH_ONLY_SENT", statuses)
        self.assertEqual(slot_check.call_count, 2)

    def test_watch_only_alert_is_suppressed_when_slot_was_already_notified(self):
        self.bot.opportunity_audit = SimpleNamespace(
            record=Mock(),
            has_timeframe_slot_status=Mock(return_value=True),
        )
        candidate = {
            "market": "XAU/USD",
            "signal": "SHORT",
            "quality_score": 88.0,
            "timeframe": "1h",
            "signal_candle_time": int(time.time() * 1000),
            "watch_only": True,
            "risk": {
                "entry": 2000.0,
                "stop_loss": 2020.0,
                "take_profits": [1970.0, 1960.0, 1940.0],
            },
        }

        registered = run_cycle.register_approved_candidates(self.bot, [candidate])

        self.assertEqual(registered, [])
        self.bot.register_and_send.assert_not_called()
        self.bot.telegram.send_status.assert_not_called()

    def test_only_one_best_candidate_is_registered_across_both_markets_per_slot(self):
        btc = {"market": "BTC/USD", "signal": "LONG", "quality_score": 82, "timeframe": "1h"}
        gold = {"market": "XAU/USD", "signal": "SHORT", "quality_score": 88, "timeframe": "1h"}
        self.bot.register_and_send.side_effect = [201, 202]

        registered = run_cycle.register_approved_candidates(self.bot, [btc, gold])

        self.assertEqual(registered, [201])
        self.bot.register_and_send.assert_called_once_with(gold)


if __name__ == "__main__":
    unittest.main(verbosity=2)
