import os
import tempfile
import unittest
from datetime import datetime, timezone

from performance_engine import PerformanceEngine
from paper_metrics import PaperMetrics


class PerformanceEngineTests(unittest.TestCase):
    def test_long_position_with_missing_candle_moves_to_review_without_advancing_checkpoint(self):
        signal_id = self.register_long()
        checkpoint = 1_800_000_000_000
        record = self.engine.records[0]
        record["last_evaluated_candle_time"] = checkpoint
        record["created_at"] = datetime.fromtimestamp(
            (checkpoint - 120_000) / 1000, tz=timezone.utc
        ).isoformat()
        self.engine.save()

        events = self.engine.evaluate_open_signals(
            "BTC/USD",
            [{
                "time": checkpoint + 120_000,
                "open": 100.0,
                "high": 106.0,
                "low": 94.0,
            }],
            interval_ms=60_000,
        )

        updated = next(item for item in self.engine.records if item["id"] == signal_id)
        self.assertEqual(updated["status"], "REVIEW_REQUIRED")
        self.assertEqual(updated["evaluation_status"], "DATA_GAP_UNVERIFIED")
        self.assertEqual(updated["last_evaluated_candle_time"], checkpoint)
        self.assertEqual(updated["missing_candle_intervals"], 1)
        self.assertIsNone(updated.get("exit_price"))
        self.assertTrue(any(event.get("reason") == "DATA_GAP_UNVERIFIED" for event in events))

    def test_ten_hour_gap_for_short_position_is_quarantined_without_false_exit(self):
        signal_id = self.register_short()
        checkpoint = 1_800_000_000_000
        record = self.engine.records[0]
        record["last_evaluated_candle_time"] = checkpoint
        record["created_at"] = datetime.fromtimestamp(
            (checkpoint - 120_000) / 1000, tz=timezone.utc
        ).isoformat()
        self.engine.save()

        events = self.engine.evaluate_open_signals(
            "BTC/USD",
            [{
                "time": checkpoint + 601 * 60_000,
                "open": 100.0,
                "high": 106.0,
                "low": 94.0,
            }],
            interval_ms=60_000,
        )

        updated = next(item for item in self.engine.records if item["id"] == signal_id)
        self.assertEqual(updated["status"], "REVIEW_REQUIRED")
        self.assertEqual(updated["evaluation_status"], "DATA_GAP_UNVERIFIED")
        self.assertEqual(updated["last_evaluated_candle_time"], checkpoint)
        self.assertEqual(updated["missing_candle_intervals"], 600)
        self.assertIsNone(updated.get("exit_price"))
        self.assertTrue(any(event.get("reason") == "DATA_GAP_UNVERIFIED" for event in events))

    def test_missing_entry_candle_is_quarantined_without_advancing_empty_checkpoint(self):
        signal_id = self.register_long()
        entry_candle_time = 1_800_000_000_000
        record = self.engine.records[0]
        record["created_at"] = datetime.fromtimestamp(
            (entry_candle_time + 30_000) / 1000, tz=timezone.utc
        ).isoformat()
        record["last_evaluated_candle_time"] = None
        record["entry_candle_time"] = None
        self.engine.save()

        events = self.engine.evaluate_open_signals(
            "BTC/USD",
            [{
                "time": entry_candle_time + 60_000,
                "open": 100.0,
                "high": 106.0,
                "low": 94.0,
            }],
            interval_ms=60_000,
            require_entry_candle=True,
        )

        updated = next(
            item for item in self.engine.records if item["id"] == signal_id
        )
        self.assertEqual(updated["status"], "REVIEW_REQUIRED")
        self.assertEqual(updated["evaluation_status"], "DATA_GAP_UNVERIFIED")
        self.assertIsNone(updated["last_evaluated_candle_time"])
        self.assertEqual(
            updated["first_missing_candle_time"], entry_candle_time
        )
        self.assertEqual(updated["missing_candle_intervals"], 1)
        self.assertIsNone(updated.get("exit_price"))
        self.assertTrue(
            any(event.get("reason") == "DATA_GAP_UNVERIFIED" for event in events)
        )

    def test_empty_checkpoint_accepts_verified_entry_candle_and_next_candle(self):
        signal_id = self.register_long()
        entry_candle_time = 1_800_000_000_000
        record = self.engine.records[0]
        record["created_at"] = datetime.fromtimestamp(
            (entry_candle_time + 30_000) / 1000, tz=timezone.utc
        ).isoformat()
        record["last_evaluated_candle_time"] = None
        record["entry_candle_time"] = None
        self.engine.save()

        events = self.engine.evaluate_open_signals(
            "BTC/USD",
            [
                {
                    "time": entry_candle_time,
                    "open": 100.0,
                    "high": 102.0,
                    "low": 99.0,
                },
                {
                    "time": entry_candle_time + 60_000,
                    "open": 102.0,
                    "high": 106.0,
                    "low": 101.0,
                },
            ],
            interval_ms=60_000,
            require_entry_candle=True,
        )

        updated = next(
            item for item in self.engine.records if item["id"] == signal_id
        )
        self.assertEqual(updated["status"], "OPEN")
        self.assertEqual(updated["highest_target_hit"], 1)
        self.assertEqual(
            updated["last_evaluated_candle_time"],
            entry_candle_time + 60_000,
        )
        self.assertEqual(
            [event.get("level") for event in events],
            ["TP1"],
        )

    def test_contiguous_candle_after_checkpoint_still_evaluates_stop(self):
        signal_id = self.register_long()
        checkpoint = 1_800_000_000_000
        record = self.engine.records[0]
        record["last_evaluated_candle_time"] = checkpoint
        record["created_at"] = datetime.fromtimestamp(
            (checkpoint - 120_000) / 1000, tz=timezone.utc
        ).isoformat()
        self.engine.save()

        events = self.engine.evaluate_open_signals(
            "BTC/USD",
            [{
                "time": checkpoint + 60_000,
                "open": 100.0,
                "high": 101.0,
                "low": 94.0,
            }],
            interval_ms=60_000,
        )

        updated = next(item for item in self.engine.records if item["id"] == signal_id)
        self.assertEqual(updated["status"], "CLOSED")
        self.assertEqual(updated["evaluation_status"], "STOP_LOSS_TOUCHED")
        self.assertTrue(any(event.get("level") == "STOP_LOSS" for event in events))




    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.filename = os.path.join(
            self.temp_dir.name, "performance.json"
        )
        self.engine = PerformanceEngine(filename=self.filename)

    def tearDown(self):
        self.temp_dir.cleanup()

    def register_long(self):
        return self.engine.register_signal({
            "market": "BTC/USD",
            "signal": "LONG",
            "strategy": "UNIT_TEST",
            "quality_score": 85,
            "risk": {
                "entry": 100.0,
                "stop_loss": 95.0,
                "take_profits": [105.0, 110.0, 115.0],
            },
        })

    def register_short(self):
        return self.engine.register_signal({
            "market": "BTC/USD",
            "signal": "SHORT",
            "strategy": "UNIT_TEST",
            "quality_score": 85,
            "risk": {
                "entry": 100.0,
                "stop_loss": 105.0,
                "take_profits": [95.0, 90.0, 85.0],
            },
        })

    def evaluate_future_candle(self, high, low):
        candle_time = (
            self.engine.timestamp_ms(self.engine.now())
            + 60_000
        )

        return [{
            "time": candle_time,
            "high": high,
            "low": low,
        }]

    def test_nested_strategy_votes_are_persisted_and_reloaded(self):
        strategy_votes = [
            {
                "name": "TREND_FOLLOWING",
                "direction": "SHORT",
                "score": 3.0,
                "reasons": ["EMA20 below EMA50", "Price below VWAP"],
            },
            {
                "name": "MOMENTUM",
                "direction": "SHORT",
                "score": 2.0,
                "reasons": ["RSI bearish"],
            },
        ]
        signal_id = self.engine.register_signal({
            "market": "BTC/USD",
            "signal": "SHORT",
            "strategy": "MULTI_STRATEGY",
            "quality_score": 82.5,
            "risk": {
                "entry": 100.0,
                "stop_loss": 105.0,
                "take_profits": [95.0, 90.0, 85.0],
            },
            "market_context": {
                "strategy_votes": strategy_votes,
                "valid_timeframes": ["4h", "1h", "15m"],
            },
        })

        self.assertEqual(signal_id, 1)
        reloaded = PerformanceEngine(filename=self.filename)
        self.assertIsNone(reloaded.load_error)
        self.assertEqual(
            reloaded.records[0]["market_context"]["strategy_votes"],
            strategy_votes,
        )

    def test_nested_market_context_rejects_non_finite_numbers(self):
        with self.assertRaisesRegex(ValueError, "Non-finite"):
            PerformanceEngine.sanitize_market_context({
                "strategy_votes": [{"score": float("nan")}],
            })

    def test_nested_market_context_rejects_unsupported_objects(self):
        with self.assertRaisesRegex(ValueError, "Unsupported"):
            PerformanceEngine.sanitize_market_context({
                "strategy_votes": [{"unexpected": object()}],
            })

    def test_nested_market_context_enforces_depth_limit(self):
        value = {"a": {"b": {"c": {"d": {"e": "too deep"}}}}}
        with self.assertRaisesRegex(ValueError, "nesting too deep"):
            PerformanceEngine.sanitize_market_context({
                "strategy_votes": [value],
            })

    def test_signal_is_saved_and_reloaded(self):
        signal_id = self.register_long()
        self.assertEqual(signal_id, 1)

        reloaded = PerformanceEngine(filename=self.filename)
        self.assertEqual(len(reloaded.records), 1)
        self.assertEqual(reloaded.records[0]["status"], "OPEN")
        self.assertEqual(reloaded.records[0]["mode"], "PAPER_ONLY")

    def test_position_size_and_cost_model_are_persisted(self):
        signal_id = self.engine.register_signal({
            "market": "BTC/USD",
            "signal": "LONG",
            "strategy": "UNIT_TEST",
            "risk": {
                "entry": 100.0,
                "stop_loss": 95.0,
                "take_profits": [105.0, 110.0, 115.0],
                "position_size": {
                    "quantity": 0.01,
                    "quantity_unit": "BASE_ASSET",
                    "underlying_quantity": 0.01,
                    "estimated_stop_loss": 0.05,
                    "risk_budget": 0.05,
                },
            },
            "cost_model": {
                "fee_rate": 0.001,
                "slippage_bps": 5,
                "source": "TEST",
            },
        })
        reloaded = PerformanceEngine(filename=self.filename)
        record = next(item for item in reloaded.records if item["id"] == signal_id)
        self.assertEqual(record["position_size"]["underlying_quantity"], 0.01)
        self.assertEqual(record["risk_budget"], 0.05)
        self.assertEqual(record["cost_model"]["fee_rate"], 0.001)

    def test_complete_reconciled_costs_are_persisted_for_edge_quality(self):
        signal_id = self.register_long()
        self.engine.records[0]["status"] = "CLOSED"
        self.engine.records[0]["funding_included"] = False
        self.engine.save()
        costs = {
            "gross_pnl": 2.0, "fees": 0.2, "slippage_bps": 5.0,
            "slippage_cost": 0.1, "net_pnl_before_funding": 1.7,
            "funding_pnl": -0.2, "funding_included": True,
            "net_pnl": 1.5, "cost_model_source": "TEST",
            "funding_source": "TEST_FUNDING",
        }
        self.assertTrue(self.engine.update_funding_reconciliation(signal_id, {
            "funding_included": True, "funding_pnl": -0.2,
            "funding_payments": [], "funding_status": "FUNDING_APPLIED",
            "funding_base_costs_available": True,
            "funding_source": "TEST_FUNDING",
            "net_pnl_after_funding": 1.5, "costs": costs,
        }))
        reloaded = PerformanceEngine(self.filename)
        record = next(item for item in reloaded.records if item["id"] == signal_id)
        self.assertEqual(record["costs"], costs)

    def test_inconsistent_base_cost_arithmetic_is_rejected(self):
        signal_id = self.register_long()
        self.engine.records[0]["status"] = "CLOSED"
        self.engine.records[0]["funding_included"] = False
        self.engine.save()
        costs = {
            "gross_pnl": 2.0, "fees": 0.2, "slippage_bps": 5.0,
            "slippage_cost": 0.1, "net_pnl_before_funding": 1.8,
            "funding_pnl": -0.2, "funding_included": True,
            "net_pnl": 1.6, "cost_model_source": "TEST",
            "funding_source": "TEST_FUNDING",
        }
        with self.assertRaisesRegex(ValueError, "Complete net costs"):
            self.engine.update_funding_reconciliation(signal_id, {
                "funding_included": True, "funding_pnl": -0.2,
                "funding_payments": [], "funding_status": "FUNDING_APPLIED",
                "funding_base_costs_available": True,
                "funding_source": "TEST_FUNDING",
                "net_pnl_after_funding": 1.6, "costs": costs,
            })

    def test_funding_only_result_cannot_be_saved_as_net_costs(self):
        signal_id = self.register_long()
        self.engine.records[0]["status"] = "CLOSED"
        self.engine.records[0]["funding_included"] = False
        self.engine.save()
        with self.assertRaisesRegex(ValueError, "without complete base costs"):
            self.engine.update_funding_reconciliation(signal_id, {
                "funding_included": True, "funding_pnl": -0.2,
                "funding_payments": [], "funding_status": "FUNDING_APPLIED",
                "funding_base_costs_available": False,
                "net_pnl_after_funding": None,
                "costs": {"funding_included": True, "net_pnl": -0.2},
            })

    def test_event_is_persisted_and_reloaded(self):
        signal_id = self.register_long()

        event = {
            "event": "TARGET_HIT",
            "level": "TP1",
            "price": 105.0,
            "candle_time": 1234567890000,
        }

        self.assertTrue(
            self.engine.queue_event_notification(signal_id, event)
        )

        reloaded = PerformanceEngine(filename=self.filename)
        pending = reloaded.pending_event_notifications()

        self.assertEqual(len(pending), 1)
        self.assertEqual(pending[0]["event"], "TARGET_HIT")
        self.assertEqual(pending[0]["level"], "TP1")
        self.assertEqual(pending[0]["price"], 105.0)
        self.assertEqual(pending[0]["notification_status"], "PENDING")

    def test_duplicate_event_is_not_queued(self):
        signal_id = self.register_long()

        event = {
            "event": "TARGET_HIT",
            "level": "TP1",
            "price": 105.0,
            "candle_time": 1234567890000,
        }

        self.assertTrue(
            self.engine.queue_event_notification(signal_id, event)
        )

        self.assertFalse(
            self.engine.queue_event_notification(signal_id, event)
        )

        self.assertEqual(
            len(self.engine.pending_event_notifications()), 1
        )

    def test_sent_event_is_not_pending_after_reload(self):
        signal_id = self.register_long()

        event = {
            "event": "WIN",
            "level": "TP3",
            "price": 115.0,
            "candle_time": 1234567890000,
        }

        self.engine.queue_event_notification(signal_id, event)

        pending = self.engine.pending_event_notifications()
        notification_id = pending[0]["notification_id"]

        self.assertTrue(
            self.engine.mark_event_notification_sent(notification_id)
        )

        reloaded = PerformanceEngine(filename=self.filename)

        self.assertEqual(
            reloaded.pending_event_notifications(), []
        )

        saved = reloaded.records[0]["pending_events"][0]
        self.assertEqual(saved["notification_status"], "SENT")
        self.assertIsNotNone(saved["sent_at"])

    def test_long_manual_close_after_tp1_preserves_metrics(self):
        signal_id = self.register_long()

        events = self.engine.evaluate_open_signals(
            "BTC/USD",
            self.evaluate_future_candle(high=106, low=101),
        )

        self.assertTrue(
            any(event.get("level") == "TP1" for event in events)
        )

        record = self.engine.records[0]
        self.assertEqual(record["highest_target_hit"], 1)
        self.assertEqual(record["status"], "OPEN")

        self.engine.close_signal(
            signal_id,
            result="BREAKEVEN",
            exit_price=110,
        )

        reloaded = PerformanceEngine(filename=self.filename)
        saved = reloaded.records[0]

        self.assertEqual(saved["status"], "CLOSED")
        self.assertEqual(saved["highest_target_hit"], 1)
        self.assertEqual(
            saved["evaluation_status"], "MANUALLY_CLOSED"
        )

        measured_r = PaperMetrics.trade_r_multiple(saved)

        self.assertAlmostEqual(measured_r, 5 / 3)

    def test_short_manual_close_after_tp1_preserves_metrics(self):
        signal_id = self.register_short()

        events = self.engine.evaluate_open_signals(
            "BTC/USD",
            self.evaluate_future_candle(high=99, low=94),
        )

        self.assertTrue(
            any(event.get("level") == "TP1" for event in events)
        )

        record = self.engine.records[0]
        self.assertEqual(record["highest_target_hit"], 1)
        self.assertEqual(record["status"], "OPEN")

        self.engine.close_signal(
            signal_id,
            result="BREAKEVEN",
            exit_price=90,
        )

        reloaded = PerformanceEngine(filename=self.filename)
        saved = reloaded.records[0]

        self.assertEqual(saved["status"], "CLOSED")
        self.assertEqual(saved["highest_target_hit"], 1)
        self.assertEqual(
            saved["evaluation_status"], "MANUALLY_CLOSED"
        )

        measured_r = PaperMetrics.trade_r_multiple(saved)

        self.assertAlmostEqual(measured_r, 5 / 3)

    def test_long_same_candle_stop_and_target_requires_review(self):
        signal_id = self.register_long()

        events = self.engine.evaluate_open_signals(
            "BTC/USD",
            self.evaluate_future_candle(high=106, low=94),
        )

        record = self.engine.records[0]

        self.assertEqual(record["id"], signal_id)
        self.assertEqual(record["status"], "REVIEW_REQUIRED")
        self.assertEqual(
            record["evaluation_status"],
            "AMBIGUOUS_SAME_CANDLE",
        )
        self.assertEqual(record["highest_target_hit"], 0)
        self.assertIsNone(record["result"])
        self.assertIsNone(record["exit_price"])

        review_events = [
            event for event in events
            if event.get("event") == "REVIEW_REQUIRED"
        ]

        self.assertEqual(len(review_events), 1)

        pending = self.engine.pending_event_notifications()
        self.assertEqual(len(pending), 1)
        self.assertEqual(
            pending[0]["event"], "REVIEW_REQUIRED"
        )

    def test_short_same_candle_stop_and_target_requires_review(self):
        signal_id = self.register_short()

        events = self.engine.evaluate_open_signals(
            "BTC/USD",
            self.evaluate_future_candle(high=106, low=94),
        )

        record = self.engine.records[0]

        self.assertEqual(record["id"], signal_id)
        self.assertEqual(record["status"], "REVIEW_REQUIRED")
        self.assertEqual(
            record["evaluation_status"],
            "AMBIGUOUS_SAME_CANDLE",
        )
        self.assertEqual(record["highest_target_hit"], 0)
        self.assertIsNone(record["result"])
        self.assertIsNone(record["exit_price"])

        review_events = [
            event for event in events
            if event.get("event") == "REVIEW_REQUIRED"
        ]

        self.assertEqual(len(review_events), 1)

        pending = self.engine.pending_event_notifications()
        self.assertEqual(len(pending), 1)
        self.assertEqual(
            pending[0]["event"], "REVIEW_REQUIRED"
        )

    def test_ambiguous_signal_is_persisted_after_reload(self):
        self.register_long()

        self.engine.evaluate_open_signals(
            "BTC/USD",
            self.evaluate_future_candle(high=106, low=94),
        )

        reloaded = PerformanceEngine(filename=self.filename)
        saved = reloaded.records[0]

        self.assertEqual(saved["status"], "REVIEW_REQUIRED")
        self.assertEqual(
            saved["evaluation_status"],
            "AMBIGUOUS_SAME_CANDLE",
        )
        self.assertEqual(saved["highest_target_hit"], 0)

        self.assertEqual(
            len(reloaded.pending_event_notifications()), 1
        )

    def test_review_required_is_separate_from_open_and_closed_stats(self):
        review_id = self.register_short()

        self.engine.evaluate_open_signals(
            "BTC/USD",
            self.evaluate_future_candle(high=106, low=94),
        )

        open_id = self.register_long()
        closed_id = self.register_long()

        self.engine.close_signal(
            closed_id,
            result="WIN",
            exit_price=115.0,
        )

        stats = self.engine.statistics()

        self.assertEqual(stats["total_signals"], 3)
        self.assertEqual(stats["open_signals"], 1)
        self.assertEqual(stats["closed_signals"], 1)
        self.assertEqual(stats["review_required"], 1)

        self.assertEqual(stats["wins"], 1)
        self.assertEqual(stats["losses"], 0)

        open_records = self.engine.open_signals()
        open_ids = [record["id"] for record in open_records]

        self.assertEqual(open_ids, [open_id])
        self.assertNotIn(review_id, open_ids)
        self.assertNotIn(closed_id, open_ids)

        market_stats = stats["markets"]["BTC/USD"]

        self.assertEqual(market_stats["total_signals"], 3)
        self.assertEqual(market_stats["open_signals"], 1)
        self.assertEqual(market_stats["closed_signals"], 1)
        self.assertEqual(market_stats["review_required"], 1)

    def test_breakeven_percent_uses_closed_signals_only(self):
        breakeven_id = self.register_long()

        self.engine.close_signal(
            breakeven_id,
            result="BREAKEVEN",
            exit_price=100.0,
        )

        self.register_long()
        self.register_short()

        stats = self.engine.statistics()

        self.assertEqual(stats["total_signals"], 3)
        self.assertEqual(stats["closed_signals"], 1)
        self.assertEqual(stats["open_signals"], 2)
        self.assertEqual(stats["breakeven"], 1)
        self.assertEqual(stats["breakeven_percent"], 100.0)

    def test_same_candle_is_not_evaluated_twice(self):
        self.register_long()

        created_ms = self.engine.timestamp_ms(
            self.engine.records[0]["created_at"]
        )

        candle_time = created_ms + 3_600_000

        first = [{
            "time": candle_time,
            "high": 102.0,
            "low": 99.0,
        }]

        second = [{
            "time": candle_time,
            "high": 106.0,
            "low": 99.0,
        }]

        self.engine.evaluate_open_signals(
            "BTC/USD",
            first,
            interval_ms=3_600_000,
        )

        events = self.engine.evaluate_open_signals(
            "BTC/USD",
            second,
            interval_ms=3_600_000,
        )

        self.assertEqual(events, [])
        self.assertEqual(
            self.engine.records[0]["highest_target_hit"],
            0,
        )
        self.assertEqual(
            self.engine.records[0]["last_evaluated_candle_time"],
            candle_time,
        )

    def test_candle_before_signal_is_not_evaluated(self):
        self.register_long()

        created_ms = self.engine.timestamp_ms(
            self.engine.records[0]["created_at"]
        )

        candles = [{
            "time": created_ms - 3_600_000,
            "high": 106.0,
            "low": 94.0,
        }]

        events = self.engine.evaluate_open_signals(
            "BTC/USD",
            candles,
            interval_ms=3_600_000,
        )

        self.assertEqual(events, [])
        self.assertEqual(
            self.engine.records[0]["status"],
            "OPEN",
        )


    def test_statistics_exposes_measured_paper_performance(self):
        signal_id = self.register_long()
        self.engine.close_signal(
            signal_id,
            result="WIN",
            exit_price=115.0,
        )

        stats = self.engine.statistics()

        self.assertIn("paper_performance", stats)
        self.assertIn("paper_performance_by_market", stats)
        self.assertIn("paper_performance_by_strategy", stats)
        self.assertIn("paper_performance_by_timeframe", stats)
        self.assertEqual(
            stats["paper_performance"]["measured_signals"],
            1,
        )
        self.assertEqual(
            stats["paper_performance"]["expectancy_gross_r"],
            3.0,
        )
        self.assertIn(
            "BTC/USD",
            stats["paper_performance_by_market"],
        )


    def test_daily_limit_is_scoped_per_market_and_timeframe_including_closed_records(self):
        def report(market, timeframe):
            return {
                "market": market,
                "signal": "LONG",
                "strategy": "DAILY_LIMIT_TEST",
                "timeframe": timeframe,
                "enforce_daily_timeframe_uniqueness": True,
                "risk": {
                    "entry": 100.0,
                    "stop_loss": 95.0,
                    "take_profits": [105.0, 110.0, 115.0],
                    "position_size": {
                        "quantity": 10.0,
                        "quantity_unit": "CONTRACTS",
                        "underlying_quantity": 0.01,
                        "contract_multiplier": 0.001,
                        "estimated_stop_loss": 0.05,
                        "risk_budget": 0.05,
                        "symbol": "BTC-SWAP-USDT",
                        "instrument_type": "USDT_PERPETUAL",
                        "sizing_mode": "PAPER_ONLY_EXCHANGE_RULES",
                    },
                },
                "market_context": {
                    "data_source": "TOOBIT_PERPETUAL",
                    "contract_symbol": "BTC-SWAP-USDT",
                    "instrument_type": "USDT_PERPETUAL",
                    "contract_multiplier": 0.001,
                },
            }

        first = self.engine.register_signal(report("BTC/USD", "1h"))
        self.assertEqual(first, 1)
        self.engine.records[0]["status"] = "CLOSED"
        self.engine.save()

        # The same market/timeframe remains capped even after closure.
        self.assertIsNone(self.engine.register_signal(report("BTC/USD", "1h")))

        # A different market has its own independent daily slot, but only once.
        self.assertEqual(self.engine.register_signal(report("XAU/USD", "1h")), 2)
        self.assertIsNone(self.engine.register_signal(report("XAU/USD", "1h")))

    def test_daily_limit_fails_closed_on_invalid_existing_creation_timestamp(self):
        report = {
            "market": "BTC/USD",
            "signal": "LONG",
            "strategy": "DAILY_LIMIT_TEST",
            "timeframe": "1h",
            "enforce_daily_timeframe_uniqueness": True,
            "risk": {
                "entry": 100.0,
                "stop_loss": 95.0,
                "take_profits": [105.0, 110.0, 115.0],
                "position_size": {
                    "quantity": 10.0,
                    "quantity_unit": "CONTRACTS",
                    "underlying_quantity": 0.01,
                    "contract_multiplier": 0.001,
                    "estimated_stop_loss": 0.05,
                    "risk_budget": 0.05,
                    "symbol": "BTC-SWAP-USDT",
                    "instrument_type": "USDT_PERPETUAL",
                    "sizing_mode": "PAPER_ONLY_EXCHANGE_RULES",
                },
                "market_context": {
                    "data_source": "TOOBIT_PERPETUAL",
                    "contract_symbol": "BTC-SWAP-USDT",
                    "instrument_type": "USDT_PERPETUAL",
                    "contract_multiplier": 0.001,
                },
            },
        }
        first = self.engine.register_signal(report)
        self.assertEqual(first, 1)
        self.engine.records[0]["created_at"] = "not-a-valid-timestamp"
        self.engine.save()

        # Invalid timestamps fail closed for the matching market/timeframe.
        self.assertIsNone(self.engine.register_signal(report))

        # They do not consume another market's independent slot.
        self.assertEqual(self.engine.register_signal({
            **report,
            "market": "XAU/USD",
        }), 2)
        self.assertEqual(len(self.engine.records), 2)

    def test_daily_limit_rejects_unsupported_timeframe(self):
        report = {
            "market": "BTC/USD", "signal": "LONG", "timeframe": "15m",
            "enforce_daily_timeframe_uniqueness": True,
            "risk": {"entry": 100.0, "stop_loss": 95.0, "take_profits": [105.0, 110.0, 115.0]},
        }
        with self.assertRaises(ValueError):
            self.engine.register_signal(report)

    def test_four_hour_slot_limit_allows_new_signal_in_next_slot(self):
        report = {
            "market": "BTC/USD",
            "signal": "LONG",
            "strategy": "FOUR_HOUR_SLOT_TEST",
            "timeframe": "4h",
            "enforce_four_hour_slot_uniqueness": True,
            "risk": {
                "entry": 100.0,
                "stop_loss": 95.0,
                "take_profits": [105.0, 110.0, 115.0],
            },
        }
        first = self.engine.register_signal(report)
        self.assertEqual(first, 1)
        self.assertIsNone(self.engine.register_signal(report))

        # Move the first record into the preceding UTC four-hour slot.
        now = datetime.now(timezone.utc)
        current_slot_start = int(now.timestamp() // 14400) * 14400
        previous_slot = datetime.fromtimestamp(
            current_slot_start - 1, tz=timezone.utc
        ).isoformat()
        self.engine.records[0]["created_at"] = previous_slot
        self.engine.save()

        self.assertEqual(self.engine.register_signal(report), 2)

    def test_four_hour_slot_limit_is_global_across_markets(self):
        def report(market):
            return {
                "market": market,
                "signal": "LONG",
                "strategy": "FOUR_HOUR_SLOT_TEST",
                "timeframe": "4h",
                "enforce_four_hour_slot_uniqueness": True,
                "risk": {
                    "entry": 100.0,
                    "stop_loss": 95.0,
                    "take_profits": [105.0, 110.0, 115.0],
                },
            }

        self.assertEqual(self.engine.register_signal(report("BTC/USD")), 1)
        self.assertIsNone(self.engine.register_signal(report("XAU/USD")))

    def test_four_hour_slot_limit_fails_closed_on_invalid_timestamp(self):
        report = {
            "market": "BTC/USD",
            "signal": "LONG",
            "strategy": "FOUR_HOUR_SLOT_TEST",
            "timeframe": "4h",
            "enforce_four_hour_slot_uniqueness": True,
            "risk": {
                "entry": 100.0,
                "stop_loss": 95.0,
                "take_profits": [105.0, 110.0, 115.0],
            },
        }
        self.assertEqual(self.engine.register_signal(report), 1)
        self.engine.records[0]["created_at"] = "not-a-valid-timestamp"
        self.engine.save()
        self.assertIsNone(self.engine.register_signal(report))

    def test_one_hour_slot_limit_is_global_and_resets_next_hour(self):
        def report(market):
            return {
                "market": market,
                "signal": "LONG",
                "strategy": "ONE_HOUR_SLOT_TEST",
                "timeframe": "1h",
                "enforce_one_hour_slot_uniqueness": True,
                "risk": {
                    "entry": 100.0,
                    "stop_loss": 95.0,
                    "take_profits": [105.0, 110.0, 115.0],
                },
            }

        self.assertEqual(self.engine.register_signal(report("BTC/USD")), 1)
        self.assertIsNone(self.engine.register_signal(report("XAU/USD")))

        now = datetime.now(timezone.utc)
        current_slot_start = int(now.timestamp() // 3600) * 3600
        previous_slot = datetime.fromtimestamp(
            current_slot_start - 1, tz=timezone.utc
        ).isoformat()
        self.engine.records[0]["created_at"] = previous_slot
        self.engine.save()

        self.assertEqual(self.engine.register_signal(report("XAU/USD")), 2)

    def test_one_hour_slot_limit_fails_closed_on_invalid_timestamp(self):
        report = {
            "market": "BTC/USD",
            "signal": "LONG",
            "strategy": "ONE_HOUR_SLOT_TEST",
            "timeframe": "1h",
            "enforce_one_hour_slot_uniqueness": True,
            "risk": {
                "entry": 100.0,
                "stop_loss": 95.0,
                "take_profits": [105.0, 110.0, 115.0],
            },
        }
        self.assertEqual(self.engine.register_signal(report), 1)
        self.engine.records[0]["created_at"] = "not-a-valid-timestamp"
        self.engine.save()
        self.assertIsNone(self.engine.register_signal({
            **report,
            "market": "XAU/USD",
        }))

    def test_four_hour_slot_limit_rejects_unsupported_timeframe(self):
        report = {
            "market": "BTC/USD",
            "signal": "LONG",
            "timeframe": "1h",
            "enforce_four_hour_slot_uniqueness": True,
            "risk": {
                "entry": 100.0,
                "stop_loss": 95.0,
                "take_profits": [105.0, 110.0, 115.0],
            },
        }
        with self.assertRaises(ValueError):
            self.engine.register_signal(report)

    def test_production_signal_without_position_size_is_rejected(self):
        report = {
            "market": "BTC/USD",
            "signal": "LONG",
            "strategy": "PRODUCTION_SIZING_TEST",
            "enforce_market_uniqueness": True,
            "risk": {
                "entry": 100.0,
                "stop_loss": 95.0,
                "take_profits": [105.0, 110.0, 115.0],
            },
        }

        self.assertIsNone(self.engine.register_signal(report))
        self.assertEqual(self.engine.records, [])

    def test_production_signal_with_incomplete_position_size_is_rejected(self):
        report = {
            "market": "BTC/USD",
            "signal": "LONG",
            "strategy": "PRODUCTION_SIZING_TEST",
            "enforce_market_uniqueness": True,
            "risk": {
                "entry": 100.0,
                "stop_loss": 95.0,
                "take_profits": [105.0, 110.0, 115.0],
                "position_size": {
                    "quantity": 0.01,
                    "quantity_unit": "BASE_ASSET",
                    "underlying_quantity": 0.01,
                    "risk_budget": 0.05,
                    "instrument_type": "SPOT",
                },
            },
        }

        self.assertIsNone(self.engine.register_signal(report))
        self.assertEqual(self.engine.records, [])

    def test_production_signal_without_aggregate_cap_still_requires_sizing(self):
        report = {
            "market": "BTC/USD",
            "signal": "LONG",
            "strategy": "PRODUCTION_SIZING_TEST",
            "enforce_market_uniqueness": True,
            "risk": {
                "entry": 100.0,
                "stop_loss": 95.0,
                "take_profits": [105.0, 110.0, 115.0],
                "position_size": {
                    "quantity": 10.0,
                    "quantity_unit": "CONTRACTS",
                    "underlying_quantity": 0.01,
                    "contract_multiplier": 0.001,
                    "estimated_stop_loss": 0.05,
                    "risk_budget": 0.05,
                    "symbol": "BTC-SWAP-USDT",
                    "instrument_type": "USDT_PERPETUAL",
                    "sizing_mode": "PAPER_ONLY_EXCHANGE_RULES",
                },
            },
            "market_context": {
                "data_source": "TOOBIT_PERPETUAL",
                "contract_symbol": "BTC-SWAP-USDT",
                "instrument_type": "USDT_PERPETUAL",
                "contract_multiplier": 0.001,
            },
        }

        signal_id = self.engine.register_signal(report)

        self.assertEqual(signal_id, 1)
        self.assertTrue(
            self.engine.valid_paper_position_size(
                self.engine.records[0]["position_size"]
            )
        )

    def test_market_uniqueness_is_scoped_to_signal_timeframe(self):
        def report(timeframe):
            return {
                "market": "BTC/USD",
                "signal": "LONG",
                "strategy": "TIMEFRAME_TEST",
                "timeframe": timeframe,
                "enforce_market_uniqueness": True,
                "risk": {
                    "entry": 100.0,
                    "stop_loss": 95.0,
                    "take_profits": [105.0, 110.0, 115.0],
                    "position_size": {
                        "quantity": 10.0,
                        "quantity_unit": "CONTRACTS",
                        "underlying_quantity": 0.01,
                        "contract_multiplier": 0.001,
                        "estimated_stop_loss": 0.05,
                        "risk_budget": 0.05,
                        "symbol": "BTC-SWAP-USDT",
                        "instrument_type": "USDT_PERPETUAL",
                        "sizing_mode": "PAPER_ONLY_EXCHANGE_RULES",
                    },
                },
                "market_context": {
                    "data_source": "TOOBIT_PERPETUAL",
                    "contract_symbol": "BTC-SWAP-USDT",
                    "instrument_type": "USDT_PERPETUAL",
                    "contract_multiplier": 0.001,
                },
            }

        one_hour_id = self.engine.register_signal(report("1h"))
        four_hour_id = self.engine.register_signal(report("4h"))
        duplicate_one_hour = self.engine.register_signal(report("1h"))

        self.assertIsNotNone(one_hour_id)
        self.assertIsNotNone(four_hour_id)
        self.assertNotEqual(one_hour_id, four_hour_id)
        self.assertIsNone(duplicate_one_hour)
        self.assertEqual(
            self.engine.last_registration_rejection["reason_code"],
            "DUPLICATE_ACTIVE_MARKET_TIMEFRAME",
        )
        self.assertEqual(
            self.engine.last_registration_rejection["details"]["record_id"],
            one_hour_id,
        )

    def test_timeframe_evaluation_does_not_touch_other_timeframe_positions(self):
        def report(timeframe):
            return {
                "market": "BTC/USD",
                "signal": "LONG",
                "strategy": "TIMEFRAME_TEST",
                "timeframe": timeframe,
                "risk": {
                    "entry": 100.0,
                    "stop_loss": 95.0,
                    "take_profits": [105.0, 110.0, 115.0],
                },
            }

        one_hour_id = self.engine.register_signal(report("1h"))
        four_hour_id = self.engine.register_signal(report("4h"))
        created_ms = self.engine.timestamp_ms(self.engine.now())
        candles = [{
            "time": created_ms + 3_600_000,
            "high": 106.0,
            "low": 99.0,
        }]

        events = self.engine.evaluate_open_signals(
            "BTC/USD",
            candles,
            interval_ms=3_600_000,
            timeframe="1h",
        )

        one_hour = next(
            record for record in self.engine.records
            if record["id"] == one_hour_id
        )
        four_hour = next(
            record for record in self.engine.records
            if record["id"] == four_hour_id
        )

        self.assertTrue(any(event.get("id") == one_hour_id for event in events))
        self.assertEqual(one_hour["highest_target_hit"], 1)
        self.assertEqual(four_hour["highest_target_hit"], 0)
        self.assertEqual(four_hour["status"], "OPEN")

    def test_signal_timeframe_context_is_preserved_for_notifications(self):
        signal_id = self.engine.register_signal({
            "market": "BTC/USD",
            "signal": "LONG",
            "strategy": "TIMEFRAME_CONTEXT_TEST",
            "timeframe": "4h",
            "risk": {
                "entry": 100.0,
                "stop_loss": 95.0,
                "take_profits": [105.0, 110.0, 115.0],
            },
            "market_context": {
                "timeframe": "4h",
                "entry_timeframe": "1h",
                "four_hour_trend": "BULLISH",
                "one_hour_trend": "BULLISH",
                "entry_timeframe_trend": "BULLISH",
            },
        })
        record = next(
            item for item in self.engine.records if item["id"] == signal_id
        )
        self.assertEqual(record["timeframe"], "4h")
        self.assertEqual(record["market_context"]["timeframe"], "4h")
        self.assertEqual(record["market_context"]["entry_timeframe"], "1h")
        self.assertEqual(record["market_context"]["four_hour_trend"], "BULLISH")
        self.assertEqual(record["market_context"]["one_hour_trend"], "BULLISH")


    def test_entry_overlap_never_credits_targets_for_long_or_short(self):
        cases = (
            ("LONG", "register_long", 106.0, 99.0, [105.0, 110.0, 115.0]),
            ("SHORT", "register_short", 101.0, 94.0, [95.0, 90.0, 85.0]),
        )
        for direction, register_name, high, low, targets in cases:
            with self.subTest(direction=direction):
                signal_id = getattr(self, register_name)()
                record = next(
                    item for item in self.engine.records if item["id"] == signal_id
                )
                candle_time = self.engine.timestamp_ms(self.engine.now()) - 90_000
                created_ms = candle_time + 15_000
                record["created_at"] = datetime.fromtimestamp(
                    created_ms / 1000, tz=timezone.utc
                ).isoformat()
                self.engine.save()

                self.engine.evaluate_open_signals(
                    "BTC/USD",
                    [{"time": candle_time, "high": high, "low": low}],
                    interval_ms=60_000,
                )

                updated = next(
                    item for item in self.engine.records if item["id"] == signal_id
                )
                self.assertEqual(updated["status"], "OPEN")
                self.assertEqual(updated["highest_target_hit"], 0)
                self.assertEqual(
                    updated["evaluation_status"],
                    "ENTRY_CANDLE_TARGET_IGNORED",
                )

                # The next candle starts after signal creation and is eligible.
                self.engine.evaluate_open_signals(
                    "BTC/USD",
                    [{
                        "time": candle_time + 60_000,
                        "high": high,
                        "low": low,
                    }],
                    interval_ms=60_000,
                )
                updated = next(
                    item for item in self.engine.records if item["id"] == signal_id
                )
                self.assertEqual(updated["highest_target_hit"], 1)

    def test_entry_overlap_stop_remains_quarantined_without_verified_post_entry_fill(self):
        cases = (
            ("LONG", "register_long", 94.0, 106.0),
            ("SHORT", "register_short", 94.0, 106.0),
        )
        expected_review_count = 0
        for direction, register_name, low, high in cases:
            with self.subTest(direction=direction):
                signal_id = getattr(self, register_name)()
                record = next(
                    item for item in self.engine.records if item["id"] == signal_id
                )
                candle_time = self.engine.timestamp_ms(self.engine.now()) - 90_000
                created_ms = candle_time + 15_000
                record["created_at"] = datetime.fromtimestamp(
                    created_ms / 1000, tz=timezone.utc
                ).isoformat()
                self.engine.save()

                events = self.engine.evaluate_open_signals(
                    "BTC/USD",
                    [{"time": candle_time, "high": high, "low": low}],
                    interval_ms=60_000,
                )
                updated = next(
                    item for item in self.engine.records if item["id"] == signal_id
                )
                self.assertEqual(updated["status"], "REVIEW_REQUIRED")
                self.assertEqual(
                    updated["evaluation_status"],
                    "ENTRY_CANDLE_OVERLAP_UNVERIFIABLE",
                )
                self.assertTrue(
                    any(
                        event.get("id") == signal_id
                        and event.get("event") == "REVIEW_REQUIRED"
                        for event in events
                    )
                )

                # A later lifecycle pass must not fabricate a fill from a
                # candle whose open predates the PAPER entry.
                self.engine.evaluate_open_signals("BTC/USD", [], interval_ms=60_000)
                updated = next(
                    item for item in self.engine.records if item["id"] == signal_id
                )
                self.assertEqual(updated["status"], "REVIEW_REQUIRED")
                self.assertIsNone(updated.get("exit_price"))
                self.assertIsNone(updated.get("result"))
                self.assertEqual(
                    updated["evaluation_status"],
                    "ENTRY_CANDLE_OVERLAP_UNVERIFIABLE",
                )
                expected_review_count += 1
                self.assertEqual(
                    self.engine.statistics()["review_required"],
                    expected_review_count,
                )



if __name__ == "__main__":
    unittest.main(verbosity=2)
