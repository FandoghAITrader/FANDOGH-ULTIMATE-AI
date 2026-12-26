import unittest

from opportunity_report import build_report


class OpportunityReportTests(unittest.TestCase):
    def test_summarizes_unique_opportunities_and_lifecycle_events(self):
        records = [
            {
                "market": "BTC/USD",
                "timeframe": "4h",
                "direction": "LONG",
                "latest_status": "REJECTED_ENTRY_CONFIRMATION",
                "latest_reason": "5m trigger not confirmed",
                "updated_at": "2026-12-26T21:00:00+00:00",
                "events": [
                    {"status": "ANALYTICAL_SETUP", "occurrences": 3},
                    {"status": "REJECTED_ENTRY_CONFIRMATION", "occurrences": 2},
                ],
            },
            {
                "market": "XAU/USD",
                "timeframe": "1h",
                "direction": "LONG",
                "latest_status": "REJECTED_DECISION",
                "latest_reason": "Market structure is ranging",
                "updated_at": "2026-12-26T22:00:00+00:00",
                "events": [
                    {"status": "ANALYTICAL_SETUP", "occurrences": 1},
                    {"status": "REJECTED_DECISION", "occurrences": 1},
                ],
            },
        ]

        report = build_report(records, generated_at="fixed")
        summary = report["summary"]
        self.assertEqual(summary["unique_opportunities"], 2)
        self.assertEqual(summary["lifecycle_events"], 4)
        self.assertEqual(summary["collapsed_observations"], 7)
        self.assertEqual(summary["markets"], {"BTC/USD": 1, "XAU/USD": 1})
        self.assertEqual(summary["timeframes"], {"1h": 1, "4h": 1})
        self.assertEqual(
            summary["market_timeframe_breakdown"],
            {
                "BTC/USD": {"4h": {"REJECTED_ENTRY_CONFIRMATION": 1}},
                "XAU/USD": {"1h": {"REJECTED_DECISION": 1}},
            },
        )
        self.assertEqual(
            summary["market_timeframe_top_reasons"],
            {
                "BTC/USD": {
                    "4h": [{"reason": "5m trigger not confirmed", "count": 1}]
                },
                "XAU/USD": {
                    "1h": [{"reason": "Market structure is ranging", "count": 1}]
                },
            },
        )
        self.assertEqual(
            report["most_recent_opportunities"][0]["timeframe"], "1h"
        )
        self.assertEqual(summary["directions"], {"LONG": 2})
        self.assertEqual(
            summary["latest_statuses"],
            {"REJECTED_DECISION": 1, "REJECTED_ENTRY_CONFIRMATION": 1},
        )
        self.assertEqual(report["most_recent_opportunities"][0]["market"], "XAU/USD")

    def test_empty_audit_is_a_valid_empty_report(self):
        report = build_report([], generated_at="fixed")
        self.assertEqual(report["summary"]["unique_opportunities"], 0)
        self.assertEqual(report["summary"]["lifecycle_events"], 0)
        self.assertEqual(report["most_recent_opportunities"], [])

    def test_ignores_malformed_records_and_events(self):
        report = build_report(
            [None, {"market": "BTC/USD", "events": "bad"}],
            generated_at="fixed",
        )
        self.assertEqual(report["summary"]["unique_opportunities"], 1)
        self.assertEqual(report["summary"]["latest_statuses"], {"UNKNOWN": 1})
        self.assertEqual(report["summary"]["timeframes"], {"UNKNOWN": 1})

    def test_malformed_occurrence_values_fall_back_safely(self):
        report = build_report(
            [{
                "market": "BTC/USD",
                "direction": "LONG",
                "events": [
                    {"status": "ANALYTICAL_SETUP", "occurrences": "not-a-number"},
                    {"status": "REJECTED_DECISION", "occurrences": -4},
                    {"status": "COOLDOWN", "occurrences": True},
                ],
            }],
            generated_at="fixed",
        )
        self.assertEqual(report["summary"]["lifecycle_events"], 3)
        self.assertEqual(report["summary"]["collapsed_observations"], 3)


if __name__ == "__main__":
    unittest.main()
