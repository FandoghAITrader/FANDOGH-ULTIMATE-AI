import os
import tempfile
import unittest
from datetime import datetime, timedelta, timezone

from performance_engine import PerformanceEngine


class PerformanceTimeframeLifecycleTests(unittest.TestCase):

    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.filename = os.path.join(
            self.temp_dir.name, "performance.json"
        )
        self.engine = PerformanceEngine(self.filename)

    def tearDown(self):
        self.temp_dir.cleanup()

    def register_position(self, timeframe):
        signal_id = self.engine.register_signal({
            "market": "BTC/USD",
            "direction": "LONG",
            "timeframe": timeframe,
            "entry": 100,
            "stop_loss": 95,
            "take_profits": [105, 110, 115],
            "confidence": 85,
        })
        return next(
            item for item in self.engine.records
            if item["id"] == signal_id
        )

    @staticmethod
    def future_candle(record, offset_ms=60_000, high=106, low=99):
        created_ms = PerformanceEngine.timestamp_ms(
            record["created_at"]
        )
        return {
            "time": created_ms + offset_ms,
            "high": high,
            "low": low,
        }

    def test_evaluation_isolated_to_requested_timeframe(self):
        one_hour = self.register_position("1h")
        four_hour = self.register_position("4h")

        candle = self.future_candle(one_hour)
        events = self.engine.evaluate_open_signals(
            market="BTC/USD",
            candles=[candle],
            timeframe="1h",
        )

        self.assertEqual(
            [event["level"] for event in events],
            ["TP1"],
        )
        self.assertEqual(one_hour["highest_target_hit"], 1)
        self.assertEqual(one_hour["status"], "OPEN")
        self.assertEqual(four_hour["highest_target_hit"], 0)
        self.assertIsNone(
            four_hour.get("last_evaluated_candle_time")
        )

    def test_replaying_same_candle_cannot_upgrade_target_progress(self):
        position = self.register_position("1h")
        candle = self.future_candle(position, high=106)

        first_events = self.engine.evaluate_open_signals(
            "BTC/USD", [candle], timeframe="1h"
        )
        replay_events = self.engine.evaluate_open_signals(
            "BTC/USD",
            [{**candle, "high": 112}],
            timeframe="1h",
        )

        self.assertEqual(
            [event["level"] for event in first_events],
            ["TP1"],
        )
        self.assertEqual(replay_events, [])
        self.assertEqual(position["highest_target_hit"], 1)
        self.assertEqual(position["evaluation_status"], "TP1_TOUCHED")
        self.assertEqual(
            len(self.engine.pending_event_notifications()),
            1,
        )

    def test_newer_candle_advances_progress_once(self):
        position = self.register_position("4h")
        first = self.future_candle(position, high=106)
        second = {
            **first,
            "time": first["time"] + 4 * 60 * 60 * 1000,
            "high": 112,
        }

        first_events = self.engine.evaluate_open_signals(
            "BTC/USD", [first], timeframe="4h"
        )
        second_events = self.engine.evaluate_open_signals(
            "BTC/USD", [first, second], timeframe="4h"
        )
        replay_events = self.engine.evaluate_open_signals(
            "BTC/USD", [first, second], timeframe="4h"
        )

        self.assertEqual(
            [event["level"] for event in first_events],
            ["TP1"],
        )
        self.assertEqual(
            [event.get("level") for event in second_events],
            ["TP2"],
            msg=f"second_events={second_events!r}; record={position!r}",
        )
        self.assertEqual(replay_events, [])
        self.assertEqual(position["highest_target_hit"], 2)
        self.assertEqual(position["evaluation_status"], "TP2_TOUCHED")
        pending = self.engine.pending_event_notifications()
        self.assertEqual(
            [event["level"] for event in pending],
            ["TP1", "TP2"],
        )


    def test_four_hour_entry_candle_uses_four_hour_overlap_window(self):
        position = self.register_position("4h")
        created_ms = PerformanceEngine.timestamp_ms(position["created_at"])
        candle_start = (created_ms // 14_400_000) * 14_400_000
        position["created_at"] = datetime.fromtimestamp(
            (candle_start + 3_600_000) / 1000, tz=timezone.utc
        ).isoformat()
        position["last_evaluated_candle_time"] = None
        self.engine.save()

        events = self.engine.evaluate_open_signals(
            "BTC/USD",
            [{
                "time": candle_start,
                "open": 100.0,
                "high": 106.0,
                "low": 99.0,
            }],
            timeframe="4h",
        )

        self.assertEqual(events, [])
        self.assertEqual(position["status"], "OPEN")
        self.assertEqual(
            position["evaluation_status"], "ENTRY_CANDLE_TARGET_IGNORED"
        )
        self.assertEqual(position["entry_candle_time"], candle_start)
        self.assertEqual(position["candle_interval_ms"], 14_400_000)

    def test_legacy_seconds_checkpoint_is_normalized_before_gap_detection(self):
        position = self.register_position("1m")
        created_ms = PerformanceEngine.timestamp_ms(position["created_at"])
        checkpoint_ms = ((created_ms // 60_000) + 1) * 60_000
        position["last_evaluated_candle_time"] = checkpoint_ms // 1000
        self.engine.save()

        candles = [
            {"time": checkpoint_ms + 60_000, "open": 100.0,
             "high": 101.0, "low": 99.0},
            {"time": checkpoint_ms + 120_000, "open": 100.0,
             "high": 101.0, "low": 99.0},
        ]
        events = self.engine.evaluate_open_signals(
            "BTC/USD", candles, interval_ms=60_000, timeframe="1m"
        )

        self.assertEqual(events, [])
        self.assertEqual(position["status"], "OPEN")
        self.assertEqual(
            position["last_evaluated_candle_time"],
            checkpoint_ms + 120_000,
        )
        self.assertEqual(position["evaluation_status"], "NO_LEVEL_TOUCHED")

    def test_missing_initial_checkpoint_uses_entry_candle_and_does_not_advance(self):
        position = self.register_position("1m")
        created_ms = PerformanceEngine.timestamp_ms(position["created_at"])
        entry_candle_time = (created_ms // 60_000) * 60_000
        position["created_at"] = datetime.fromtimestamp(
            (entry_candle_time + 20_000) / 1000, tz=timezone.utc
        ).isoformat()
        position["last_evaluated_candle_time"] = None
        self.engine.save()

        events = self.engine.evaluate_open_signals(
            "BTC/USD",
            [{
                "time": entry_candle_time + 120_000,
                "open": 100.0,
                "high": 106.0,
                "low": 99.0,
            }],
            interval_ms=60_000,
            timeframe="1m",
            strict_initial_checkpoint=True,
        )

        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["event"], "REVIEW_REQUIRED")
        self.assertEqual(position["status"], "REVIEW_REQUIRED")
        self.assertEqual(position["evaluation_status"], "DATA_GAP_UNVERIFIED")
        self.assertIsNone(position["last_evaluated_candle_time"])
        self.assertEqual(
            position["first_missing_candle_time"], entry_candle_time
        )

    def test_invalid_future_entry_checkpoint_falls_back_to_created_at(self):
        position = self.register_position("1m")
        created_ms = PerformanceEngine.timestamp_ms(position["created_at"])
        entry_candle_time = (created_ms // 60_000) * 60_000
        position["created_at"] = datetime.fromtimestamp(
            (entry_candle_time + 20_000) / 1000, tz=timezone.utc
        ).isoformat()
        position["entry_candle_time"] = entry_candle_time + 60_000
        position["last_evaluated_candle_time"] = None
        self.engine.save()

        events = self.engine.evaluate_open_signals(
            "BTC/USD",
            [{
                "time": entry_candle_time + 120_000,
                "open": 100.0,
                "high": 106.0,
                "low": 99.0,
            }],
            interval_ms=60_000,
            timeframe="1m",
            strict_initial_checkpoint=True,
        )

        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["event"], "REVIEW_REQUIRED")
        self.assertEqual(position["status"], "REVIEW_REQUIRED")
        self.assertEqual(
            position["first_missing_candle_time"], entry_candle_time
        )

    def test_gaps_wholly_before_entry_do_not_quarantine_the_new_position(self):
        position = self.register_position("1m")
        created_ms = PerformanceEngine.timestamp_ms(position["created_at"])
        entry_candle_time = (created_ms // 60_000) * 60_000
        position["created_at"] = datetime.fromtimestamp(
            (entry_candle_time + 20_000) / 1000, tz=timezone.utc
        ).isoformat()
        position["last_evaluated_candle_time"] = None
        self.engine.save()

        events = self.engine.evaluate_open_signals(
            "BTC/USD",
            [
                {
                    "time": entry_candle_time - 120_000,
                    "open": 100.0,
                    "high": 106.0,
                    "low": 94.0,
                },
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
            timeframe="1m",
            strict_initial_checkpoint=True,
        )

        self.assertEqual(position["status"], "OPEN")
        self.assertEqual(position["highest_target_hit"], 1)
        self.assertEqual(
            position["last_evaluated_candle_time"],
            entry_candle_time + 60_000,
        )
        self.assertEqual([event.get("level") for event in events], ["TP1"])
        self.assertNotEqual(position["evaluation_status"], "DATA_GAP_UNVERIFIED")

    def test_multiple_contiguous_new_candles_do_not_create_false_gap(self):
        position = self.register_position("1m")
        checkpoint = PerformanceEngine.timestamp_ms(position["created_at"])
        position["last_evaluated_candle_time"] = checkpoint
        self.engine.save()

        candles = [
            {"time": checkpoint + 60_000, "open": 100.0, "high": 106.0, "low": 99.0},
            {"time": checkpoint + 120_000, "open": 106.0, "high": 111.0, "low": 105.0},
            {"time": checkpoint + 180_000, "open": 111.0, "high": 116.0, "low": 110.0},
        ]
        events = self.engine.evaluate_open_signals(
            "BTC/USD", candles, interval_ms=60_000, timeframe="1m"
        )

        self.assertEqual(
            [event.get("level") for event in events],
            ["TP1", "TP2", "TP3", "TP3"],
        )
        self.assertEqual(
            [event.get("event") for event in events],
            ["TARGET_HIT", "TARGET_HIT", "TARGET_HIT", "WIN"],
        )
        self.assertEqual(position["status"], "CLOSED")
        self.assertEqual(position["evaluation_status"], "TP3_TOUCHED")
        self.assertNotEqual(position["evaluation_status"], "DATA_GAP_UNVERIFIED")

    def test_futures_exit_quote_observation_is_persisted_once(self):
        self.engine.now = lambda: (
            datetime.now(timezone.utc) - timedelta(minutes=2)
        ).isoformat()
        signal_id = self.engine.register_signal({
            "market": "BTC/USD",
            "direction": "LONG",
            "timeframe": "1h",
            "entry": 100,
            "stop_loss": 95,
            "take_profits": [105, 110, 115],
            "confidence": 85,
            "risk": {
                "entry": 100,
                "stop_loss": 95,
                "take_profits": [105, 110, 115],
                "position_size": {
                    "quantity": 10.0,
                    "quantity_unit": "CONTRACTS",
                    "underlying_quantity": 0.01,
                    "contract_multiplier": 0.001,
                    "symbol": "BTC-SWAP-USDT",
                    "instrument_type": "USDT_PERPETUAL",
                },
            },
            "market_context": {
                "data_source": "TOOBIT_PERPETUAL",
                "contract_symbol": "BTC-SWAP-USDT",
            },
            "cost_model": {"fee_rate": 0.0008, "source": "TEST_SNAPSHOT"},
        })
        position = next(
            item for item in self.engine.records if item["id"] == signal_id
        )
        candle = self.future_candle(position, offset_ms=60_000, high=106, low=99)
        candle_close = candle["time"] + 60_000
        quote_time = candle_close + 2_000
        context = {
            "data_source": "TOOBIT_PERPETUAL",
            "instrument_type": "USDT_PERPETUAL",
            "contract_symbol": "BTC-SWAP-USDT",
            "contract_multiplier": 0.001,
            "best_bid": 104.9,
            "best_ask": 105.1,
            "book_mid_price": 105.0,
            "book_time": quote_time,
        }
        events = self.engine.evaluate_open_signals(
            "BTC/USD", [candle], interval_ms=60_000,
            timeframe="1h", instrument_context=context,
        )
        self.assertEqual(
            [event["level"] for event in events], ["TP1"],
            f"status={position.get('status')} evaluation={position.get('evaluation_status')} "
            f"created={position.get('created_at')} candle={candle.get('time')} "
            f"position_size={position.get('position_size')} context={position.get('market_context')}",
        )
        observations = position.get("exit_quote_observations")
        self.assertEqual(len(observations), 1)
        self.assertEqual(observations[0]["status"], "QUOTE_OBSERVED")
        self.assertEqual(observations[0]["level"], "TP1")
        self.assertEqual(observations[0]["quote_side"], "BID")
        self.assertEqual(observations[0]["observation_type"], "POST_CANDLE_TOP_OF_BOOK_OBSERVATION_NOT_EXECUTION")
        self.assertAlmostEqual(observations[0]["fee_estimate_usdt"], (0.01 / 3.0) * 104.9 * 0.0008)
        replay = self.engine.evaluate_open_signals(
            "BTC/USD", [candle], interval_ms=60_000,
            timeframe="1h", instrument_context=context,
        )
        self.assertEqual(replay, [])
        self.assertEqual(len(position["exit_quote_observations"]), 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
