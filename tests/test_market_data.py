
import unittest
import pandas as pd

from market_data import INTERVALS, TIMEFRAME_MIN_CANDLES, validate_data


class MarketDataValidationTests(unittest.TestCase):
    def test_daily_context_requests_only_the_validated_minimum_history(self):
        from unittest.mock import patch
        from market_data import fetch_timeframes, TIMEFRAME_MIN_CANDLES

        main = pd.DataFrame({
            "time": [1], "open": [100.0], "high": [101.0],
            "low": [99.0], "close": [100.5], "volume": [1.0],
        })
        with patch("market_data.fetch_interval", return_value=main) as fetch:
            result = fetch_timeframes("XAU/USD", main)

        self.assertEqual(len(result["1d"]), 1)
        self.assertEqual(fetch.call_args_list[-1].args, ("XAU/USD", "1d"))
        self.assertEqual(fetch.call_args_list[-1].kwargs, {"limit": 60})
        self.assertEqual(TIMEFRAME_MIN_CANDLES["1d"], 60)

    def test_insufficient_daily_history_fails_closed_without_dropping_other_timeframes(self):
        from unittest.mock import patch
        from market_data import fetch_timeframes

        main = pd.DataFrame({
            "time": [1], "open": [100.0], "high": [101.0],
            "low": [99.0], "close": [100.5], "volume": [1.0],
        })

        def fetch(market, interval, limit=500):
            if interval == "1d":
                raise ValueError("Historical 1d data does not cover requested start")
            return main

        with patch("market_data.fetch_interval", side_effect=fetch):
            result = fetch_timeframes("XAU/USD", main)

        self.assertEqual(result["1d"], [])
        self.assertTrue(result["1h"])
        self.assertTrue(result["4h"])
        self.assertTrue(result["5m"])

    def make_frame(self, interval, now_ms, count=None):
        step = INTERVALS[interval]
        count = count or TIMEFRAME_MIN_CANDLES[interval]
        latest_open = now_ms - step - 60_000
        times = [latest_open - step * i for i in reversed(range(count))]
        return pd.DataFrame({
            "time": times,
            "open": [100.0] * count,
            "high": [102.0] * count,
            "low": [99.0] * count,
            "close": [101.0] * count,
            "volume": [10.0] * count,
        })

    def test_one_minute_lifecycle_interval_has_strict_freshness(self):
        self.assertEqual(INTERVALS["1m"], 60_000)
        self.assertEqual(TIMEFRAME_MIN_CANDLES["1m"], 120)

    def test_accepts_fresh_closed_5m_candles(self):
        now = 2_000_000_000_000
        frame = self.make_frame("5m", now)
        result = validate_data(frame, "BTC/USD", "5m", now_ms=now)
        self.assertEqual(len(result), TIMEFRAME_MIN_CANDLES["5m"])

    def test_discards_unfinished_latest_candle(self):
        now = 2_000_000_000_000
        frame = self.make_frame("5m", now)
        frame.loc[len(frame)] = [now - 60_000, 100, 102, 99, 101, 10]
        result = validate_data(frame, "BTC/USD", "5m", now_ms=now)
        self.assertLess(int(result["time"].iloc[-1]) + INTERVALS["5m"], now)

    def test_rejects_stale_5m_data(self):
        now = 2_000_000_000_000
        frame = self.make_frame("5m", now)
        frame["time"] -= 11 * 60_000
        with self.assertRaisesRegex(ValueError, "stale 5m"):
            validate_data(frame, "BTC/USD", "5m", now_ms=now)

    def test_rejects_large_recent_candle_gap(self):
        now = 2_000_000_000_000
        frame = self.make_frame("5m", now, count=65)
        frame = frame.drop(index=[61, 62]).reset_index(drop=True)
        with self.assertRaisesRegex(ValueError, "gap in recent candles"):
            validate_data(frame, "BTC/USD", "5m", now_ms=now)

    def test_rejects_invalid_ohlc(self):
        now = 2_000_000_000_000
        frame = self.make_frame("5m", now)
        frame.loc[frame.index[-1], "high"] = 90
        with self.assertRaisesRegex(ValueError, "invalid OHLCV"):
            validate_data(frame, "BTC/USD", "5m", now_ms=now)

    def test_rejects_unsupported_interval(self):
        with self.assertRaisesRegex(ValueError, "Unsupported interval"):
            validate_data(pd.DataFrame(), "BTC/USD", "2m", now_ms=2_000_000_000_000)


    def test_live_candle_fetch_retries_rate_limit_response(self):
        import time
        from unittest.mock import patch

        from market_data import fetch_toobit

        class FakeResponse:
            def __init__(self, payload, status_code=200, headers=None):
                self.payload = payload
                self.status_code = status_code
                self.headers = headers or {}

            def raise_for_status(self):
                return None

            def json(self):
                return self.payload

        interval = INTERVALS["1h"]
        now = int(time.time() * 1000)
        latest_open = (now // interval) * interval - interval
        rows = [
            [
                latest_open - interval * offset,
                "100.0",
                "102.0",
                "99.0",
                "101.0",
                "10.0",
            ]
            for offset in reversed(range(60))
        ]

        limited = FakeResponse(
            [],
            status_code=429,
            headers={"Retry-After": "1"},
        )
        success = FakeResponse(rows)

        with patch("market_data.SESSION.get", side_effect=[limited, success]) as get:
            with patch("market_data.time.sleep") as sleep:
                result = fetch_toobit("BTC/USD", interval="1h", limit=60)

        self.assertEqual(len(result), 60)
        self.assertEqual(get.call_count, 2)
        self.assertEqual(
            get.call_args_list[-1].kwargs["params"]["symbol"],
            "BTC-SWAP-USDT",
        )
        self.assertEqual(
            get.call_args_list[-1].args[0],
            "https://api.toobit.com/quote/v1/klines",
        )
        sleep.assert_called_once_with(1.0)



    def test_exchange_info_fetch_retries_rate_limit_response(self):
        from unittest.mock import patch

        from market_data import fetch_exchange_info, _EXCHANGE_INFO_CACHE

        class FakeResponse:
            def __init__(self, payload, status_code=200, headers=None):
                self.payload = payload
                self.status_code = status_code
                self.headers = headers or {}

            def raise_for_status(self):
                return None

            def json(self):
                return self.payload

        limited = FakeResponse(
            [],
            status_code=429,
            headers={"Retry-After": "1"},
        )
        payload = {"symbols": [], "contracts": []}
        success = FakeResponse(payload)

        _EXCHANGE_INFO_CACHE["expires_at"] = 0.0
        _EXCHANGE_INFO_CACHE["payload"] = None

        try:
            with patch("market_data.SESSION.get", side_effect=[limited, success]) as get:
                with patch("market_data.time.sleep") as sleep:
                    result = fetch_exchange_info(force_refresh=True)

            self.assertEqual(result, payload)
            self.assertEqual(get.call_count, 2)
            sleep.assert_called_once_with(1.0)
        finally:
            _EXCHANGE_INFO_CACHE["expires_at"] = 0.0
            _EXCHANGE_INFO_CACHE["payload"] = None


    def test_rejects_spot_symbol_configuration_before_network_request(self):
        from unittest.mock import patch
        from market_data import fetch_toobit, MARKET_SYMBOLS

        with patch.dict(
            MARKET_SYMBOLS,
            {"BTC/USD": {"symbol": "BTCUSDT", "source": "TOOBIT_SPOT"}},
        ):
            with patch("market_data.SESSION.get") as get:
                with self.assertRaisesRegex(ValueError, "exact approved Toobit"):
                    fetch_toobit("BTC/USD", interval="1h", limit=60)
                get.assert_not_called()

    def test_rejects_perpetual_source_with_spot_symbol(self):
        from unittest.mock import patch
        from market_data import fetch_toobit, MARKET_SYMBOLS

        with patch.dict(
            MARKET_SYMBOLS,
            {"BTC/USD": {"symbol": "BTCUSDT", "source": "TOOBIT_PERPETUAL"}},
        ):
            with patch("market_data.SESSION.get") as get:
                with self.assertRaisesRegex(ValueError, "exact approved Toobit"):
                    fetch_toobit("BTC/USD", interval="1h", limit=60)
                get.assert_not_called()


    def test_perpetual_depth_imbalance_keeps_unit_provenance_unverified(self):
        from unittest.mock import patch
        from market_data import fetch_live_order_book_depth

        now = 2_000_000_000_000
        payload = {
            "t": now - 1_000,
            "b": [[str(65000 - i), "1.25"] for i in range(20)],
            "a": [[str(65002 + i), "1.50"] for i in range(20)],
        }

        class FakeResponse:
            def json(self):
                return payload

        with patch("market_data._get_historical_page", return_value=FakeResponse()) as get:
            result = fetch_live_order_book_depth("BTC/USD", now_ms=now, limit=20)

        self.assertEqual(get.call_args.kwargs["url"], "https://api.toobit.com/quote/v1/depth")
        self.assertEqual(get.call_args.args[0]["symbol"], "BTC-SWAP-USDT")
        self.assertIsNotNone(result["imbalance_20"])
        self.assertGreaterEqual(result["imbalance_20"], -1.0)
        self.assertLessEqual(result["imbalance_20"], 1.0)
        self.assertEqual(result["depth_quantity_unit"], "UNVERIFIED_BY_PUBLIC_SPEC")
        self.assertFalse(result["depth_quantity_unit_verified"])
        self.assertFalse(result["depth_impact_eligible"])



    def test_collapses_identical_duplicate_candles(self):
        now = 2_000_000_000_000
        frame = self.make_frame("5m", now)
        frame = pd.concat([frame, frame.iloc[[-1]]], ignore_index=True)
        result = validate_data(frame, "BTC/USD", "5m", now_ms=now)
        self.assertEqual(len(result), TIMEFRAME_MIN_CANDLES["5m"])

    def test_rejects_conflicting_duplicate_candles(self):
        now = 2_000_000_000_000
        frame = self.make_frame("5m", now)
        duplicate = frame.iloc[[-1]].copy()
        duplicate.loc[duplicate.index[0], "close"] = 100.5
        frame = pd.concat([frame, duplicate], ignore_index=True)
        with self.assertRaisesRegex(ValueError, "conflicting duplicate candle timestamp"):
            validate_data(frame, "BTC/USD", "5m", now_ms=now)

if __name__ == "__main__":
    unittest.main()
