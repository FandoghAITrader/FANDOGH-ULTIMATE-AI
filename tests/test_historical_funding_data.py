import csv
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

from market_data import (
    fetch_historical_funding_rates,
    fetch_historical_mark_prices,
    load_archived_mark_price_history,
)


class FakeResponse:
    def __init__(self, payload):
        self.payload = payload

    def raise_for_status(self):
        return None

    def json(self):
        return self.payload


class HistoricalFundingDataTests(unittest.TestCase):
    def setUp(self):
        self.start = 1_800_000_000_000
        self.end = self.start + 10 * 3_600_000

    def test_funding_history_uses_id_cursor_and_keeps_special_dividends(self):
        first = FakeResponse([
            {"id": "105", "symbol": "XAU-SWAP-USDT", "settleTime": str(self.start + 8 * 3_600_000), "settleRate": "0.0002", "period": "8H", "fundingType": 0},
            {"id": "104", "symbol": "XAU-SWAP-USDT", "settleTime": str(self.start + 4 * 3_600_000), "settleRate": "-0.0001", "period": "8H", "fundingType": 1},
        ])
        second = FakeResponse([
            {"id": "103", "symbol": "XAU-SWAP-USDT", "settleTime": str(self.start - 3_600_000), "settleRate": "0.0001", "period": "8H", "fundingType": 0},
        ])
        with patch("market_data._get_historical_page", side_effect=[first, second]) as get:
            result = fetch_historical_funding_rates("XAU/USD", self.start, self.end, limit=2)

        self.assertEqual(len(result["records"]), 2)
        self.assertEqual(result["records"][1]["funding_type"], 0)
        self.assertEqual(result["records"][0]["funding_type"], 1)
        self.assertTrue(result["pagination_complete"])
        self.assertEqual(get.call_args_list[1].args[0]["fromId"], 104)
        self.assertEqual(result["records"][0]["source"], "TOOBIT_HISTORY_FUNDING_RATE")

    def test_empty_funding_history_does_not_claim_window_complete(self):
        with patch("market_data._get_historical_page", return_value=FakeResponse([])):
            result = fetch_historical_funding_rates(
                "XAU/USD", self.start, self.end
            )
        self.assertEqual(result["records"], [])
        self.assertFalse(result["pagination_complete"])

    def test_mark_price_history_requires_open_for_settlement_proxy(self):
        payload = {"data": [{
            "symbol": "XAU-SWAP-USDT",
            "time": self.start,
            "close": "2024.5",
        }]}
        with patch(
            "market_data._get_historical_page",
            return_value=FakeResponse(payload),
        ):
            with self.assertRaises(ValueError):
                fetch_historical_mark_prices(
                    "XAU/USD", self.start, self.end, interval="1m"
                )

    def test_mark_price_history_accepts_one_minute_settlement_interval(self):
        payload = {"data": [{
            "symbol": "XAU-SWAP-USDT",
            "time": self.start,
            "open": "2025.4",
            "close": "2025.5",
        }]}
        with patch(
            "market_data._get_historical_page",
            side_effect=[FakeResponse(payload), FakeResponse({"data": []})],
        ) as get:
            result = fetch_historical_mark_prices(
                "XAU/USD", self.start, self.end, interval="1m"
            )
        self.assertEqual(result["interval"], "1m")
        self.assertEqual(result["candles"][0]["time"], self.start)
        self.assertEqual(result["candles"][0]["open"], 2025.4)
        self.assertEqual(get.call_args_list[0].args[0]["interval"], "1m")

    def test_archived_mark_price_history_loads_only_exact_perpetual_partition(self):
        day = datetime.fromtimestamp(
            self.start / 1000, timezone.utc
        ).strftime("%Y-%m-%d")
        with tempfile.TemporaryDirectory() as directory:
            archive = (
                Path(directory) / "BTC_USDT_PERPETUAL" / "15m" / f"{day}.csv"
            )
            archive.parent.mkdir(parents=True)
            with archive.open("w", newline="", encoding="utf-8") as handle:
                writer = csv.DictWriter(
                    handle, fieldnames=("time", "open", "high", "low", "close")
                )
                writer.writeheader()
                writer.writerow({
                    "time": self.start, "open": "50000", "high": "50100",
                    "low": "49900", "close": "50050",
                })
            result = load_archived_mark_price_history(
                "BTC/USD", self.start, self.end, root=directory
            )
        self.assertEqual(result["symbol"], "BTC-SWAP-USDT")
        self.assertEqual(result["interval"], "15m")
        self.assertEqual(len(result["candles"]), 1)
        self.assertEqual(result["candles"][0]["interval"], "15m")
        self.assertEqual(result["candles"][0]["open"], 50000.0)
        self.assertEqual(result["source"], "TOOBIT_PERPETUAL_MARK_PRICE_ARCHIVE")

    def test_archived_mark_price_history_rejects_spot_market_alias(self):
        with self.assertRaises(ValueError):
            load_archived_mark_price_history(
                "BTC/USDT", self.start, self.end, root="missing"
            )

    def test_stale_latest_settlement_does_not_cover_requested_end(self):
        stale_rows = [
            {
                "id": "105", "symbol": "XAU-SWAP-USDT",
                "settleTime": str(self.start), "settleRate": "0.0002",
                "period": "8H", "fundingType": 0,
            },
            {
                "id": "104", "symbol": "XAU-SWAP-USDT",
                "settleTime": str(self.start - 4 * 3_600_000),
                "settleRate": "0.0001", "period": "8H", "fundingType": 0,
            },
        ]
        with patch(
            "market_data._get_historical_page",
            return_value=FakeResponse(stale_rows),
        ):
            result = fetch_historical_funding_rates(
                "XAU/USD", self.start, self.start + 24 * 3_600_000
            )
        self.assertTrue(result["reached_start"])
        self.assertFalse(result["end_coverage_complete"])
        self.assertFalse(result["pagination_complete"])

    def test_btc_perpetual_requests_funding_history_for_contract_symbol(self):
        with patch(
            "market_data._get_historical_page",
            return_value=FakeResponse([]),
        ) as get:
            result = fetch_historical_funding_rates(
                "BTC/USD", self.start, self.end
            )
        self.assertEqual(result["symbol"], "BTC-SWAP-USDT")
        self.assertEqual(result["source"], "TOOBIT_PUBLIC_HISTORICAL_FUNDING_RATE")
        get.assert_called_once()
        self.assertEqual(
            get.call_args.args[0]["symbol"], "BTC-SWAP-USDT"
        )

    def test_mark_price_history_normalizes_and_sorts_rows(self):
        payload = {"data": [
            {"symbol": "XAU-SWAP-USDT", "time": self.start + 3_600_000, "open": "2025.4", "close": "2025.5"},
            {"symbol": "XAU-SWAP-USDT", "time": self.start, "open": "2024.4", "close": "2024.5"},
        ]}
        with patch("market_data._get_historical_page", side_effect=[FakeResponse(payload), FakeResponse({"data": []})]):
            result = fetch_historical_mark_prices("XAU/USD", self.start, self.end)
        self.assertEqual([row["time"] for row in result["candles"]], [self.start, self.start + 3_600_000])
        self.assertEqual(result["candles"][0]["open"], 2024.4)
        self.assertEqual(result["candles"][0]["close"], 2024.5)
        self.assertEqual(result["source"], "TOOBIT_HISTORICAL_MARK_PRICE_KLINES")

    def test_mark_price_history_continues_after_an_empty_older_page(self):
        minute = 60_000
        later_page = FakeResponse({"data": [
            {"symbol": "BTC-SWAP-USDT", "time": self.start + 2 * minute,
             "open": "50002", "close": "50003"},
            {"symbol": "BTC-SWAP-USDT", "time": self.start + 3 * minute,
             "open": "50003", "close": "50004"},
        ]})
        with patch(
            "market_data._get_historical_page",
            side_effect=[FakeResponse({"data": []}), later_page],
        ) as get:
            result = fetch_historical_mark_prices(
                "BTC/USD", self.start, self.start + 3 * minute,
                interval="1m", limit=2,
            )

        self.assertEqual(
            [row["time"] for row in result["candles"]],
            [self.start + 2 * minute, self.start + 3 * minute],
        )
        self.assertEqual(result["empty_page_count"], 1)
        self.assertEqual(
            result["empty_page_ranges"],
            [{"start_time": self.start, "end_time": self.start + minute}],
        )
        self.assertEqual(
            get.call_args_list[1].args[0]["from"],
            self.start + 2 * minute,
        )

    def test_mark_price_history_paginates_before_the_2000_candle_cap(self):
        minute = 60_000
        first_page = FakeResponse({"data": [
            {"symbol": "BTC-SWAP-USDT", "time": self.start,
             "open": "50000", "close": "50001"},
            {"symbol": "BTC-SWAP-USDT", "time": self.start + minute,
             "open": "50001", "close": "50002"},
        ]})
        second_page = FakeResponse({"data": [
            {"symbol": "BTC-SWAP-USDT", "time": self.start + 2 * minute,
             "open": "50002", "close": "50003"},
        ]})
        with patch(
            "market_data._get_historical_page",
            side_effect=[first_page, second_page],
        ) as get:
            result = fetch_historical_mark_prices(
                "BTC/USD", self.start, self.start + 2 * minute,
                interval="1m", limit=2,
            )

        self.assertEqual(
            [row["time"] for row in result["candles"]],
            [self.start, self.start + minute, self.start + 2 * minute],
        )
        self.assertEqual(len(get.call_args_list), 2)
        first_params = get.call_args_list[0].args[0]
        second_params = get.call_args_list[1].args[0]
        self.assertEqual(first_params["from"], self.start)
        self.assertEqual(first_params["to"], self.start + minute)
        self.assertEqual(second_params["from"], self.start + 2 * minute)
        self.assertEqual(second_params["to"], self.start + 2 * minute)

    def test_invalid_funding_record_is_rejected(self):
        response = FakeResponse([{
            "id": "5", "symbol": "WRONG", "settleTime": str(self.start),
            "settleRate": "0.001", "period": "8H", "fundingType": 0,
        }])
        with patch("market_data._get_historical_page", return_value=response):
            with self.assertRaises(ValueError):
                fetch_historical_funding_rates("XAU/USD", self.start, self.end)

    def test_archived_one_minute_mark_price_history_loads_exact_perpetual_partition(self):
        day = datetime.fromtimestamp(
            self.start / 1000, timezone.utc
        ).strftime("%Y-%m-%d")
        with tempfile.TemporaryDirectory() as directory:
            archive = (
                Path(directory) / "BTC_USDT_PERPETUAL" / "1m" / f"{day}.csv"
            )
            archive.parent.mkdir(parents=True)
            with archive.open("w", newline="", encoding="utf-8") as handle:
                writer = csv.DictWriter(
                    handle, fieldnames=("time", "open", "high", "low", "close")
                )
                writer.writeheader()
                writer.writerow({
                    "time": self.start, "open": "50000", "high": "50100",
                    "low": "49900", "close": "50050",
                })
            result = load_archived_mark_price_history(
                "BTC/USD", self.start, self.end, root=directory, interval="1m"
            )
        self.assertEqual(result["symbol"], "BTC-SWAP-USDT")
        self.assertEqual(result["interval"], "1m")
        self.assertEqual(len(result["candles"]), 1)
        self.assertEqual(result["candles"][0]["interval"], "1m")
        self.assertEqual(result["candles"][0]["open"], 50000.0)


if __name__ == "__main__":
    unittest.main()
