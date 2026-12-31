
import os
import tempfile
import unittest
from unittest.mock import Mock

from performance_engine import PerformanceEngine
from paper_metrics import PaperMetrics


class PerformanceLifecycleTests(unittest.TestCase):

    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.filename = os.path.join(
            self.temp_dir.name,
            "performance.json",
        )
        self.engine = PerformanceEngine(self.filename)

        self.signal_id = self.engine.register_signal({
            "market": "BTC/USD",
            "direction": "LONG",
            "entry": 100,
            "stop_loss": 95,
            "take_profits": [105, 110, 115],
            "confidence": 85,
        })

        self.record = next(
            item for item in self.engine.records
            if item["id"] == self.signal_id
        )

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_new_records_persist_lifecycle_policy_version(self):
        self.assertEqual(self.record["lifecycle_policy_version"], 2)

    def test_tp1_is_detected_and_queued_durably(self):
        candle_time = (
            PerformanceEngine.timestamp_ms(
                self.record["created_at"]
            ) + 300_000
        )

        events = self.engine.evaluate_open_signals(
            market="BTC/USD",
            candles=[{
                "time": candle_time,
                "high": 106,
                "low": 99,
            }],
        )

        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["event"], "TARGET_HIT")
        self.assertEqual(events[0]["level"], "TP1")

        pending = self.engine.pending_event_notifications()

        self.assertEqual(len(pending), 1)
        self.assertEqual(pending[0]["notification_status"], "PENDING")

        restored = PerformanceEngine(self.filename)
        self.assertEqual(
            len(restored.pending_event_notifications()),
            1,
        )

    def test_tp1_notification_is_delivered_and_persisted(self):
        candle_time = (
            PerformanceEngine.timestamp_ms(
                self.record["created_at"]
            ) + 300_000
        )

        self.engine.evaluate_open_signals(
            market="BTC/USD",
            candles=[{
                "time": candle_time,
                "high": 106,
                "low": 99,
            }],
        )

        from ultimate_ai import UltimateAI

        bot = UltimateAI.__new__(UltimateAI)
        bot.performance = self.engine
        bot.telegram = Mock()
        bot.telegram.send_status.return_value = True
        bot.telegram.send_signal.return_value = True

        bot.deliver_pending_notifications()

        bot.telegram.send_status.assert_called_once()

        restored = PerformanceEngine(self.filename)

        self.assertEqual(
            restored.pending_event_notifications(),
            [],
        )

        saved_event = restored.records[0]["pending_events"][0]
        self.assertEqual(
            saved_event["notification_status"],
            "SENT",
        )

    def test_ambiguous_telegram_delivery_is_not_automatically_retried(self):
        candle_time = (
            PerformanceEngine.timestamp_ms(
                self.record["created_at"]
            ) + 300_000
        )

        self.engine.evaluate_open_signals(
            market="BTC/USD",
            candles=[{
                "time": candle_time,
                "high": 106,
                "low": 99,
            }],
        )

        from ultimate_ai import UltimateAI

        bot = UltimateAI.__new__(UltimateAI)
        bot.performance = self.engine
        bot.telegram = Mock()
        bot.telegram.send_status.return_value = False

        bot.deliver_pending_notifications()

        bot.telegram.send_status.assert_called_once()

        self.assertEqual(self.engine.pending_event_notifications(), [])
        saved = self.engine.records[0]["pending_events"][0]
        self.assertEqual(saved["notification_status"], "DELIVERY_UNKNOWN")

    def test_perpetual_close_records_exact_candle_timing_for_funding(self):
        self.record["position_size"] = {
            "quantity": 1.0,
            "quantity_unit": "CONTRACTS",
            "underlying_quantity": 1.0,
            "contract_multiplier": 1.0,
            "notional_value": 100.0,
            "estimated_stop_loss": 5.0,
            "risk_budget": 10.0,
            "instrument_type": "USDT_PERPETUAL",
        }
        self.record["funding_timing_version"] = 1
        self.record["funding_status"] = "PENDING"
        self.record["funding_included"] = False
        self.engine.save()
        candle_time = (
            PerformanceEngine.timestamp_ms(self.record["created_at"]) + 300_000
        )

        self.engine.evaluate_open_signals(
            market="BTC/USD",
            candles=[{"time": candle_time, "high": 116, "low": 99}],
            interval_ms=300_000,
        )

        saved = next(
            item for item in self.engine.records
            if item["id"] == self.signal_id
        )
        self.assertEqual(saved["status"], "CLOSED")
        self.assertEqual(saved["entry_candle_time"], candle_time)
        self.assertEqual(saved["exit_candle_time"], candle_time)
        self.assertEqual(saved["candle_interval_ms"], 300_000)
        self.assertEqual(
            saved["target_hit_candle_times"],
            [candle_time, candle_time, candle_time],
        )

    def test_funding_reconciliation_is_durable_and_idempotent(self):
        self.record.update({
            "status": "CLOSED",
            "funding_timing_version": 1,
            "funding_included": False,
        })
        self.engine.save()
        result = {
            "funding_included": True,
            "funding_pnl": -1.25,
            "funding_payments": [{"record_id": "9", "funding_pnl": -1.25}],
            "funding_status": "FUNDING_APPLIED",
            "funding_source": "TEST",
            "funding_base_costs_available": False,
            "net_pnl_after_funding": None,
            "costs": None,
        }
        self.assertTrue(
            self.engine.update_funding_reconciliation(self.signal_id, result)
        )
        self.assertFalse(
            self.engine.update_funding_reconciliation(self.signal_id, result)
        )
        restored = PerformanceEngine(self.filename)
        saved = restored.records[0]
        self.assertTrue(saved["funding_included"])
        self.assertEqual(saved["funding_pnl"], -1.25)
        self.assertIsNone(saved["net_pnl_after_funding"])
        self.assertIsNone(saved["costs"])

    def test_legacy_spot_position_is_quarantined_without_releasing_risk(self):
        self.record["position_size"] = {
            "quantity": 1.0,
            "quantity_unit": "BASE_ASSET",
            "underlying_quantity": 1.0,
            "contract_multiplier": 1.0,
            "notional_value": 100.0,
            "estimated_stop_loss": 10.0,
            "risk_budget": 10.0,
            "instrument_type": "SPOT",
        }
        self.record["market_context"] = {
            "data_source": "TOOBIT_SPOT",
            "contract_symbol": "BTCUSDT",
        }
        self.engine.save()
        candle_time = (
            PerformanceEngine.timestamp_ms(self.record["created_at"]) + 300_000
        )

        events = self.engine.evaluate_open_signals(
            market="BTC/USD",
            candles=[{"time": candle_time, "high": 116, "low": 99}],
            interval_ms=300_000,
            instrument_context={
                "data_source": "TOOBIT_PERPETUAL",
                "contract_symbol": "BTC-SWAP-USDT",
                "instrument_type": "USDT_PERPETUAL",
                "contract_multiplier": 0.001,
            },
        )

        saved = next(item for item in self.engine.records if item["id"] == self.signal_id)
        self.assertEqual(saved["status"], "REVIEW_REQUIRED")
        self.assertEqual(saved["evaluation_status"], "INSTRUMENT_SOURCE_MISMATCH")
        self.assertEqual(saved["position_size"]["risk_budget"], 10.0)
        self.assertIsNone(saved["exit_price"])
        self.assertEqual(events[0]["event"], "REVIEW_REQUIRED")

    def test_legacy_position_without_instrument_metadata_is_quarantined(self):
        self.record["market_context"] = {}
        self.engine.save()
        candle_time = (
            PerformanceEngine.timestamp_ms(self.record["created_at"]) + 300_000
        )

        self.engine.evaluate_open_signals(
            market="BTC/USD",
            candles=[{"time": candle_time, "high": 116, "low": 99}],
            interval_ms=300_000,
            instrument_context={
                "data_source": "TOOBIT_PERPETUAL",
                "contract_symbol": "BTC-SWAP-USDT",
                "instrument_type": "USDT_PERPETUAL",
                "contract_multiplier": 0.001,
            },
        )

        saved = next(item for item in self.engine.records if item["id"] == self.signal_id)
        self.assertEqual(saved["status"], "REVIEW_REQUIRED")
        self.assertEqual(saved["evaluation_status"], "INSTRUMENT_SOURCE_MISMATCH")

    def test_matching_perpetual_position_continues_normal_lifecycle(self):
        self.record["position_size"] = {
            "quantity": 100.0,
            "quantity_unit": "CONTRACTS",
            "underlying_quantity": 0.1,
            "contract_multiplier": 0.001,
            "notional_value": 10.0,
            "estimated_stop_loss": 10.0,
            "risk_budget": 10.0,
            "instrument_type": "USDT_PERPETUAL",
        }
        self.record["market_context"] = {
            "data_source": "TOOBIT_PERPETUAL",
            "contract_symbol": "BTC-SWAP-USDT",
        }
        self.engine.save()
        candle_time = (
            PerformanceEngine.timestamp_ms(self.record["created_at"]) + 300_000
        )

        self.engine.evaluate_open_signals(
            market="BTC/USD",
            candles=[{"time": candle_time, "high": 116, "low": 99}],
            interval_ms=300_000,
            instrument_context={
                "data_source": "TOOBIT_PERPETUAL",
                "contract_symbol": "BTC-SWAP-USDT",
                "instrument_type": "USDT_PERPETUAL",
                "contract_multiplier": 0.001,
            },
        )

        saved = next(item for item in self.engine.records if item["id"] == self.signal_id)
        self.assertEqual(saved["status"], "CLOSED")
        self.assertEqual(saved["evaluation_status"], "TP3_TOUCHED")

    def test_contract_multiplier_change_quarantines_existing_position(self):
        self.record["position_size"] = {
            "quantity": 10.0,
            "quantity_unit": "CONTRACTS",
            "underlying_quantity": 0.1,
            "contract_multiplier": 0.01,
            "notional_value": 10.0,
            "estimated_stop_loss": 10.0,
            "risk_budget": 10.0,
            "instrument_type": "USDT_PERPETUAL",
        }
        self.record["market_context"] = {
            "data_source": "TOOBIT_PERPETUAL",
            "contract_symbol": "BTC-SWAP-USDT",
        }
        self.engine.save()
        candle_time = (
            PerformanceEngine.timestamp_ms(self.record["created_at"]) + 300_000
        )

        self.engine.evaluate_open_signals(
            market="BTC/USD",
            candles=[{"time": candle_time, "high": 116, "low": 99}],
            interval_ms=300_000,
            instrument_context={
                "data_source": "TOOBIT_PERPETUAL",
                "contract_symbol": "BTC-SWAP-USDT",
                "instrument_type": "USDT_PERPETUAL",
                "contract_multiplier": 0.001,
            },
        )

        saved = next(item for item in self.engine.records if item["id"] == self.signal_id)
        self.assertEqual(saved["status"], "REVIEW_REQUIRED")
        self.assertEqual(saved["evaluation_status"], "INSTRUMENT_SOURCE_MISMATCH")

    def test_same_candle_stop_and_target_requires_review(self):
        candle_time = (
            PerformanceEngine.timestamp_ms(
                self.record["created_at"]
            ) + 300_000
        )

        events = self.engine.evaluate_open_signals(
            market="BTC/USD",
            candles=[{
                "time": candle_time,
                "high": 106,
                "low": 94,
            }],
        )

        self.assertEqual(self.record["status"], "REVIEW_REQUIRED")
        self.assertEqual(
            self.record["evaluation_status"],
            "AMBIGUOUS_SAME_CANDLE",
        )

        pending = self.engine.pending_event_notifications()
        self.assertEqual(len(pending), 1)
        self.assertEqual(
            pending[0]["event"],
            "REVIEW_REQUIRED",
        )


    def test_ambiguous_same_candle_is_auto_resolved_stop_first(self):
        candle_time = (
            PerformanceEngine.timestamp_ms(self.record["created_at"]) + 300_000
        )
        self.engine.evaluate_open_signals(
            market="BTC/USD",
            candles=[{"time": candle_time, "open": 100, "high": 106, "low": 94}],
        )
        self.assertEqual(self.record["status"], "REVIEW_REQUIRED")

        events = self.engine.evaluate_open_signals(
            market="BTC/USD",
            candles=[],
        )
        self.assertEqual(self.record["status"], "CLOSED")
        self.assertEqual(self.record["result"], "LOSS")
        self.assertEqual(self.record["evaluation_status"], "STOP_LOSS_TOUCHED")
        self.assertEqual(self.record["exit_price"], 95.0)
        self.assertFalse(self.record["stop_gap_filled"])
        self.assertEqual(PaperMetrics.trade_r_multiple(self.record), -1.0)
        self.assertEqual(events[0]["resolution"], "CONSERVATIVE_STOP_FIRST")
        self.assertEqual(self.engine.statistics()["review_required"], 0)

    def test_ambiguous_same_candle_without_open_remains_quarantined(self):
        candle_time = (
            PerformanceEngine.timestamp_ms(self.record["created_at"]) + 300_000
        )
        self.engine.evaluate_open_signals(
            market="BTC/USD",
            candles=[{"time": candle_time, "high": 106, "low": 94}],
        )
        self.assertEqual(self.record["status"], "REVIEW_REQUIRED")
        self.engine.evaluate_open_signals(market="BTC/USD", candles=[])
        self.assertEqual(self.record["status"], "REVIEW_REQUIRED")
        self.assertEqual(
            self.record["evaluation_status"], "AMBIGUOUS_SAME_CANDLE"
        )
        self.assertIsNone(self.record.get("exit_price"))
        self.assertEqual(self.engine.statistics()["review_required"], 1)

    def test_entry_candle_stop_overlap_is_not_silently_skipped(self):
        created_ms = PerformanceEngine.timestamp_ms(self.record["created_at"])
        candle_time = created_ms - 30_000
        self.engine.save()
        events = self.engine.evaluate_open_signals(
            market="BTC/USD",
            candles=[{"time": candle_time, "open": 100, "high": 106, "low": 94}],
            interval_ms=60_000,
        )
        self.assertEqual(self.record["status"], "REVIEW_REQUIRED")
        self.assertEqual(
            self.record["evaluation_status"],
            "ENTRY_CANDLE_OVERLAP_UNVERIFIABLE",
        )
        self.assertEqual(events[0]["event"], "REVIEW_REQUIRED")

        self.engine.evaluate_open_signals(market="BTC/USD", candles=[], interval_ms=60_000)
        self.assertEqual(self.record["status"], "REVIEW_REQUIRED")
        self.assertEqual(
            self.record["evaluation_status"],
            "ENTRY_CANDLE_OVERLAP_UNVERIFIABLE",
        )
        self.assertIsNone(self.record.get("exit_price"))
        self.assertEqual(self.engine.statistics()["review_required"], 1)

    def test_long_opening_gap_closes_before_later_same_candle_target(self):
        candle_time = (
            PerformanceEngine.timestamp_ms(self.record["created_at"]) + 300_000
        )
        events = self.engine.evaluate_open_signals(
            market="BTC/USD",
            candles=[{"time": candle_time, "open": 90, "high": 106, "low": 89}],
            interval_ms=300_000,
        )
        self.assertEqual(self.record["status"], "CLOSED")
        self.assertEqual(self.record["result"], "LOSS")
        self.assertEqual(self.record["exit_price"], 90.0)
        self.assertEqual(self.record["highest_target_hit"], 0)
        self.assertTrue(self.record["stop_gap_filled"])
        self.assertEqual(PaperMetrics.trade_r_multiple(self.record), -2.0)
        self.assertEqual(events[0]["level"], "STOP_LOSS")

    def test_short_opening_gap_closes_before_later_same_candle_target(self):
        self.record["status"] = "CLOSED"
        self.engine.save()
        signal_id = self.engine.register_signal({
            "market": "BTC/USD",
            "direction": "SHORT",
            "entry": 100,
            "stop_loss": 105,
            "take_profits": [95, 90, 85],
            "confidence": 85,
        })
        record = next(item for item in self.engine.records if item["id"] == signal_id)
        candle_time = PerformanceEngine.timestamp_ms(record["created_at"]) + 300_000
        events = self.engine.evaluate_open_signals(
            market="BTC/USD",
            candles=[{"time": candle_time, "open": 110, "high": 111, "low": 84}],
            interval_ms=300_000,
        )
        self.assertEqual(record["status"], "CLOSED")
        self.assertEqual(record["result"], "LOSS")
        self.assertEqual(record["exit_price"], 110.0)
        self.assertEqual(record["highest_target_hit"], 0)
        self.assertTrue(record["stop_gap_filled"])
        self.assertEqual(PaperMetrics.trade_r_multiple(record), -2.0)
        self.assertEqual(events[0]["level"], "STOP_LOSS")

    def test_long_stop_without_candle_open_requires_review(self):
        candle_time = (
            PerformanceEngine.timestamp_ms(self.record["created_at"]) + 300_000
        )
        events = self.engine.evaluate_open_signals(
            market="BTC/USD",
            candles=[{"time": candle_time, "high": 99, "low": 94}],
            interval_ms=300_000,
        )
        self.assertEqual(self.record["status"], "REVIEW_REQUIRED")
        self.assertEqual(
            self.record["evaluation_status"],
            "STOP_FILL_UNVERIFIABLE_OPEN_MISSING",
        )
        self.assertIsNone(self.record.get("exit_price"))
        self.assertTrue(any(event["event"] == "REVIEW_REQUIRED" for event in events))

    def test_short_stop_gap_uses_adverse_candle_open_fill(self):
        self.record["status"] = "CLOSED"
        self.engine.save()
        signal_id = self.engine.register_signal({
            "market": "BTC/USD",
            "direction": "SHORT",
            "entry": 100,
            "stop_loss": 105,
            "take_profits": [95, 90, 85],
            "confidence": 85,
        })
        record = next(item for item in self.engine.records if item["id"] == signal_id)
        candle_time = PerformanceEngine.timestamp_ms(record["created_at"]) + 300_000
        events = self.engine.evaluate_open_signals(
            market="BTC/USD",
            candles=[{"time": candle_time, "open": 110, "high": 111, "low": 106}],
            interval_ms=300_000,
        )
        self.assertEqual(record["status"], "CLOSED")
        self.assertEqual(record["result"], "LOSS")
        self.assertEqual(record["exit_price"], 110.0)
        self.assertTrue(record["stop_gap_filled"])
        self.assertEqual(PaperMetrics.trade_r_multiple(record), -2.0)
        stop_event = next(event for event in events if event["level"] == "STOP_LOSS")
        self.assertEqual(stop_event["trigger_price"], 105.0)
        self.assertTrue(stop_event["gap_fill"])

    def test_short_stop_without_candle_open_requires_review(self):
        self.record["status"] = "CLOSED"
        self.engine.save()
        signal_id = self.engine.register_signal({
            "market": "BTC/USD",
            "direction": "SHORT",
            "entry": 100,
            "stop_loss": 105,
            "take_profits": [95, 90, 85],
            "confidence": 85,
        })
        record = next(item for item in self.engine.records if item["id"] == signal_id)
        candle_time = PerformanceEngine.timestamp_ms(record["created_at"]) + 300_000
        events = self.engine.evaluate_open_signals(
            market="BTC/USD",
            candles=[{"time": candle_time, "high": 106, "low": 101}],
            interval_ms=300_000,
        )
        self.assertEqual(record["status"], "REVIEW_REQUIRED")
        self.assertEqual(
            record["evaluation_status"],
            "STOP_FILL_UNVERIFIABLE_OPEN_MISSING",
        )
        self.assertIsNone(record.get("exit_price"))
        self.assertTrue(any(event["event"] == "REVIEW_REQUIRED" for event in events))

    def test_gap_through_long_stop_uses_candle_open_as_exit_price(self):
        candle_time = (
            PerformanceEngine.timestamp_ms(self.record["created_at"]) + 300_000
        )
        self.engine.evaluate_open_signals(
            market="BTC/USD",
            candles=[{"time": candle_time, "open": 90, "high": 94, "low": 89}],
            interval_ms=300_000,
        )
        self.assertEqual(self.record["status"], "CLOSED")
        self.assertEqual(self.record["result"], "LOSS")
        self.assertEqual(self.record["exit_price"], 90.0)
        self.assertEqual(
            self.record["exit_fill_model"],
            "STOP_FIRST_GAP_AWARE_OHLC",
        )
        self.assertEqual(self.record["evaluation_status"], "STOP_LOSS_TOUCHED")
        self.assertTrue(self.record["stop_gap_filled"])
        self.assertEqual(self.record["trigger_stop_price"], 95.0)
        self.assertEqual(PaperMetrics.trade_r_multiple(self.record), -2.0)

    def _configure_perpetual_position(self):
        self.record["position_size"] = {
            "quantity": 100.0,
            "quantity_unit": "CONTRACTS",
            "underlying_quantity": 0.1,
            "contract_multiplier": 0.001,
            "contract_quantity_step": 0.1,
            "underlying_step_size": 0.0001,
            "min_underlying_quantity": 0.0001,
            "symbol": "BTC-SWAP-USDT",
            "instrument_type": "USDT_PERPETUAL",
            "estimated_stop_loss": 10.0,
            "risk_budget": 10.0,
        }
        self.record["market_context"] = {
            "data_source": "TOOBIT_PERPETUAL",
            "contract_symbol": "BTC-SWAP-USDT",
        }
        self.engine.save()

    def test_tp3_close_persists_three_exit_quote_observations_once(self):
        from unittest.mock import patch

        self._configure_perpetual_position()
        candle_time = (
            PerformanceEngine.timestamp_ms(self.record["created_at"]) + 300_000
        )
        interval_ms = 60_000
        quote_time = candle_time + interval_ms + 2_000
        context = {
            "data_source": "TOOBIT_PERPETUAL",
            "contract_symbol": "BTC-SWAP-USDT",
            "instrument_type": "USDT_PERPETUAL",
            "contract_multiplier": 0.001,
            "best_bid": 114.0,
            "best_ask": 116.0,
            "book_mid_price": 115.0,
            "book_time": quote_time,
            "book_age_seconds": 0.0,
            "book_source": "TOOBIT_USDT_PERPETUAL_ORDER_BOOK",
        }

        with patch("execution_cost_engine.time.time", return_value=quote_time / 1000):
            self.engine.evaluate_open_signals(
                market="BTC/USD",
                candles=[{"time": candle_time, "high": 116, "low": 99}],
                interval_ms=interval_ms,
                instrument_context=context,
            )
            saved = self.engine.records[0]
            self.assertEqual(saved["status"], "CLOSED")
            self.assertEqual(len(saved["exit_quote_observations"]), 3)
            self.assertEqual(
                [item["quote_side"] for item in saved["exit_quote_observations"]],
                ["BID", "BID", "BID"],
            )
            self.assertEqual(
                [item["quantity_underlying"] for item in saved["exit_quote_observations"]],
                [0.0333, 0.0333, 0.0334],
            )
            self.assertEqual(
                saved["final_exit_quote_observation"]["level"], "TP3"
            )
            self.assertTrue(all(
                item["status"] == "QUOTE_OBSERVED"
                for item in saved["exit_quote_observations"]
            ))
            self.engine.evaluate_open_signals(
                market="BTC/USD",
                candles=[{"time": candle_time, "high": 116, "low": 99}],
                interval_ms=interval_ms,
                instrument_context=context,
            )
        self.assertEqual(len(self.engine.records[0]["exit_quote_observations"]), 3)

    def test_tp1_then_stop_uses_exact_lot_valid_residual_quantity(self):
        from unittest.mock import patch

        self._configure_perpetual_position()
        base_time = PerformanceEngine.timestamp_ms(self.record["created_at"])
        first_candle = base_time + 300_000
        second_candle = base_time + 360_000
        interval_ms = 60_000

        def quote_context(book_time):
            return {
                "data_source": "TOOBIT_PERPETUAL",
                "contract_symbol": "BTC-SWAP-USDT",
                "instrument_type": "USDT_PERPETUAL",
                "contract_multiplier": 0.001,
                "best_bid": 99.0,
                "best_ask": 101.0,
                "book_mid_price": 100.0,
                "book_time": book_time,
                "book_source": "TOOBIT_USDT_PERPETUAL_ORDER_BOOK",
            }

        first_quote_time = first_candle + interval_ms + 2_000
        with patch("execution_cost_engine.time.time", return_value=first_quote_time / 1000):
            self.engine.evaluate_open_signals(
                "BTC/USD",
                [{"time": first_candle, "open": 100, "high": 106, "low": 99}],
                interval_ms=interval_ms,
                instrument_context=quote_context(first_quote_time),
            )

        second_quote_time = second_candle + interval_ms + 2_000
        with patch("execution_cost_engine.time.time", return_value=second_quote_time / 1000):
            self.engine.evaluate_open_signals(
                "BTC/USD",
                [{"time": second_candle, "open": 100, "high": 103, "low": 94}],
                interval_ms=interval_ms,
                instrument_context=quote_context(second_quote_time),
            )

        observations = self.record["exit_quote_observations"]
        self.assertEqual(
            [item["level"] for item in observations],
            ["TP1", "STOP_LOSS"],
            msg=f"review_reason={self.record.get('review_reason')!r}; "
                f"evaluation_status={self.record.get('evaluation_status')!r}; "
                f"missing={self.record.get('missing_candle_intervals')!r}; "
                f"last_seen={self.record.get('last_evaluated_candle_time')!r}",
        )
        self.assertAlmostEqual(observations[0]["quantity_underlying"], 0.0333, places=10)
        self.assertAlmostEqual(observations[1]["quantity_underlying"], 0.0667, places=10)
        self.assertTrue(all(item["status"] == "QUOTE_OBSERVED" for item in observations))

    def test_review_required_ambiguous_candle_never_captures_exit_quote(self):
        self._configure_perpetual_position()
        candle_time = (
            PerformanceEngine.timestamp_ms(self.record["created_at"]) + 300_000
        )
        context = {
            "data_source": "TOOBIT_PERPETUAL",
            "contract_symbol": "BTC-SWAP-USDT",
            "instrument_type": "USDT_PERPETUAL",
            "contract_multiplier": 0.001,
            "best_bid": 114.0,
            "best_ask": 116.0,
            "book_mid_price": 115.0,
            "book_time": candle_time + 302_000,
        }
        self.engine.evaluate_open_signals(
            market="BTC/USD",
            candles=[{"time": candle_time, "high": 116, "low": 94}],
            interval_ms=300_000,
            instrument_context=context,
        )
        saved = self.engine.records[0]
        self.assertEqual(saved["status"], "REVIEW_REQUIRED")
        self.assertNotIn("exit_quote_observations", saved)
        self.assertNotIn("final_exit_quote_observation", saved)


    def test_tp1_then_later_stop_closes_long_as_mixed(self):
        base_time = PerformanceEngine.timestamp_ms(self.record["created_at"])
        first_candle = base_time + 300_000
        second_candle = base_time + 600_000

        first_events = self.engine.evaluate_open_signals(
            market="BTC/USD",
            candles=[{"time": first_candle, "high": 106, "low": 99}],
            interval_ms=300_000,
        )
        self.assertEqual(
            [(event["event"], event.get("level")) for event in first_events],
            [("TARGET_HIT", "TP1")],
        )
        self.assertEqual(self.record["status"], "OPEN")
        self.assertEqual(self.record["highest_target_hit"], 1)

        second_events = self.engine.evaluate_open_signals(
            market="BTC/USD",
            candles=[{"time": second_candle, "open": 100, "high": 103, "low": 94}],
            interval_ms=300_000,
        )
        self.assertEqual(
            [(event["event"], event.get("level")) for event in second_events],
            [("MIXED", "STOP_LOSS")],
        )

        saved = self.engine.records[0]
        self.assertEqual(saved["status"], "CLOSED")
        self.assertEqual(saved["result"], "MIXED")
        self.assertEqual(saved["exit_price"], 95.0)
        self.assertEqual(saved["highest_target_hit"], 1)
        self.assertEqual(saved["exit_candle_time"], second_candle)

    def test_tp1_then_later_stop_closes_short_as_mixed(self):
        # Isolate this SHORT fixture from the default LONG fixture in setUp.
        self.record["status"] = "CLOSED"
        self.engine.save()
        signal_id = self.engine.register_signal({
            "market": "BTC/USD",
            "direction": "SHORT",
            "entry": 100,
            "stop_loss": 105,
            "take_profits": [95, 90, 85],
            "confidence": 85,
        })
        record = next(item for item in self.engine.records if item["id"] == signal_id)
        base_time = PerformanceEngine.timestamp_ms(record["created_at"])
        first_candle = base_time + 300_000
        second_candle = base_time + 600_000

        first_events = self.engine.evaluate_open_signals(
            market="BTC/USD",
            candles=[{"time": first_candle, "high": 101, "low": 94}],
            interval_ms=300_000,
        )
        self.assertEqual(
            [(event["event"], event.get("level")) for event in first_events],
            [("TARGET_HIT", "TP1")],
        )
        self.assertEqual(record["status"], "OPEN")
        self.assertEqual(record["highest_target_hit"], 1)

        second_events = self.engine.evaluate_open_signals(
            market="BTC/USD",
            candles=[{"time": second_candle, "open": 100, "high": 106, "low": 97}],
            interval_ms=300_000,
        )
        self.assertEqual(
            [(event["event"], event.get("level")) for event in second_events],
            [("MIXED", "STOP_LOSS")],
        )

        saved = next(item for item in self.engine.records if item["id"] == signal_id)
        self.assertEqual(saved["status"], "CLOSED")
        self.assertEqual(saved["result"], "MIXED")
        self.assertEqual(saved["exit_price"], 105.0)
        self.assertEqual(saved["highest_target_hit"], 1)
        self.assertEqual(saved["exit_candle_time"], second_candle)


if __name__ == "__main__":
    unittest.main(verbosity=2)
