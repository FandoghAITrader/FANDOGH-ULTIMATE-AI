import unittest

from funding_engine import apply_historical_funding


class HistoricalFundingEngineTests(unittest.TestCase):
    def setUp(self):
        self.entry = 1_800_000_000_000
        self.hour = 3_600_000
        self.trade = {
            "status": "CLOSED",
            "direction": "LONG",
            "entry_candle_time": self.entry,
            "exit_candle_time": self.entry + 4 * self.hour,
            "position_size": {"underlying_quantity": 2.0},
            "target_hit_candle_times": [None, None, None],
            "costs": {"net_pnl_before_funding": 12.5},
        }
        self.event_time = self.entry + 2 * self.hour
        self.records = [{
            "id": 7,
            "settle_time": self.event_time,
            "settle_rate": 0.001,
            "funding_type": 0,
        }]
        self.marks = [{"time": self.event_time, "open": 2500.0}]

    def test_long_pays_positive_funding_rate(self):
        result = apply_historical_funding(
            self.trade, self.records, self.marks, True
        )
        self.assertTrue(result["funding_included"])
        self.assertAlmostEqual(result["funding_pnl"], -5.0)
        self.assertAlmostEqual(result["net_pnl"], 7.5)

    def test_short_receives_positive_funding_rate(self):
        trade = dict(self.trade, direction="SHORT")
        result = apply_historical_funding(trade, self.records, self.marks, True)
        self.assertAlmostEqual(result["funding_pnl"], 5.0)
        self.assertAlmostEqual(result["net_pnl"], 17.5)

    def test_negative_rate_reverses_cashflow(self):
        records = [dict(self.records[0], settle_rate=-0.002)]
        result = apply_historical_funding(
            self.trade, records, self.marks, True
        )
        self.assertAlmostEqual(result["funding_pnl"], 10.0)

    def test_partial_targets_reduce_funding_exposure_after_target_candle(self):
        trade = dict(self.trade, target_hit_candle_times=[
            self.entry + self.hour, None, None
        ])
        result = apply_historical_funding(
            trade, self.records, self.marks, True
        )
        self.assertAlmostEqual(result["funding_pnl"], -10.0 / 3.0)
        self.assertAlmostEqual(
            result["funding_payments"][0]["underlying_quantity"], 4.0 / 3.0
        )

    def test_settlement_in_partial_exit_candle_is_ambiguous(self):
        trade = dict(self.trade, target_hit_candle_times=[
            self.event_time, None, None
        ])
        result = apply_historical_funding(
            trade, self.records, self.marks, True
        )
        self.assertFalse(result["funding_included"])
        self.assertEqual(
            result["funding_status"], "AMBIGUOUS_PARTIAL_EXIT_SETTLEMENT"
        )

    def test_settlement_in_exit_candle_is_ambiguous(self):
        records = [dict(self.records[0], settle_time=self.trade["exit_candle_time"])]
        marks = [{"time": records[0]["settle_time"], "open": 2500.0}]
        result = apply_historical_funding(self.trade, records, marks, True)
        self.assertEqual(
            result["funding_status"], "AMBIGUOUS_EXIT_CANDLE_SETTLEMENT"
        )

    def test_exact_15m_mark_bar_open_is_accepted_at_settlement_boundary(self):
        marks = [{
            "time": self.event_time,
            "open": 2500.0,
            "interval": "15m",
        }]
        result = apply_historical_funding(
            self.trade, self.records, marks, True
        )
        self.assertTrue(result["funding_included"])
        self.assertAlmostEqual(result["funding_pnl"], -5.0)
        self.assertEqual(
            result["funding_payments"][0]["mark_price_interval"], "15m"
        )

    def test_15m_mark_bar_is_not_used_for_nearby_settlement_timestamp(self):
        marks = [{
            "time": self.event_time - 60_000,
            "open": 2500.0,
            "interval": "15m",
        }]
        result = apply_historical_funding(
            self.trade, self.records, marks, True
        )
        self.assertFalse(result["funding_included"])
        self.assertEqual(
            result["funding_status"], "SETTLEMENT_MARK_PRICE_MISSING"
        )

    def test_exact_mark_price_is_required(self):
        result = apply_historical_funding(
            self.trade, self.records, [], True
        )
        self.assertEqual(result["funding_status"], "SETTLEMENT_MARK_PRICE_MISSING")
        self.assertIsNone(result["net_pnl"])

    def test_incomplete_history_withholds_funding(self):
        result = apply_historical_funding(
            self.trade, self.records, self.marks, False
        )
        self.assertEqual(result["funding_status"], "FUNDING_HISTORY_INCOMPLETE")
        self.assertIsNone(result["net_pnl"])

    def test_no_settlement_during_trade_adds_zero_funding(self):
        records = [dict(self.records[0], settle_time=self.entry - self.hour)]
        result = apply_historical_funding(
            self.trade, records, [], True
        )
        self.assertTrue(result["funding_included"])
        self.assertEqual(result["funding_pnl"], 0.0)
        self.assertEqual(result["net_pnl"], 12.5)

    def test_special_dividend_settlement_is_withheld_without_sign_guess(self):
        records = [dict(self.records[0], funding_type=1)]
        result = apply_historical_funding(
            self.trade, records, self.marks, True
        )
        self.assertFalse(result["funding_included"])
        self.assertEqual(
            result["funding_status"],
            "SPECIAL_DIVIDEND_SETTLEMENT_UNSUPPORTED",
        )
        self.assertIsNone(result["net_pnl"])

    def test_entry_at_settlement_timestamp_is_ambiguous(self):
        records = [dict(self.records[0], settle_time=self.entry)]
        result = apply_historical_funding(
            self.trade, records, [], True
        )
        self.assertEqual(result["funding_status"], "AMBIGUOUS_ENTRY_SETTLEMENT")


    def test_duplicate_identical_funding_rows_are_counted_once(self):
        result = apply_historical_funding(
            self.trade, self.records * 2, self.marks, True
        )
        self.assertTrue(result["funding_included"])
        self.assertAlmostEqual(result["funding_pnl"], -5.0)
        self.assertEqual(len(result["funding_payments"]), 1)

    def test_conflicting_duplicate_funding_id_fails_closed(self):
        duplicate = dict(self.records[0], settle_rate=0.002)
        result = apply_historical_funding(
            self.trade, self.records + [duplicate], self.marks, True
        )
        self.assertFalse(result["funding_included"])
        self.assertEqual(
            result["funding_status"],
            "DUPLICATE_FUNDING_RECORD_CONFLICT",
        )

    def test_boolean_funding_rate_is_rejected(self):
        records = [dict(self.records[0], settle_rate=True)]
        result = apply_historical_funding(
            self.trade, records, self.marks, True
        )
        self.assertEqual(result["funding_status"], "INVALID_FUNDING_RECORD")

    def test_conflicting_duplicate_mark_timestamp_fails_closed(self):
        marks = self.marks + [{"time": self.event_time, "open": 2600.0}]
        result = apply_historical_funding(
            self.trade, self.records, marks, True
        )
        self.assertEqual(
            result["funding_status"], "INVALID_FUNDING_OR_MARK_DATA"
        )

    def test_target_timing_after_exit_is_rejected(self):
        trade = dict(self.trade, target_hit_candle_times=[
            self.trade["exit_candle_time"] + self.hour, None, None
        ])
        result = apply_historical_funding(
            trade, self.records, self.marks, True
        )
        self.assertEqual(
            result["funding_status"], "INVALID_FUNDING_OR_MARK_DATA"
        )

    def test_target_timing_must_be_chronological(self):
        trade = dict(self.trade, target_hit_candle_times=[
            self.entry + 3 * self.hour,
            self.entry + self.hour,
            None,
        ])
        result = apply_historical_funding(
            trade, self.records, self.marks, True
        )
        self.assertEqual(
            result["funding_status"], "INVALID_FUNDING_OR_MARK_DATA"
        )


if __name__ == "__main__":
    unittest.main()
