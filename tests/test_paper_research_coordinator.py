import unittest
from unittest.mock import Mock

from paper_research_coordinator import PaperResearchCoordinator


class PaperResearchCoordinatorTests(unittest.TestCase):
    def setUp(self):
        self.coordinator = PaperResearchCoordinator()

    def test_combines_paper_edge_and_replay_evidence_read_only(self):
        audit = Mock()
        audit.replay_summary.return_value = {
            "mode": "PAPER_ONLY",
            "replayed_opportunities": 4,
            "outcome_counts": {"TP3": 1, "STOP_LOSS": 1, "AMBIGUOUS": 2},
        }
        records = [
            {"mode": "PAPER_ONLY", "status": "CLOSED"},
            {"mode": "LIVE", "status": "CLOSED"},
            {"mode": "PAPER_ONLY", "status": "OPEN"},
        ]

        result = self.coordinator.evaluate(records, audit)

        self.assertEqual(result["status"], "OK")
        self.assertTrue(result["read_only"])
        self.assertFalse(result["automatic_adaptation"])
        self.assertFalse(result["live_orders"])
        self.assertEqual(result["paper_record_count"], 2)
        self.assertEqual(
            result["rejected_opportunity_replay"]["replayed_opportunities"], 4
        )
        self.assertEqual(result["edge_quality"]["closed_trade_count"], 1)
        audit.replay_summary.assert_called_once_with()

    def test_missing_replay_component_is_degraded_not_fabricated(self):
        result = self.coordinator.evaluate([], None)

        self.assertEqual(result["status"], "DEGRADED")
        self.assertIsNone(result["rejected_opportunity_replay"])
        self.assertEqual(
            result["component_status"]["rejected_opportunity_replay"],
            "UNAVAILABLE",
        )
        self.assertTrue(result["read_only"])

    def test_invalid_replay_mode_is_rejected(self):
        audit = Mock()
        audit.replay_summary.return_value = {
            "mode": "LIVE",
            "replayed_opportunities": 100,
        }

        result = self.coordinator.evaluate([], audit)

        self.assertEqual(result["status"], "DEGRADED")
        self.assertEqual(
            result["rejected_opportunity_replay"]["status"],
            "INVALID_REPLAY_SUMMARY",
        )


if __name__ == "__main__":
    unittest.main(verbosity=2)
