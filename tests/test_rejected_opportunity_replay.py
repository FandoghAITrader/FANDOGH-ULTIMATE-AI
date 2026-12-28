import unittest

from rejected_opportunity_replay import replay_rejected_opportunity, summarize_replays


def setup(direction="LONG"):
    if direction == "LONG":
        entry, stop, targets = 100, 95, [105, 110]
    else:
        entry, stop, targets = 100, 105, [95, 90]
    return {
        "opportunity_id": "BTC/USD|1h|LONG|test",
        "market": "BTC/USD",
        "direction": direction,
        "data_source": "TOOBIT_PERPETUAL",
        "instrument_type": "USDT_PERPETUAL",
        "contract_symbol": "BTC-SWAP-USDT",
        "mode": "PAPER_ONLY",
        "decision_time": 1000,
        "entry": entry,
        "stop_loss": stop,
        "take_profits": targets,
    }


def candle(ts, o, h, l, c):
    return {"timestamp": ts, "open": o, "high": h, "low": l, "close": c}


class RejectedOpportunityReplayTests(unittest.TestCase):
    def test_long_target_sequence(self):
        result = replay_rejected_opportunity(setup(), [
            candle(2000, 100, 104, 99, 103),
            candle(3000, 103, 106, 102, 105),
            candle(4000, 105, 111, 104, 110),
        ])
        self.assertEqual(result["outcome"], "TP2")
        self.assertEqual(result["targets_hit"], [1, 2])

    def test_short_stop(self):
        result = replay_rejected_opportunity(setup("SHORT"), [
            candle(2000, 100, 101, 99, 100),
            candle(3000, 100, 106, 99, 104),
        ])
        self.assertEqual(result["outcome"], "STOP_LOSS")

    def test_targets_before_entry_do_not_count_as_a_trade(self):
        result = replay_rejected_opportunity(setup(), [
            candle(2000, 108, 112, 106, 110),
            candle(3000, 110, 115, 107, 112),
        ])
        self.assertEqual(result["outcome"], "ENTRY_NOT_TRIGGERED")
        self.assertFalse(result["entry_triggered"])
        self.assertEqual(result["targets_hit"], [])

    def test_entry_and_target_in_same_candle_is_ambiguous(self):
        result = replay_rejected_opportunity(setup(), [
            candle(2000, 103, 106, 99, 105),
        ])
        self.assertEqual(result["outcome"], "AMBIGUOUS")
        self.assertTrue(result["entry_triggered"])
        self.assertTrue(result["ambiguous"])

    def test_entry_then_target_on_later_candle_is_counted(self):
        result = replay_rejected_opportunity(setup(), [
            candle(2000, 102, 104, 99, 103),
            candle(3000, 103, 106, 102, 105),
            candle(4000, 105, 111, 104, 110),
        ])
        self.assertEqual(result["outcome"], "TP2")
        self.assertTrue(result["entry_triggered"])
        self.assertEqual(result["targets_hit"], [1, 2])

    def test_same_candle_stop_and_first_target_is_ambiguous(self):
        result = replay_rejected_opportunity(setup(), [candle(2000, 100, 106, 94, 101)])
        self.assertEqual(result["outcome"], "AMBIGUOUS")
        self.assertTrue(result["ambiguous"])

    def test_rejects_non_perpetual_provenance(self):
        data = setup()
        data["data_source"] = "TOOBIT_SPOT"
        with self.assertRaises(ValueError):
            replay_rejected_opportunity(data, [candle(2000, 100, 101, 99, 100)])

    def test_rejects_generic_perpetual_type(self):
        data = setup()
        data["instrument_type"] = "PERPETUAL"
        with self.assertRaises(ValueError):
            replay_rejected_opportunity(data, [candle(2000, 100, 101, 99, 100)])

    def test_rejects_wrong_contract_symbol(self):
        data = setup()
        data["contract_symbol"] = "BTC-USDT"
        with self.assertRaises(ValueError):
            replay_rejected_opportunity(data, [candle(2000, 100, 101, 99, 100)])

    def test_rejects_non_paper_mode(self):
        data = setup()
        data["mode"] = "LIVE"
        with self.assertRaises(ValueError):
            replay_rejected_opportunity(data, [candle(2000, 100, 101, 99, 100)])

    def test_rejects_pre_decision_candles(self):
        with self.assertRaises(ValueError):
            replay_rejected_opportunity(setup(), [candle(1000, 100, 101, 99, 100)])

    def test_rejects_bad_ohlc_geometry(self):
        with self.assertRaises(ValueError):
            replay_rejected_opportunity(setup(), [candle(2000, 100, 99, 98, 100)])

    def test_normalizes_real_epoch_seconds_to_milliseconds(self):
        data = setup()
        data["decision_time"] = 1_767_000_000
        result = replay_rejected_opportunity(data, [])
        self.assertEqual(result["decision_time"], 1_767_000_000_000)

    def test_normalizes_epoch_seconds_and_milliseconds_consistently(self):
        data = setup()
        data["decision_time"] = 1_767_000_000
        result = replay_rejected_opportunity(
            data,
            [candle(1_767_000_001, 100, 106, 99, 105)],
        )
        self.assertEqual(result["outcome"], "AMBIGUOUS")
        self.assertEqual(result["entry_trigger_candle_time"], 1_767_000_001_000)

    def test_rejects_non_finite_or_non_positive_decision_timestamps(self):
        for invalid in (float("nan"), float("inf"), float("-inf"), 0, -1):
            data = setup()
            data["decision_time"] = invalid
            with self.subTest(timestamp=invalid):
                with self.assertRaises(ValueError):
                    replay_rejected_opportunity(data, [])

    def test_rejects_non_finite_forward_candle_timestamps(self):
        for invalid in (float("nan"), float("inf"), float("-inf"), 0, -1):
            with self.subTest(timestamp=invalid):
                with self.assertRaises(ValueError):
                    replay_rejected_opportunity(
                        setup(),
                        [candle(invalid, 100, 101, 99, 100)],
                    )

    def test_summary_excludes_ambiguous_from_measured(self):
        report = summarize_replays([
            {"mode": "PAPER_ONLY", "outcome": "TP2"},
            {"mode": "PAPER_ONLY", "outcome": "AMBIGUOUS"},
            {"mode": "PAPER_ONLY", "outcome": "UNRESOLVED"},
        ])
        self.assertEqual(report["measured_terminal_outcomes"], 1)
        self.assertEqual(report["ambiguous_excluded"], 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
