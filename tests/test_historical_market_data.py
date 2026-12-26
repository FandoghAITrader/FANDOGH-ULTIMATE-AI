import unittest
from unittest.mock import patch

from market_data import fetch_historical_toobit


class FakeResponse:
    def __init__(self, payload):
        self.payload = payload

    def raise_for_status(self):
        return None

    def json(self):
        return self.payload


class HistoricalMarketDataTests(unittest.TestCase):
    def setUp(self):
        self.start = 1_700_000_000_000
        self.hour = 3_600_000
        self.end = self.start + 3 * self.hour

    @staticmethod
    def row(timestamp, open_price=100.0, high=102.0, low=99.0, close=101.0):
        return [
            timestamp,
            str(open_price),
            str(high),
            str(low),
            str(close),
            "10.0",
        ]

    def test_paginates_using_start_time_and_deduplicates(self):
        first = FakeResponse([
            self.row(self.start),
            self.row(self.start + self.hour),
        ])
        second = FakeResponse([
            self.row(self.start + 2 * self.hour),
        ])

        with patch("market_data.SESSION.get", side_effect=[first, second]) as get:
            result = fetch_historical_toobit(
                "BTC/USD", "1h", self.start, self.end, limit=2
            )

        self.assertEqual(len(result), 3)
        self.assertEqual(
            result["time"].tolist(),
            [
                self.start,
                self.start + self.hour,
                self.start + 2 * self.hour,
            ],
        )
        self.assertEqual(get.call_count, 2)
        self.assertEqual(get.call_args_list[0].kwargs["params"]["startTime"], self.start)
        self.assertEqual(
            get.call_args_list[1].kwargs["params"]["startTime"],
            self.start + 2 * self.hour,
        )
        self.assertEqual(
            get.call_args_list[0].kwargs["params"]["endTime"],
            self.end,
        )

    def test_drops_candle_that_was_not_closed_by_end_cutoff(self):
        cutoff = self.start + 2 * self.hour + 30 * 60_000
        response = FakeResponse([
            self.row(self.start),
            self.row(self.start + self.hour),
            self.row(self.start + 2 * self.hour),
        ])
        with patch("market_data.SESSION.get", return_value=response):
            result = fetch_historical_toobit(
                "BTC/USD", "1h", self.start, cutoff, limit=100
            )
        self.assertEqual(len(result), 2)
        self.assertTrue(
            (result["time"] + self.hour <= cutoff).all()
        )

    def test_invalid_time_range_is_rejected_before_network(self):
        with patch("market_data.SESSION.get") as get:
            with self.assertRaises(ValueError):
                fetch_historical_toobit(
                    "BTC/USD", "1h", self.end, self.start
                )
        get.assert_not_called()


if __name__ == "__main__":
    unittest.main()
