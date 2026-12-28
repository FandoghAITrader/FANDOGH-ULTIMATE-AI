import unittest

from orderbook_observation_diagnostics import summarize_orderbook_observations


class OrderBookObservationDiagnosticsTests(unittest.TestCase):
    def test_summarizes_quote_coverage_without_claiming_execution(self):
        trades = [
            {"entry_execution_observation": {
                "entry_quote_status": "OK",
                "entry_quote_side": "ASK",
                "book_age_seconds": 30.0,
                "spread_bps": 1.5,
            }},
            {"entry_execution_observation": {
                "entry_quote_status": "OK",
                "entry_quote_side": "BID",
                "book_age_seconds": 60.0,
                "spread_bps": 2.5,
            }},
            {"entry_execution_observation": {
                "entry_quote_status": "UNAVAILABLE",
                "book_age_seconds": None,
                "spread_bps": None,
            }},
            {"status": "CLOSED"},
        ]
        result = summarize_orderbook_observations(trades)
        self.assertEqual(result["trades_total"], 4)
        self.assertEqual(result["valid_quote_count"], 2)
        self.assertEqual(result["valid_quote_coverage_percent"], 50.0)
        self.assertEqual(result["quote_side_counts"], {"ASK": 1, "BID": 1})
        self.assertEqual(result["book_age_seconds"]["median"], 45.0)
        self.assertEqual(result["spread_bps"]["median"], 2.0)
        self.assertFalse(result["profitability_claim"])
        self.assertEqual(
            result["execution_cost_status"],
            "NOT_ESTIMATED_FROM_COVERAGE_DIAGNOSTICS",
        )

    def test_empty_trades_are_explicit_and_safe(self):
        result = summarize_orderbook_observations([])
        self.assertIsNone(result["valid_quote_coverage_percent"])
        self.assertEqual(result["valid_quote_count"], 0)
        self.assertEqual(result["book_age_seconds"]["count"], 0)

    def test_invalid_numeric_observations_are_excluded(self):
        result = summarize_orderbook_observations([
            {"entry_execution_observation": {
                "entry_quote_status": "OK",
                "book_age_seconds": float("nan"),
                "spread_bps": -1,
            }}
        ])
        self.assertEqual(result["valid_quote_count"], 1)
        self.assertEqual(result["book_age_seconds"]["count"], 0)
        self.assertEqual(result["spread_bps"]["count"], 0)



    def test_summarizes_exit_quote_coverage_separately_from_entry_quotes(self):
        result = summarize_orderbook_observations([
            {
                "entry_execution_observation": {
                    "entry_quote_status": "OK",
                    "entry_quote_side": "ASK",
                    "book_age_seconds": 2.0,
                    "spread_bps": 1.0,
                },
                "exit_execution_observations": [
                    {
                        "level": "TP1",
                        "status": "QUOTE_OBSERVED",
                        "spread_bps": 1.5,
                        "quote_delay_after_candle_close_seconds": 30.0,
                    },
                    {
                        "level": "STOP_LOSS",
                        "status": "UNAVAILABLE",
                        "spread_bps": None,
                        "quote_delay_after_candle_close_seconds": None,
                    },
                ],
            }
        ])
        self.assertEqual(result["valid_quote_count"], 1)
        self.assertEqual(result["exit_quote_observation_count"], 2)
        self.assertEqual(result["valid_exit_quote_count"], 1)
        self.assertEqual(result["valid_exit_quote_coverage_percent"], 50.0)
        self.assertEqual(result["exit_quote_status_counts"], {
            "QUOTE_OBSERVED": 1, "UNAVAILABLE": 1,
        })
        self.assertEqual(result["exit_spread_bps"]["median"], 1.5)
        self.assertEqual(
            result["exit_quote_delay_after_candle_close_seconds"]["median"], 30.0
        )
        self.assertEqual(
            result["exit_observation_scope"],
            "POST_CANDLE_TOP_OF_BOOK_OBSERVATIONS_NOT_FILLS",
        )
        self.assertFalse(result["profitability_claim"])


    def test_reads_real_entry_execution_engine_spread_field(self):
        result = summarize_orderbook_observations([
            {"entry_execution_observation": {
                "entry_quote_status": "OK",
                "entry_quote_side": "ASK",
                "book_age_seconds": 4.0,
                "entry_quote_spread_bps": 2.25,
            }}
        ])
        self.assertEqual(result["valid_quote_count"], 1)
        self.assertEqual(result["spread_bps"]["count"], 1)
        self.assertEqual(result["spread_bps"]["median"], 2.25)

if __name__ == "__main__":
    unittest.main()
