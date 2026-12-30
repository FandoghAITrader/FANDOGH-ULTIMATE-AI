import unittest

import pandas as pd

from unittest.mock import patch

from plus_research import (
    apply_funding_to_trade, build_verified_snapshot, evaluate_filters,
    fetch_historical_research_snapshot, shadow_sweep_fvg,
)


TOOBIT_CONTEXT = {
    "status": "OK",
    "data_source": "TOOBIT_PERPETUAL",
    "source_symbol": "BTC-SWAP-USDT",
    "instrument_type": "USDT_PERPETUAL",
}


def base_frame(rows=260):
    close = [100.0] * rows
    return pd.DataFrame({
        "open": close,
        "high": [value + 0.5 for value in close],
        "low": [value - 0.5 for value in close],
        "close": close,
        "volume": [100.0] * rows,
        "time": list(range(1, rows + 1)),
    })


class PlusResearchTests(unittest.TestCase):
    def test_four_filters_are_diagnostic_only(self):
        result = evaluate_filters(base_frame(), "LONG", "BTC/USD", TOOBIT_CONTEXT)
        self.assertEqual(result["status"], "OK")
        self.assertEqual(set(result["flags"]), {
            "ema_trend", "volume", "calm_volatility", "not_stretched"
        })
        self.assertEqual(result["filter_count"], 4)
        self.assertEqual(result["decision_effect"], "NONE")

    def test_short_side_ema_direction_is_reversed(self):
        data = base_frame()
        result = evaluate_filters(data, "SHORT", "BTC/USD", TOOBIT_CONTEXT)
        self.assertFalse(result["flags"]["ema_trend"])

    def test_rejects_insufficient_history(self):
        with self.assertRaises(ValueError):
            evaluate_filters(base_frame(249), "LONG", "BTC/USD", TOOBIT_CONTEXT)

    def test_rejects_invalid_ohlcv_and_timestamps(self):
        data = base_frame()
        data.loc[10, "volume"] = -1
        with self.assertRaises(ValueError):
            evaluate_filters(data, "LONG", "BTC/USD", TOOBIT_CONTEXT)
        data = base_frame()
        data.loc[10, "time"] = data.loc[9, "time"]
        with self.assertRaises(ValueError):
            evaluate_filters(data, "LONG", "BTC/USD", TOOBIT_CONTEXT)

    def test_rejects_invalid_side(self):
        with self.assertRaises(ValueError):
            evaluate_filters(base_frame(), "BUY", "BTC/USD", TOOBIT_CONTEXT)

    def test_shadow_enters_next_open_and_closes_at_target(self):
        data = base_frame(40)
        # Sweep below the previous 20-bar low, then reclaim it.
        data.loc[26, ["open", "high", "low", "close"]] = [99.5, 100.0, 98.0, 99.8]
        # Bullish FVG on signal candle 30: low > high two candles earlier.
        data.loc[30, ["open", "high", "low", "close"]] = [102.5, 103.0, 102.0, 102.8]
        data.loc[31, ["open", "high", "low", "close"]] = [103.0, 104.0, 102.5, 103.5]
        data.loc[32, ["open", "high", "low", "close"]] = [103.5, 114.0, 103.0, 113.0]
        result = shadow_sweep_fvg(data, market="BTC/USD", market_context=TOOBIT_CONTEXT, fee_rate=0.0, slippage_bps=0.0)
        self.assertEqual(result["summary"]["closed_trades"], 1)
        trade = result["trades"][0]
        self.assertEqual(trade["side"], "LONG")
        self.assertEqual(trade["entry_index"], 31)
        self.assertEqual(trade["exit_reason"], "TARGET")
        self.assertEqual(trade["net_r"], 2.0)

    def test_shadow_stop_wins_if_stop_and_target_touch_same_bar(self):
        data = base_frame(40)
        data.loc[26, ["open", "high", "low", "close"]] = [99.5, 100.0, 98.0, 99.8]
        data.loc[30, ["open", "high", "low", "close"]] = [102.5, 103.0, 102.0, 102.8]
        data.loc[31, ["open", "high", "low", "close"]] = [103.0, 114.0, 97.0, 103.5]
        result = shadow_sweep_fvg(data, market="BTC/USD", market_context=TOOBIT_CONTEXT, fee_rate=0.0, slippage_bps=0.0)
        self.assertEqual(result["summary"]["closed_trades"], 1)
        self.assertEqual(result["trades"][0]["exit_reason"], "STOP")
        self.assertEqual(result["trades"][0]["net_r"], -1.0)

    def test_shadow_keeps_unclosed_end_of_sample_trade(self):
        data = base_frame(40)
        data.loc[26, ["open", "high", "low", "close"]] = [99.5, 100.0, 98.0, 99.8]
        data.loc[30, ["open", "high", "low", "close"]] = [102.5, 103.0, 102.0, 102.8]
        data.loc[31:, ["open", "high", "low", "close"]] = [
            [103.0, 104.0, 102.5, 103.5]
        ] * 9
        result = shadow_sweep_fvg(data, market="BTC/USD", market_context=TOOBIT_CONTEXT, fee_rate=0.0, slippage_bps=0.0)
        self.assertEqual(result["summary"]["open_at_end"], 1)
        self.assertIsNone(result["trades"][0]["net_r"])

    def test_shadow_ignores_ambiguous_two_sided_sweep(self):
        data = base_frame(40)
        # One candle sweeps both the previous high and low, so direction is ambiguous.
        data.loc[26, ["open", "high", "low", "close"]] = [100.0, 103.0, 97.0, 100.0]
        data.loc[30, ["open", "high", "low", "close"]] = [102.5, 103.0, 102.0, 102.8]
        result = shadow_sweep_fvg(data, market="BTC/USD", market_context=TOOBIT_CONTEXT, fee_rate=0.0, slippage_bps=0.0)
        self.assertEqual(result["summary"]["total_signals_traded"], 0)

    def test_rejects_non_toobit_or_spot_market_context(self):
        bad_context = dict(TOOBIT_CONTEXT, data_source="SPOT")
        with self.assertRaises(ValueError):
            evaluate_filters(base_frame(), "LONG", "BTC/USD", bad_context)
        with self.assertRaises(ValueError):
            shadow_sweep_fvg(
                base_frame(40), market="BTC/USD", market_context=bad_context,
                fee_rate=0.0, slippage_bps=0.0,
            )

    def test_shadow_requires_explicit_cost_assumptions(self):
        with self.assertRaises(ValueError):
            shadow_sweep_fvg(
                base_frame(40), market="BTC/USD", market_context=TOOBIT_CONTEXT,
            )

    def test_shadow_rejects_bad_costs(self):
        with self.assertRaises(ValueError):
            shadow_sweep_fvg(base_frame(40), market="BTC/USD", market_context=TOOBIT_CONTEXT, fee_rate=-0.1, slippage_bps=0.0)


class VerifiedSnapshotTests(unittest.TestCase):
    def _feed(self, market="BTC/USD", interval="15m"):
        from market_data import INTERVALS
        step = INTERVALS[interval]
        now_ms = 2_000_000_000_000
        start = now_ms - 260 * step
        close = [100.0 + index * 0.01 for index in range(260)]
        candles = pd.DataFrame({
            "time": [start + index * step for index in range(260)],
            "open": close,
            "high": [value + 0.5 for value in close],
            "low": [value - 0.5 for value in close],
            "close": close,
            "volume": [100.0] * 260,
        })
        symbol = "BTC-SWAP-USDT" if market == "BTC/USD" else "XAU-SWAP-USDT"
        result = {
            "status": "OK",
            "data_source": "TOOBIT_PERPETUAL",
            "source_symbol": symbol,
            "main_interval": interval,
            "candles": candles,
            "age_minutes": 0.0,
            "trading_rules": {
                "market": market,
                "symbol": symbol,
                "instrument_type": "USDT_PERPETUAL",
            },
        }
        return result, now_ms

    def test_builds_snapshot_through_canonical_validator_for_btc_and_xau(self):
        for market in ("BTC/USD", "XAU/USD"):
            feed, now_ms = self._feed(market)
            snapshot = build_verified_snapshot(market, feed, now_ms=now_ms)
            self.assertEqual(snapshot["market"], market)
            self.assertEqual(snapshot["market_context"]["validation"], "MARKET_DATA_VALIDATE_DATA")
            self.assertEqual(len(snapshot["candles"]), 260)
            self.assertEqual(snapshot["decision_effect"], "NONE")

    def test_rejects_caller_fabricated_context_without_exchange_rules(self):
        feed, now_ms = self._feed()
        feed["trading_rules"] = None
        with self.assertRaises(ValueError):
            build_verified_snapshot("BTC/USD", feed, now_ms=now_ms)

    def test_rejects_spot_source_and_wrong_contract(self):
        feed, now_ms = self._feed()
        feed["data_source"] = "SPOT"
        with self.assertRaises(ValueError):
            build_verified_snapshot("BTC/USD", feed, now_ms=now_ms)
        feed, now_ms = self._feed()
        feed["trading_rules"]["symbol"] = "BTCUSDT"
        with self.assertRaises(ValueError):
            build_verified_snapshot("BTC/USD", feed, now_ms=now_ms)

    def test_rejects_stale_and_gapped_candles_via_canonical_validator(self):
        feed, now_ms = self._feed()
        with self.assertRaises(ValueError):
            build_verified_snapshot("BTC/USD", feed, now_ms=now_ms + 25 * 60_000)
        feed, now_ms = self._feed()
        feed["candles"].loc[250, "time"] += 3 * 15 * 60_000
        with self.assertRaises(ValueError):
            build_verified_snapshot("BTC/USD", feed, now_ms=now_ms)




class StrategyCoverageTests(unittest.TestCase):
    def test_real_downtrend_confirms_short_ema_filter(self):
        data = base_frame()
        close = [200.0 - index * 0.3 for index in range(len(data))]
        data["close"] = close
        data["open"] = close
        data["high"] = [value + 0.5 for value in close]
        data["low"] = [value - 0.5 for value in close]
        short = evaluate_filters(data, "SHORT", "BTC/USD", TOOBIT_CONTEXT)
        long = evaluate_filters(data, "LONG", "BTC/USD", TOOBIT_CONTEXT)
        self.assertTrue(short["flags"]["ema_trend"])
        self.assertFalse(long["flags"]["ema_trend"])
        self.assertLess(short["metrics"]["ema50"], short["metrics"]["ema200"])

    def test_xau_perpetual_context_is_accepted(self):
        context = dict(
            TOOBIT_CONTEXT,
            source_symbol="XAU-SWAP-USDT",
        )
        result = evaluate_filters(base_frame(), "LONG", "XAU/USD", context)
        self.assertEqual(result["status"], "OK")

    def test_short_sweep_fvg_enters_next_open_and_hits_target(self):
        data = base_frame(40)
        # Sweep above the previous 20-bar high and reclaim below it.
        data.loc[26, ["open", "high", "low", "close"]] = [100.2, 103.0, 100.0, 100.3]
        # Bearish FVG on signal bar 30: high < low two candles earlier.
        data.loc[28, ["open", "high", "low", "close"]] = [100.0, 100.5, 99.5, 100.0]
        data.loc[30, ["open", "high", "low", "close"]] = [98.3, 98.5, 98.0, 98.2]
        data.loc[31, ["open", "high", "low", "close"]] = [98.0, 98.2, 97.8, 98.0]
        data.loc[32, ["open", "high", "low", "close"]] = [97.5, 98.0, 87.0, 88.0]
        result = shadow_sweep_fvg(
            data, market="BTC/USD", market_context=TOOBIT_CONTEXT,
            fee_rate=0.0, slippage_bps=0.0,
        )
        self.assertEqual(result["summary"]["closed_trades"], 1)
        trade = result["trades"][0]
        self.assertEqual(trade["side"], "SHORT")
        self.assertEqual(trade["entry_index"], 31)
        self.assertEqual(trade["exit_reason"], "TARGET")
        self.assertEqual(trade["net_r"], 2.0)

    def test_no_sweep_means_no_shadow_trade(self):
        result = shadow_sweep_fvg(
            base_frame(40), market="BTC/USD", market_context=TOOBIT_CONTEXT,
            fee_rate=0.0, slippage_bps=0.0,
        )
        self.assertEqual(result["summary"]["total_signals_traded"], 0)

    def test_start_index_excludes_warmup_signals(self):
        data = base_frame(40)
        data.loc[26, ["open", "high", "low", "close"]] = [99.5, 100.0, 98.0, 99.8]
        data.loc[30, ["open", "high", "low", "close"]] = [102.5, 103.0, 102.0, 102.8]
        data.loc[31, ["open", "high", "low", "close"]] = [103.0, 104.0, 100.0, 103.5]
        data.loc[32, ["open", "high", "low", "close"]] = [103.5, 114.0, 103.0, 113.0]
        warm = shadow_sweep_fvg(
            data, market="BTC/USD", market_context=TOOBIT_CONTEXT,
            fee_rate=0.0, slippage_bps=0.0, start_index=31,
        )
        self.assertEqual(warm["summary"]["total_signals_traded"], 0)
        live = shadow_sweep_fvg(
            data, market="BTC/USD", market_context=TOOBIT_CONTEXT,
            fee_rate=0.0, slippage_bps=0.0, start_index=30,
        )
        self.assertEqual(live["summary"]["closed_trades"], 1)
        self.assertEqual(live["trades"][0]["signal_index"], 30)

    def test_rejects_invalid_start_index(self):
        data = base_frame(40)
        for start in (True, 0, 24, 39, 40, 1.5):
            with self.subTest(start=start):
                with self.assertRaises(ValueError):
                    shadow_sweep_fvg(
                        data, market="BTC/USD", market_context=TOOBIT_CONTEXT,
                        fee_rate=0.0, slippage_bps=0.0, start_index=start,
                    )

    def test_fee_and_slippage_reduce_net_r(self):
        data = base_frame(40)
        data.loc[26, ["open", "high", "low", "close"]] = [99.5, 100.0, 98.0, 99.8]
        data.loc[30, ["open", "high", "low", "close"]] = [102.5, 103.0, 102.0, 102.8]
        data.loc[31, ["open", "high", "low", "close"]] = [103.0, 104.0, 102.5, 103.5]
        data.loc[32, ["open", "high", "low", "close"]] = [103.5, 114.0, 103.0, 113.0]
        free = shadow_sweep_fvg(
            data, market="BTC/USD", market_context=TOOBIT_CONTEXT,
            fee_rate=0.0, slippage_bps=0.0,
        )
        charged = shadow_sweep_fvg(
            data, market="BTC/USD", market_context=TOOBIT_CONTEXT,
            fee_rate=0.001, slippage_bps=10.0,
        )
        self.assertLess(charged["trades"][0]["net_r"], free["trades"][0]["net_r"])
        self.assertGreater(charged["trades"][0]["estimated_cost_r"], 0)


class FundingAdjustmentTests(unittest.TestCase):
    def _history(self, rate=0.001):
        return {
            "market": "BTC/USD",
            "symbol": "BTC-SWAP-USDT",
            "source": "TOOBIT_PUBLIC_HISTORICAL_FUNDING_RATE",
            "pagination_complete": True,
            "start_time": 1000,
            "end_time": 3000,
            "records": [{
                "id": 77,
                "symbol": "BTC-SWAP-USDT",
                "settle_time": 2000,
                "settle_rate": rate,
                "source": "TOOBIT_HISTORY_FUNDING_RATE",
            }],
        }


    def _marks(self):
        return {
            "market": "BTC/USD",
            "symbol": "BTC-SWAP-USDT",
            "interval": "1m",
            "source": "TOOBIT_HISTORICAL_MARK_PRICE_KLINES",
            "empty_page_ranges": [],
            "candles": [{"time": 2000, "open": 100.0, "close": 100.1}],
        }

    def _trade(self, side="LONG"):
        return {
            "status": "CLOSED",
            "side": side,
            "entry": 110.0,
            "stop": 100.0,
            "net_r": 1.5,
        }

    def _rules(self, multiplier=1.0):
        return {
            "market": "BTC/USD",
            "symbol": "BTC-SWAP-USDT",
            "instrument_type": "USDT_PERPETUAL",
            "contract_multiplier": multiplier,
            "quantity_unit": "CONTRACTS",
            "lot_size_unit": "BASE_ASSET",
        }

    def test_positive_funding_charges_long_and_credits_short(self):
        long = apply_funding_to_trade(
            self._trade("LONG"), self._history(0.001), self._marks(),
            1000, 3000, 1.0, self._rules(),
        )
        short = apply_funding_to_trade(
            self._trade("SHORT"), self._history(0.001), self._marks(),
            1000, 3000, 1.0, self._rules(),
        )
        self.assertAlmostEqual(long["funding_cost_quote"], 0.1)
        self.assertAlmostEqual(short["funding_cost_quote"], -0.1)
        self.assertAlmostEqual(long["net_r_after_funding"], 1.49)
        self.assertAlmostEqual(short["net_r_after_funding"], 1.51)

    def test_zero_duration_trade_has_no_funding_settlement(self):
        result = apply_funding_to_trade(
            self._trade("LONG"), self._history(0.001), self._marks(),
            2000, 2000, 1.0, self._rules(),
        )
        self.assertEqual(result["funding_event_count"], 0)
        self.assertEqual(result["funding_cost_quote"], 0.0)
        self.assertEqual(result["net_r_after_funding"], 1.5)

    def test_negative_funding_reverses_cashflow(self):
        result = apply_funding_to_trade(
            self._trade("LONG"), self._history(-0.001), self._marks(),
            1000, 3000, 1.0, self._rules(),
        )
        self.assertAlmostEqual(result["funding_cost_quote"], -0.1)

    def test_contract_multiplier_scales_funding_cashflow(self):
        result = apply_funding_to_trade(
            self._trade("LONG"), self._history(0.001), self._marks(),
            1000, 3000, 1.0, self._rules(multiplier=10.0),
        )
        self.assertAlmostEqual(result["funding_cost_quote"], 1.0)
        self.assertAlmostEqual(result["funding_r"], 0.01)
        self.assertEqual(result["contract_multiplier"], 10.0)


    def test_accepts_distinct_funding_records_at_same_settlement_time(self):
        history = self._history(0.001)
        history["records"].append({
            "id": 102, "symbol": "BTC-SWAP-USDT",
            "settle_time": 2000, "settle_rate": 0.002,
            "source": "TOOBIT_HISTORY_FUNDING_RATE",
        })
        result = apply_funding_to_trade(
            self._trade("LONG"), history, self._marks(),
            1000, 3000, 1.0, self._rules(),
        )
        self.assertEqual(result["funding_event_count"], 2)
        self.assertAlmostEqual(result["funding_cost_quote"], 0.3)

    def test_rejects_mismatched_or_missing_contract_multiplier(self):
        bad_rules = self._rules()
        bad_rules["symbol"] = "BTCUSDT"
        with self.assertRaises(ValueError):
            apply_funding_to_trade(
                self._trade(), self._history(), self._marks(),
                1000, 3000, 1.0, bad_rules,
            )
        with self.assertRaises(ValueError):
            apply_funding_to_trade(
                self._trade(), self._history(), self._marks(),
                1000, 3000, 1.0, {},
            )

    def test_missing_exact_mark_or_incomplete_funding_fails_closed(self):
        with self.assertRaises(ValueError):
            apply_funding_to_trade(
                self._trade(), self._history(), {
                    "market": "BTC/USD", "symbol": "BTC-SWAP-USDT",
                    "interval": "1m", "source": "TOOBIT_HISTORICAL_MARK_PRICE_KLINES",
                    "empty_page_ranges": [], "candles": [],
                }, 1000, 3000, 1.0, self._rules(),
            )
        history = self._history()
        history["pagination_complete"] = False
        with self.assertRaises(ValueError):
            apply_funding_to_trade(
                self._trade(), history, self._marks(), 1000, 3000, 1.0, self._rules(),
            )





class HistoricalResearchSnapshotTests(unittest.TestCase):
    def test_builds_snapshot_from_complete_historical_perpetual_data(self):
        candles = base_frame(260)
        candles["time"] = [1_800_000_000_000 + i * 900_000 for i in range(260)]
        rules = {
            "market": "BTC/USD",
            "symbol": "BTC-SWAP-USDT",
            "instrument_type": "USDT_PERPETUAL",
            "contract_multiplier": 1.0,
        }
        with patch("market_data.fetch_market_rules", return_value=rules), patch(
            "market_data.fetch_historical_toobit", return_value=candles
        ) as fetch:
            result = fetch_historical_research_snapshot(
                "BTC/USD", "15m", 1_800_000_000_000,
                1_800_000_000_000 + 260 * 900_000,
            )
        fetch.assert_called_once()
        self.assertEqual(result["market_context"]["data_source"], "TOOBIT_PERPETUAL")
        self.assertEqual(result["market_context"]["source_symbol"], "BTC-SWAP-USDT")
        self.assertEqual(result["mode"], "PAPER_RESEARCH_ONLY")
        self.assertEqual(result["decision_effect"], "NONE")
        self.assertEqual(len(result["candles"]), 260)

    def test_rejects_spot_or_mismatched_contract_rules(self):
        rules = {
            "market": "BTC/USD",
            "symbol": "BTCUSDT",
            "instrument_type": "SPOT",
        }
        with patch("market_data.fetch_market_rules", return_value=rules):
            with self.assertRaises(ValueError):
                fetch_historical_research_snapshot(
                    "BTC/USD", "15m", 1_800_000_000_000,
                    1_800_000_900_000,
                )

    def test_rejects_invalid_historical_range_before_network(self):
        with self.assertRaises(ValueError):
            fetch_historical_research_snapshot(
                "BTC/USD", "15m", 1000, 1000
            )


if __name__ == "__main__":
    unittest.main(verbosity=2)
