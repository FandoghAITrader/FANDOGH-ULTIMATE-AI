import unittest

from execution_cost_engine import ExecutionCostEngine


class ExecutionCostEngineTests(unittest.TestCase):
    def setUp(self):
        self.now = 2_000_000_000_000
        self.context = {
            "data_source": "TOOBIT_PERPETUAL",
            "instrument_type": "USDT_PERPETUAL",
            "contract_symbol": "BTC-SWAP-USDT",
            "contract_multiplier": 0.001,
            "best_bid": 64999.0,
            "best_ask": 65001.0,
            "book_mid_price": 65000.0,
            "book_time": self.now - 2_000,
            "book_age_seconds": 2.0,
            "atr": 100.0,
            "atr": 100.0,
            "depth_bid_quantity_20": 1000000.0,
            "depth_ask_quantity_20": 1000000.0,
            "depth_source": "TOOBIT_USDT_PERPETUAL_ORDER_BOOK_DEPTH",
        }
        self.position = {
            "quantity": 10.0,
            "quantity_unit": "CONTRACTS",
            "underlying_quantity": 0.01,
            "contract_multiplier": 0.001,
            "symbol": "BTC-SWAP-USDT",
            "instrument_type": "USDT_PERPETUAL",
        }

    def test_long_entry_uses_ask_and_explicit_fee_without_depth_guess(self):
        result = ExecutionCostEngine.estimate_entry(
            "BTC/USD", "LONG", 65000.0, self.position, self.context,
            fee_rate=0.0008, fee_source="EXPLICIT_ENV_CONFIGURATION:BTC",
            now_ms=self.now,
        )
        self.assertEqual(result["entry_quote_status"], "OK")
        self.assertEqual(result["entry_quote_side"], "ASK")
        self.assertEqual(result["entry_quote_price"], 65001.0)
        self.assertAlmostEqual(result["entry_quote_spread_bps"], 0.3076923077)
        self.assertAlmostEqual(result["entry_spread_atr"], 0.02)
        self.assertAlmostEqual(result["entry_adverse_vs_plan_atr"], 0.01)
        self.assertAlmostEqual(result["entry_spread_cost_usdt"], 0.01)
        self.assertAlmostEqual(result["entry_quote_adverse_cost_usdt"], 0.01)
        self.assertAlmostEqual(result["entry_fee_estimate_usdt"], 0.520008)
        self.assertAlmostEqual(result["entry_one_way_cost_usdt"], 0.530008)
        self.assertEqual(result["entry_fee_status"], "ESTIMATED_FROM_EXPLICIT_RATE")
        self.assertEqual(
            result["depth_impact_status"],
            "WITHHELD_UNVERIFIED_DEPTH_QUANTITY_UNIT",
        )
        self.assertIsNone(result["depth_impact_estimate_usdt"])

    def test_short_entry_uses_bid_and_fee_missing_stays_explicit(self):
        result = ExecutionCostEngine.estimate_entry(
            "BTC/USD", "SHORT", 65000.0, self.position, self.context,
            now_ms=self.now,
        )
        self.assertEqual(result["entry_quote_side"], "BID")
        self.assertEqual(result["entry_quote_price"], 64999.0)
        self.assertEqual(result["execution_cost_status"], "SPREAD_ONLY")
        self.assertEqual(result["entry_fee_status"], "NOT_CONFIGURED")
        self.assertIsNone(result["entry_fee_estimate_usdt"])

    def test_spread_atr_is_unknown_when_atr_is_missing_or_invalid(self):
        for atr in (None, 0.0, -1.0, float("nan")):
            context = dict(self.context, atr=atr)
            result = ExecutionCostEngine.estimate_entry(
                "BTC/USD", "LONG", 65000.0, self.position, context,
                now_ms=self.now,
            )
            self.assertEqual(result["entry_quote_status"], "OK")
            self.assertIsNone(result["entry_spread_atr"])
            self.assertIsNone(result["entry_adverse_vs_plan_atr"])

    def test_stale_book_is_rejected(self):
        context = dict(self.context, book_time=self.now - 121_000)
        result = ExecutionCostEngine.estimate_entry(
            "BTC/USD", "LONG", 65000.0, self.position, context,
            now_ms=self.now,
        )
        self.assertEqual(result["entry_quote_status"], "STALE_OR_FUTURE_BOOK")
        self.assertIsNone(result["entry_spread_cost_usdt"])

    def test_contract_multiplier_mismatch_is_rejected(self):
        position = dict(self.position, contract_multiplier=0.01)
        result = ExecutionCostEngine.estimate_entry(
            "BTC/USD", "LONG", 65000.0, position, self.context,
            now_ms=self.now,
        )
        self.assertEqual(result["entry_quote_status"], "INVALID_CONTRACT_SIZING")

    def test_depth_quantity_unit_is_never_assumed(self):
        result = ExecutionCostEngine.estimate_entry(
            "BTC/USD", "LONG", 65000.0, self.position, self.context,
            now_ms=self.now,
        )
        self.assertEqual(result["depth_quantity_unit"], "UNVERIFIED_BY_PUBLIC_SPEC")
        self.assertIsNone(result["depth_impact_estimate_usdt"])

    def test_wrong_market_or_instrument_is_rejected(self):
        result = ExecutionCostEngine.estimate_entry(
            "XAU/USD", "LONG", 65000.0, self.position, self.context,
            now_ms=self.now,
        )
        self.assertEqual(result["entry_quote_status"], "INSTRUMENT_MISMATCH")


    def test_long_exit_observation_uses_bid_and_snapshotted_fee(self):
        candle_time = self.now - 62_000
        context = dict(self.context, book_time=candle_time + 60_000 + 2_000)
        result = ExecutionCostEngine.estimate_exit_observation(
            "BTC/USD", "LONG", 65010.0, 0.0033,
            self.position, context, candle_time, 60_000,
            fee_rate=0.0008, now_ms=self.now,
        )
        self.assertEqual(result["status"], "QUOTE_OBSERVED")
        self.assertEqual(result["quote_side"], "BID")
        self.assertEqual(result["quote_price"], 64999.0)
        self.assertAlmostEqual(result["spread_cost_usdt_estimate"], 0.0033)
        self.assertAlmostEqual(result["spread_atr"], 0.02)
        self.assertAlmostEqual(result["adverse_vs_theoretical_exit_atr"], 0.11)
        self.assertAlmostEqual(result["adverse_vs_theoretical_exit_usdt_estimate"], 0.0363)
        self.assertAlmostEqual(result["fee_estimate_usdt"], 0.0033 * 64999.0 * 0.0008)
        self.assertEqual(result["observation_type"], "POST_CANDLE_TOP_OF_BOOK_OBSERVATION_NOT_EXECUTION")
        self.assertAlmostEqual(result["quote_delay_after_candle_close_seconds"], 2.0)


    def test_exit_observation_rejects_non_lot_aligned_partial_quantity(self):
        candle_time = self.now - 62_000
        position = dict(
            self.position,
            quantity=3001.0,
            underlying_quantity=3.001,
            contract_quantity_step=0.1,
            underlying_step_size=0.0001,
            min_underlying_quantity=0.0001,
        )
        result = ExecutionCostEngine.estimate_exit_observation(
            "BTC/USD", "LONG", 65010.0, 1.0002,
            position, dict(self.context, book_time=self.now),
            candle_time, 60_000, now_ms=self.now,
        )
        self.assertEqual(result["status"], "INVALID_EXIT_LOT_SIZE")

    def test_exit_observation_accepts_lot_aligned_and_residual_quantities(self):
        candle_time = self.now - 62_000
        position = dict(
            self.position,
            quantity=3001.0,
            underlying_quantity=3.001,
            contract_quantity_step=0.1,
            underlying_step_size=0.0001,
            min_underlying_quantity=0.0001,
        )
        context = dict(self.context, book_time=self.now)
        for quantity in (1.0003, 2.0007, 1.0004, 3.001):
            result = ExecutionCostEngine.estimate_exit_observation(
                "BTC/USD", "LONG", 65010.0, quantity,
                position, context, candle_time, 60_000, now_ms=self.now,
            )
            self.assertEqual(result["status"], "QUOTE_OBSERVED")

    def test_short_exit_observation_uses_ask(self):
        candle_time = self.now - 62_000
        result = ExecutionCostEngine.estimate_exit_observation(
            "BTC/USD", "SHORT", 64990.0, 0.0033,
            self.position, dict(self.context, book_time=candle_time + 62_000),
            candle_time, 60_000, now_ms=self.now,
        )
        self.assertEqual(result["status"], "QUOTE_OBSERVED")
        self.assertEqual(result["quote_side"], "ASK")
        self.assertEqual(result["quote_price"], 65001.0)
        self.assertAlmostEqual(result["spread_atr"], 0.02)


    def test_exit_atr_metrics_remain_unknown_without_valid_atr(self):
        candle_time = self.now - 62_000
        for atr in (None, 0.0, -1.0, float("nan")):
            context = dict(self.context, atr=atr, book_time=candle_time + 62_000)
            result = ExecutionCostEngine.estimate_exit_observation(
                "BTC/USD", "LONG", 65000.0, 0.0033,
                self.position, context, candle_time, 60_000, now_ms=self.now,
            )
            self.assertEqual(result["status"], "QUOTE_OBSERVED")
            self.assertIsNone(result["spread_atr"])
            self.assertIsNone(result["adverse_vs_theoretical_exit_atr"])

    def test_exit_quote_far_from_candle_close_is_not_used(self):
        candle_time = self.now - 300_000
        result = ExecutionCostEngine.estimate_exit_observation(
            "BTC/USD", "LONG", 65000.0, 0.0033,
            self.position, self.context, candle_time, 60_000,
            now_ms=self.now,
        )
        self.assertEqual(result["status"], "QUOTE_NOT_CONTEMPORANEOUS_WITH_CANDLE_CLOSE")
        self.assertIsNone(result["quote_price"])


    def test_exit_quote_stale_or_invalid_sizing_is_rejected(self):
        candle_time = self.now - 62_000
        stale = dict(self.context, book_time=self.now - 121_000)
        result = ExecutionCostEngine.estimate_exit_observation(
            "BTC/USD", "LONG", 65000.0, 0.0033,
            self.position, stale, candle_time, 60_000, now_ms=self.now,
        )
        self.assertEqual(result["status"], "STALE_OR_FUTURE_BOOK")
        bad_position = dict(self.position, contract_multiplier=0.01)
        result = ExecutionCostEngine.estimate_exit_observation(
            "BTC/USD", "LONG", 65000.0, 0.0033,
            bad_position, self.context, candle_time, 60_000, now_ms=self.now,
        )
        self.assertEqual(result["status"], "INVALID_CONTRACT_SIZING")


if __name__ == "__main__":
    unittest.main()
