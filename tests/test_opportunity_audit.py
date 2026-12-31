import json
import tempfile
import unittest
from pathlib import Path

from opportunity_audit import OpportunityAudit


class OpportunityAuditTests(unittest.TestCase):
    def test_detects_watch_only_delivery_for_exact_utc_timeframe_slot(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "opportunities.json"
            audit = OpportunityAudit(str(path))
            candle_time = 1700000000000
            slot = int((candle_time / 1000) // 3600)
            audit.record(
                "BTC/USD", "LONG", candle_time, "WATCH_ONLY_SENT",
                "Budget unavailable", timeframe="1h",
            )

            self.assertTrue(
                audit.has_timeframe_slot_status("1h", slot, "WATCH_ONLY_SENT")
            )
            self.assertFalse(
                audit.has_timeframe_slot_status("1h", slot + 1, "WATCH_ONLY_SENT")
            )
            self.assertFalse(
                audit.has_timeframe_slot_status("4h", slot, "WATCH_ONLY_SENT")
            )

    def test_explicit_watch_only_slot_overrides_signal_candle_slot(self):
        with tempfile.TemporaryDirectory() as directory:
            audit = OpportunityAudit(
                str(Path(directory) / "opportunities.json")
            )
            candle_time = 1700000000000
            signal_slot = int((candle_time / 1000) // (4 * 3600))
            dispatch_slot = signal_slot + 1
            audit.record(
                "BTC/USD",
                "LONG",
                candle_time,
                "WATCH_ONLY_QUEUED",
                "Global slot occupied",
                context={"slot_key": dispatch_slot},
                timeframe="4h",
            )

            self.assertTrue(
                audit.has_timeframe_slot_status(
                    "4h", dispatch_slot, "WATCH_ONLY_QUEUED"
                )
            )
            self.assertFalse(
                audit.has_timeframe_slot_status(
                    "4h", signal_slot, "WATCH_ONLY_QUEUED"
                )
            )

    def test_records_lifecycle_updates_for_same_market_candle(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "opportunities.json"
            audit = OpportunityAudit(str(path))
            audit.record(
                "BTC/USD", "LONG", 1700000000000, "ANALYTICAL_SETUP",
                "Strategy direction detected",
                {"adx": 19.2, "long_votes": 2},
            )
            audit.record(
                "BTC/USD", "LONG", 1700000000000,
                "REJECTED_ENTRY_CONFIRMATION", "5m trigger not confirmed",
                {"adx": 19.2},
            )

            records = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(len(records), 1)
            self.assertEqual(records[0]["latest_status"], "REJECTED_ENTRY_CONFIRMATION")
            self.assertEqual(len(records[0]["events"]), 2)
            self.assertEqual(records[0]["events"][0]["status"], "ANALYTICAL_SETUP")

    def test_collapses_identical_observations_across_audit_instances(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "opportunities.json"
            first = OpportunityAudit(str(path))
            first.record(
                "BTC/USD", "LONG", 1700000000000, "ANALYTICAL_SETUP",
                "Directional setup", {"adx": 21.0},
            )

            # A fresh instance simulates the next scheduled workflow execution.
            second = OpportunityAudit(str(path))
            second.record(
                "BTC/USD", "LONG", 1700000000000, "ANALYTICAL_SETUP",
                "Directional setup", {"adx": 21.0},
            )

            records = json.loads(path.read_text(encoding="utf-8"))
            events = records[0]["events"]
            self.assertEqual(len(events), 1)
            self.assertEqual(events[0]["occurrences"], 2)
            self.assertGreaterEqual(events[0]["last_seen"], events[0]["time"])

    def test_changed_reason_or_context_creates_new_event(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "opportunities.json"
            audit = OpportunityAudit(str(path))
            audit.record(
                "XAU/USD", "SHORT", 123, "ANALYTICAL_SETUP",
                "Initial setup", {"adx": 18.0},
            )
            audit.record(
                "XAU/USD", "SHORT", 123, "ANALYTICAL_SETUP",
                "Initial setup", {"adx": 19.0},
            )
            records = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(len(records[0]["events"]), 2)

    def test_rejects_invalid_direction_and_market(self):
        with tempfile.TemporaryDirectory() as directory:
            audit = OpportunityAudit(str(Path(directory) / "opportunities.json"))
            with self.assertRaises(ValueError):
                audit.record("BTC/USD", "WAIT", 1, "ANALYTICAL_SETUP", "x")
            with self.assertRaises(ValueError):
                audit.record("UNKNOWN", "LONG", 1, "ANALYTICAL_SETUP", "x")

    def test_non_finite_context_values_are_safely_serialized(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "opportunities.json"
            audit = OpportunityAudit(str(path))
            audit.record(
                "XAU/USD", "SHORT", 123, "ANALYTICAL_SETUP",
                "setup", {"adx": float("nan")},
            )
            records = json.loads(path.read_text(encoding="utf-8"))
            self.assertIsNone(records[0]["latest_context"]["adx"])

    def test_captures_only_future_perpetual_candles_and_finalizes_replay(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "opportunities.json"
            audit = OpportunityAudit(str(path))
            plan = {
                "opportunity_id": "BTC/USD|1h|LONG|1700000000000",
                "market": "BTC/USD",
                "direction": "LONG",
                "timeframe": "1h",
                "data_source": "TOOBIT_PERPETUAL",
                "instrument_type": "USDT_PERPETUAL",
                "contract_symbol": "BTC-SWAP-USDT",
                "mode": "PAPER_ONLY",
                "decision_time": 1700000000000,
                "entry": 100.0,
                "stop_loss": 95.0,
                "take_profits": [105.0, 110.0, 115.0],
            }
            audit.record(
                "BTC/USD", "LONG", 1700000000000,
                "REJECTED_MARKET_GUARD", "stress gate",
                timeframe="1h", replay_plan=plan,
            )
            rows = [
                {"time": 1700000000000, "open": 100, "high": 101, "low": 99, "close": 100},
                # First forward candle activates entry without touching any exit.
                {"time": 1700003600000, "open": 100, "high": 104, "low": 99, "close": 102},
                # Later candles reach targets only after entry activation.
                {"time": 1700007200000, "open": 105, "high": 111, "low": 104, "close": 110},
                {"time": 1700010800000, "open": 110, "high": 116, "low": 109, "close": 115},
            ]
            result = audit.capture_forward_candles(
                "BTC/USD", "1h", rows,
                data_source="TOOBIT_PERPETUAL",
                instrument_type="USDT_PERPETUAL",
            )
            self.assertEqual(result["captured"], 3)
            self.assertEqual(result["completed"], 1)
            stored = json.loads(path.read_text(encoding="utf-8"))[0]
            self.assertEqual(len(stored["replay_candles"]), 3)
            self.assertEqual(stored["replay_result"]["outcome"], "TP3")
            self.assertEqual(audit.replay_summary()["outcome_counts"], {"TP3": 1})

    def test_forward_capture_rejects_candles_overlapping_decision_candle(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "opportunities.json"
            audit = OpportunityAudit(str(path))
            decision_time = 1700000000000
            plan = {
                "market": "BTC/USD", "direction": "LONG", "timeframe": "1h",
                "data_source": "TOOBIT_PERPETUAL",
                "instrument_type": "USDT_PERPETUAL",
                "contract_symbol": "BTC-SWAP-USDT",
                "mode": "PAPER_ONLY",
                "decision_time": decision_time,
                "entry": 100.0, "stop_loss": 90.0,
                "take_profits": [110.0, 120.0, 130.0],
            }
            audit.record(
                "BTC/USD", "LONG", decision_time,
                "REJECTED_MARKET_STRESS", "stress",
                timeframe="1h", replay_plan=plan,
            )

            # This candle is fully closed now, but it began before the
            # decision candle closed and therefore overlaps pre-decision data.
            overlapping = {
                "time": decision_time + 1_800_000,
                "open": 100, "high": 102, "low": 99, "close": 101,
            }
            rejected = audit.capture_forward_candles(
                "BTC/USD", "1h", [overlapping],
                data_source="TOOBIT_PERPETUAL",
                instrument_type="USDT_PERPETUAL",
                completed_before_ms=decision_time + 7_200_000,
            )
            self.assertEqual(rejected["captured"], 0)

            # The first candle beginning at the decision candle's close is valid.
            first_forward = dict(overlapping, time=decision_time + 3_600_000)
            accepted = audit.capture_forward_candles(
                "BTC/USD", "1h", [first_forward],
                data_source="TOOBIT_PERPETUAL",
                instrument_type="USDT_PERPETUAL",
                completed_before_ms=decision_time + 7_200_000,
            )
            self.assertEqual(accepted["captured"], 1)
            stored = json.loads(path.read_text(encoding="utf-8"))[0]
            self.assertEqual(
                stored["replay_candles"][0]["timestamp"],
                decision_time + 3_600_000,
            )

    def test_forward_capture_waits_until_candle_is_fully_closed(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "opportunities.json"
            audit = OpportunityAudit(str(path))
            plan = {
                "market": "BTC/USD", "direction": "LONG", "timeframe": "1h",
                "data_source": "TOOBIT_PERPETUAL",
                "instrument_type": "USDT_PERPETUAL",
                "contract_symbol": "BTC-SWAP-USDT",
                "decision_time": 1700000000000,
                "entry": 100.0, "stop_loss": 90.0,
                "take_profits": [110.0, 120.0, 130.0],
            }
            audit.record("BTC/USD", "LONG", 1700000000000,
                         "REJECTED_MARKET_STRESS", "stress",
                         timeframe="1h", replay_plan=plan)
            candle = {
                "time": 1700003600000,
                "open": 100, "high": 102, "low": 99, "close": 101,
            }
            before_close = audit.capture_forward_candles(
                "BTC/USD", "1h", [candle],
                data_source="TOOBIT_PERPETUAL",
                instrument_type="USDT_PERPETUAL",
                completed_before_ms=1700007199999,
            )
            self.assertEqual(before_close["captured"], 0)
            exact_close = audit.capture_forward_candles(
                "BTC/USD", "1h", [candle],
                data_source="TOOBIT_PERPETUAL",
                instrument_type="USDT_PERPETUAL",
                completed_before_ms=1700007200000,
            )
            self.assertEqual(exact_close["captured"], 1)
            stored = json.loads(path.read_text(encoding="utf-8"))[0]
            self.assertEqual(len(stored["replay_candles"]), 1)

    def test_forward_capture_rejects_spot_and_wrong_timeframe(self):
        with tempfile.TemporaryDirectory() as directory:
            audit = OpportunityAudit(str(Path(directory) / "opportunities.json"))
            self.assertEqual(
                audit.capture_forward_candles(
                    "BTC/USD", "1h", [],
                    data_source="TOOBIT_SPOT",
                    instrument_type="SPOT",
                )["captured"],
                0,
            )
            self.assertEqual(
                audit.capture_forward_candles(
                    "BTC/USD", "15m", [],
                    data_source="TOOBIT_PERPETUAL",
                    instrument_type="USDT_PERPETUAL",
                )["captured"],
                0,
            )

    def test_replay_plan_is_not_overwritten_after_initial_capture(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "opportunities.json"
            audit = OpportunityAudit(str(path))
            first = {
                "market": "XAU/USD", "direction": "SHORT",
                "data_source": "TOOBIT_PERPETUAL",
                "instrument_type": "USDT_PERPETUAL",
                "contract_symbol": "XAU-SWAP-USDT",
                "decision_time": 1700000000000,
                "entry": 100.0, "stop_loss": 105.0,
                "take_profits": [95.0, 90.0, 85.0],
            }
            second = dict(first, entry=101.0)
            audit.record("XAU/USD", "SHORT", 1700000000000,
                         "REJECTED_A", "first", timeframe="4h", replay_plan=first)
            audit.record("XAU/USD", "SHORT", 1700000000000,
                         "REJECTED_B", "second", timeframe="4h", replay_plan=second)
            stored = json.loads(path.read_text(encoding="utf-8"))[0]
            self.assertEqual(stored["replay_plan"]["entry"], 100.0)

    def test_rejects_non_positive_record_limit(self):
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaises(ValueError):
                OpportunityAudit(str(Path(directory) / "opportunities.json"), max_records=0)

    def test_epoch_seconds_and_milliseconds_share_one_opportunity(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "opportunities.json"
            audit = OpportunityAudit(str(path))
            audit.record(
                "BTC/USD", "LONG", 1700000000, "ANALYTICAL_SETUP",
                "Directional setup", timeframe="1h",
            )
            audit.record(
                "BTC/USD", "LONG", 1700000000000, "REJECTED_ENTRY_CONFIRMATION",
                "Entry not confirmed", timeframe="1h",
            )

            records = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(len(records), 1)
            self.assertEqual(
                records[0]["opportunity_id"],
                "BTC/USD|1h|LONG|1700000000000",
            )
            self.assertEqual(records[0]["signal_candle_time"], "1700000000000")
            self.assertEqual(records[0]["latest_status"], "REJECTED_ENTRY_CONFIRMATION")
            self.assertEqual(len(records[0]["events"]), 2)

    def test_equivalent_timezone_iso_timestamps_share_one_opportunity(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "opportunities.json"
            audit = OpportunityAudit(str(path))
            audit.record(
                "XAU/USD", "SHORT", "2026-12-28T12:00:00+00:00",
                "ANALYTICAL_SETUP", "Setup", timeframe="4h",
            )
            audit.record(
                "XAU/USD", "SHORT", "2026-12-28T13:00:00+01:00",
                "WATCH_ONLY_SENT", "Risk budget full", timeframe="4h",
            )

            records = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(len(records), 1)
            self.assertEqual(
                records[0]["opportunity_id"],
                "XAU/USD|4h|SHORT|1798459200000",
            )
            self.assertEqual(records[0]["signal_candle_time"], "1798459200000")

    def test_same_candle_time_is_separate_between_timeframes(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "opportunities.json"
            audit = OpportunityAudit(str(path))
            audit.record(
                "BTC/USD", "LONG", 1700000000000, "ANALYTICAL_SETUP",
                "4h setup", {"adx": 24.0}, timeframe="4h",
            )
            audit.record(
                "BTC/USD", "LONG", 1700000000000, "ANALYTICAL_SETUP",
                "1h setup", {"adx": 20.0}, timeframe="1h",
            )

            records = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(len(records), 2)
            self.assertEqual(
                {record["timeframe"] for record in records},
                {"1h", "4h"},
            )


if __name__ == "__main__":
    unittest.main()
