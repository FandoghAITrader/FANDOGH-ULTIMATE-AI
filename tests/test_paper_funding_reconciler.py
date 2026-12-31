import copy
import unittest
from datetime import datetime, timezone
from unittest.mock import patch

from paper_funding_reconciler import reconcile_closed_futures


class FakePerformance:
    def __init__(self, records):
        self.records = copy.deepcopy(records)
        self.updates = []

    def records_snapshot(self):
        return copy.deepcopy(self.records)

    def update_funding_reconciliation(self, signal_id, result):
        self.updates.append((signal_id, copy.deepcopy(result)))
        return True


def make_trade():
    entry = 1_800_000_000_000
    hour = 3_600_000
    return {
        "id": 11,
        "market": "BTC/USD",
        "mode": "PAPER_ONLY",
        "status": "CLOSED",
        "direction": "LONG",
        "entry": 100.0,
        "stop_loss": 95.0,
        "take_profits": [105.0, 110.0, 115.0],
        "highest_target_hit": 2,
        "evaluation_status": "STOP_LOSS_TOUCHED",
        "exit_price": 95.0,
        "position_size": {
            "quantity": 2000.0,
            "quantity_unit": "CONTRACTS",
            "underlying_quantity": 2.0,
            "contract_multiplier": 0.001,
            "symbol": "BTC-SWAP-USDT",
            "instrument_type": "USDT_PERPETUAL",
            "estimated_stop_loss": 10.0,
        },
        "cost_model": {
            "fee_rate": 0.001,
            "slippage_bps": 0.0,
            "source": "TEST",
        },
        "funding_timing_version": 1,
        "entry_candle_time": entry,
        "exit_candle_time": entry + 4 * hour,
        "candle_interval_ms": hour,
        "target_hit_candle_times": [
            entry + hour,
            entry + 2 * hour,
            None,
        ],
        "created_at": "2027-01-15T00:00:00+00:00",
        "closed_at": "2027-01-15T04:00:00+00:00",
        "funding_status": "PENDING",
        "funding_included": False,
        "funding_checked_at": None,
    }


class PaperFundingReconcilerTests(unittest.TestCase):
    def setUp(self):
        self.trade = make_trade()
        self.settle_time = self.trade["entry_candle_time"] + 3 * 3_600_000

    @patch("paper_funding_reconciler.fetch_historical_mark_prices")
    @patch("paper_funding_reconciler.fetch_historical_funding_rates")
    def test_closed_perpetual_trade_funding_is_applied_to_net_pnl(
        self, fetch_funding, fetch_marks
    ):
        fetch_funding.return_value = {
            "records": [{
                "id": 7,
                "settle_time": self.settle_time,
                "settle_rate": 0.001,
                "funding_type": 0,
            }],
            "pagination_complete": True,
            "source": "TEST_SETTLED_FUNDING",
        }
        fetch_marks.return_value = {
            "candles": [{"time": self.settle_time, "open": 2500.0}],
            "source": "TEST_MARK_PRICE",
        }
        performance = FakePerformance([self.trade])

        result = reconcile_closed_futures(
            performance,
            now_ms=self.trade["exit_candle_time"] + 10_000_000,
        )

        self.assertEqual(result["eligible"], 1)
        self.assertEqual(result["updated"], 1)
        signal_id, saved = performance.updates[0]
        self.assertEqual(signal_id, self.trade["id"])
        self.assertTrue(saved["funding_included"])
        self.assertAlmostEqual(saved["funding_pnl"], -5.0 / 3.0)
        self.assertEqual(saved["funding_history_source"], "TEST_SETTLED_FUNDING")
        self.assertEqual(saved["funding_mark_source"], "TEST_MARK_PRICE")
        self.assertTrue(saved["funding_base_costs_available"])
        self.assertAlmostEqual(
            saved["net_pnl_after_funding"],
            saved["net_pnl"],
        )
        self.assertTrue(saved["costs"]["funding_included"])
        self.assertAlmostEqual(
            saved["costs"]["net_pnl"], saved["net_pnl_after_funding"]
        )
        self.assertIn("fees", saved["costs"])
        self.assertIn("slippage_cost", saved["costs"])
        self.assertEqual(
            saved["costs"]["funding_source"],
            "TOOBIT_HISTORICAL_SETTLEMENTS_AND_EXACT_BOUNDARY_MARK_OPEN_PROXY",
        )

    @patch("paper_funding_reconciler.fetch_historical_mark_prices")
    @patch("paper_funding_reconciler.fetch_historical_funding_rates")
    def test_funding_only_result_is_not_published_as_net_costs(
        self, fetch_funding, fetch_marks
    ):
        trade = copy.deepcopy(self.trade)
        trade.pop("cost_model")
        fetch_funding.return_value = {
            "records": [{
                "id": 7, "settle_time": self.settle_time,
                "settle_rate": 0.001, "funding_type": 0,
            }],
            "pagination_complete": True,
            "source": "TEST_SETTLED_FUNDING",
        }
        fetch_marks.return_value = {
            "candles": [{"time": self.settle_time, "open": 2500.0}],
            "source": "TEST_MARK_PRICE",
        }
        performance = FakePerformance([trade])
        reconcile_closed_futures(
            performance, now_ms=trade["exit_candle_time"] + 10_000_000
        )
        saved = performance.updates[0][1]
        self.assertTrue(saved["funding_included"])
        self.assertFalse(saved["funding_base_costs_available"])
        self.assertIsNone(saved["net_pnl_after_funding"])
        self.assertIsNone(saved["costs"])

    @patch("paper_funding_reconciler.fetch_historical_mark_prices")
    @patch("paper_funding_reconciler.fetch_historical_funding_rates")
    def test_incomplete_funding_history_withholds_funding(
        self, fetch_funding, fetch_marks
    ):
        fetch_funding.return_value = {
            "records": [],
            "pagination_complete": False,
            "source": "TEST_INCOMPLETE",
        }
        fetch_marks.return_value = {
            "candles": [],
            "source": "TEST_MARK",
        }
        performance = FakePerformance([self.trade])

        result = reconcile_closed_futures(
            performance,
            now_ms=self.trade["exit_candle_time"] + 10_000_000,
        )

        self.assertEqual(result["updated"], 1)
        saved = performance.updates[0][1]
        self.assertFalse(saved["funding_included"])
        self.assertIsNone(saved["funding_pnl"])
        self.assertEqual(saved["funding_status"], "FUNDING_HISTORY_INCOMPLETE")
        self.assertIsNone(saved["net_pnl_after_funding"])

    @patch("paper_funding_reconciler.fetch_historical_mark_prices")
    @patch("paper_funding_reconciler.fetch_historical_funding_rates")
    def test_missing_settlement_mark_price_fails_closed(
        self, fetch_funding, fetch_marks
    ):
        fetch_funding.return_value = {
            "records": [{
                "id": 7,
                "settle_time": self.settle_time,
                "settle_rate": 0.001,
                "funding_type": 0,
            }],
            "pagination_complete": True,
            "source": "TEST_FUNDING",
        }
        fetch_marks.return_value = {
            "candles": [],
            "source": "TEST_MARK",
        }
        performance = FakePerformance([self.trade])

        reconcile_closed_futures(
            performance,
            now_ms=self.trade["exit_candle_time"] + 10_000_000,
        )

        saved = performance.updates[0][1]
        self.assertFalse(saved["funding_included"])
        self.assertEqual(saved["funding_status"], "SETTLEMENT_MARK_PRICE_MISSING")

    @patch("paper_funding_reconciler.fetch_historical_mark_prices")
    @patch("paper_funding_reconciler.fetch_historical_funding_rates")
    def test_recently_checked_trade_is_not_refetched(
        self, fetch_funding, fetch_marks
    ):
        trade = copy.deepcopy(self.trade)
        now_ms = self.trade["exit_candle_time"] + 60_000
        trade["funding_checked_at"] = datetime.fromtimestamp(
            now_ms / 1000, timezone.utc
        ).isoformat()
        performance = FakePerformance([trade])

        result = reconcile_closed_futures(
            performance,
            now_ms=now_ms,
        )

        self.assertEqual(result["eligible"], 0)
        fetch_funding.assert_not_called()
        fetch_marks.assert_not_called()

    @patch("paper_funding_reconciler.fetch_historical_mark_prices")
    @patch("paper_funding_reconciler.fetch_historical_funding_rates")
    def test_legacy_btc_spot_or_unknown_instrument_is_never_funded_as_perpetual(
        self, fetch_funding, fetch_marks
    ):
        trade = copy.deepcopy(self.trade)
        trade["position_size"].pop("instrument_type")
        performance = FakePerformance([trade])

        result = reconcile_closed_futures(
            performance,
            now_ms=self.trade["exit_candle_time"] + 10_000_000,
        )

        self.assertEqual(result["failed"], 1)
        self.assertEqual(
            performance.updates[0][1]["funding_status"],
            "FUTURES_INSTRUMENT_TYPE_UNVERIFIED",
        )
        fetch_funding.assert_not_called()
        fetch_marks.assert_not_called()

    @patch("paper_funding_reconciler.fetch_historical_mark_prices")
    @patch("paper_funding_reconciler.fetch_historical_funding_rates")
    def test_legacy_trade_without_timing_metadata_is_not_guessed(
        self, fetch_funding, fetch_marks
    ):
        trade = copy.deepcopy(self.trade)
        trade.pop("funding_timing_version")
        performance = FakePerformance([trade])

        result = reconcile_closed_futures(
            performance,
            now_ms=self.trade["exit_candle_time"] + 10_000_000,
        )

        self.assertEqual(result["failed"], 1)
        self.assertEqual(
            performance.updates[0][1]["funding_status"],
            "FUNDING_TIMING_METADATA_UNAVAILABLE",
        )
        fetch_funding.assert_not_called()
        fetch_marks.assert_not_called()


if __name__ == "__main__":
    unittest.main()
