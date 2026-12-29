import unittest
from unittest.mock import patch

from market_data import INTERVALS, fetch_historical_toobit, fetch_toobit


class FakeResponse:
    status_code = 200
    headers = {}

    def __init__(self, rows):
        self.rows = rows

    def raise_for_status(self):
        return None

    def json(self):
        return self.rows


class HistoricalPaginationTests(unittest.TestCase):
    def test_splits_long_history_into_bounded_windows_and_continues_short_pages(self):
        interval = INTERVALS["1h"]
        start = 1_700_000_000_000
        end = start + 5 * interval

        def row(index):
            timestamp = start + index * interval
            return [timestamp, "100", "102", "99", "101", "10"]

        pages = [
            FakeResponse([row(0), row(1)]),
            FakeResponse([row(2), row(3)]),
            FakeResponse([row(4)]),
        ]
        with patch("market_data._get_historical_page", side_effect=pages) as get:
            result = fetch_historical_toobit(
                "BTC/USD", "1h", start, end, limit=3
            )

        self.assertEqual(len(result), 5)
        self.assertEqual(int(result["time"].iloc[0]), start)
        self.assertEqual(int(result["time"].iloc[-1]), start + 4 * interval)
        self.assertEqual(get.call_count, 3)
        self.assertEqual(
            [call.args[0]["startTime"] for call in get.call_args_list],
            [start, start + 2 * interval, start + 4 * interval],
        )
        self.assertEqual(
            [call.args[0]["endTime"] for call in get.call_args_list],
            [start + 2 * interval, start + 4 * interval, end],
        )

    def test_rejects_silent_partial_history_at_requested_start(self):
        interval = INTERVALS["1h"]
        start = 1_700_000_000_000
        end = start + 10 * interval
        rows = [
            [start + (index + 5) * interval, "100", "102", "99", "101", "10"]
            for index in range(5)
        ]
        with patch(
            "market_data._get_historical_page",
            return_value=FakeResponse(rows),
        ):
            with self.assertRaisesRegex(ValueError, "does not cover requested start"):
                fetch_historical_toobit("BTC/USD", "1h", start, end, limit=10)

    def test_rejects_missing_candle_between_bounded_pages(self):
        interval = INTERVALS["1h"]
        start = 1_700_000_000_000
        end = start + 5 * interval

        def row(index):
            timestamp = start + index * interval
            return [timestamp, "100", "102", "99", "101", "10"]

        pages = [
            FakeResponse([row(0), row(1)]),
            FakeResponse([row(3), row(4)]),
        ]
        with patch("market_data._get_historical_page", side_effect=pages):
            with self.assertRaisesRegex(ValueError, "missing candles"):
                fetch_historical_toobit("BTC/USD", "1h", start, end, limit=3)

    def test_live_fetch_paginates_short_pages_until_all_250_closed_candles_are_collected(self):
        interval = INTERVALS["15m"]
        now = 2_000_000_000_000
        cutoff = (now // interval) * interval
        start = cutoff - 250 * interval

        def row(timestamp):
            return [timestamp, "100", "102", "99", "101", "10"]

        def page(params, **kwargs):
            cursor = params["startTime"]
            end = params["endTime"]
            timestamps = list(range(cursor, min(end, cursor + 99 * interval) + 1, interval))
            return FakeResponse([row(timestamp) for timestamp in timestamps])

        with patch("market_data._get_historical_page", side_effect=page) as get:
            result = fetch_toobit("BTC/USD", interval="15m", limit=250, now_ms=now)

        self.assertEqual(len(result), 250)
        self.assertEqual(int(result["time"].iloc[0]), start)
        self.assertEqual(int(result["time"].iloc[-1]), cutoff - interval)
        self.assertEqual(get.call_count, 3)
        self.assertTrue(all(call.args[0]["symbol"] == "BTC-SWAP-USDT"
                            for call in get.call_args_list))
        self.assertEqual([call.args[0]["startTime"] for call in get.call_args_list],
                         [start, start + 100 * interval, start + 200 * interval])

    def test_history_diagnostic_uses_only_approved_perpetual_symbols(self):
        from scripts.diagnose_toobit_history import SYMBOLS
        self.assertEqual(SYMBOLS, {
            "BTC/USD": "BTC-SWAP-USDT",
            "XAU/USD": "XAU-SWAP-USDT",
        })


if __name__ == "__main__":
    unittest.main()
