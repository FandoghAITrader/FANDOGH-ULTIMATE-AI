import unittest

import pandas as pd

from plus_research import build_verified_snapshot, evaluate_filters, shadow_sweep_fvg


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


if __name__ == "__main__":
    unittest.main(verbosity=2)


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


