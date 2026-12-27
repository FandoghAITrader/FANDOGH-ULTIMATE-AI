import unittest
from unittest.mock import Mock

from run_cycle import log_portfolio_risk_snapshot, register_approved_candidates


class RegisterApprovedCandidatesTests(unittest.TestCase):

    def setUp(self):
        self.bot = Mock()
        self.bot.MARKETS = ["BTC/USD", "XAU/USD"]
        self.bot.register_and_send.side_effect = [11, 12]

    def test_both_market_candidates_are_registered(self):
        candidates = [
            {"market": "BTC/USD", "signal": "LONG", "quality_score": 86},
            {"market": "XAU/USD", "signal": "SHORT", "quality_score": 81},
        ]

        result = register_approved_candidates(self.bot, candidates)

        self.assertEqual(result, [11, 12])
        self.assertEqual(self.bot.register_and_send.call_count, 2)
        self.assertEqual(
            [call.args[0]["market"] for call in self.bot.register_and_send.call_args_list],
            ["BTC/USD", "XAU/USD"],
        )

    def test_duplicate_candidate_does_not_stop_other_market(self):
        self.bot.register_and_send.side_effect = [None, 12]
        candidates = [
            {"market": "BTC/USD", "signal": "LONG", "quality_score": 86},
            {"market": "XAU/USD", "signal": "SHORT", "quality_score": 81},
        ]

        result = register_approved_candidates(self.bot, candidates)

        self.assertEqual(result, [12])
        self.assertEqual(self.bot.register_and_send.call_count, 2)

    def test_invalid_candidate_is_skipped(self):
        candidates = [
            {"market": "ETH/USD", "signal": "LONG", "quality_score": 90},
            {"market": "BTC/USD", "signal": "BUY", "quality_score": 90},
            {"market": "BTC/USD", "signal": "LONG", "quality_score": 86},
        ]

        result = register_approved_candidates(self.bot, candidates)

        self.assertEqual(result, [11])
        self.bot.register_and_send.assert_called_once_with(candidates[2])

    def test_empty_candidates_register_nothing(self):
        self.assertEqual(register_approved_candidates(self.bot, []), [])
        self.bot.register_and_send.assert_not_called()



class PortfolioRiskTelemetryTests(unittest.TestCase):

    def test_snapshot_is_requested_even_when_no_budget_is_available(self):
        bot = Mock()
        bot.portfolio_risk_budget.return_value = None

        result = log_portfolio_risk_snapshot(bot)

        self.assertIsNone(result)
        bot.portfolio_risk_budget.assert_called_once_with()

    def test_snapshot_reports_available_budget_without_mutating_positions(self):
        bot = Mock()
        expected = {
            "active_reserved": 12.0,
            "aggregate_cap": 20.0,
            "available": 8.0,
            "active_positions": [{"id": 7, "status": "OPEN"}],
        }
        bot.portfolio_risk_budget.return_value = expected

        result = log_portfolio_risk_snapshot(bot)

        self.assertIs(result, expected)
        bot.portfolio_risk_budget.assert_called_once_with()

    def test_missing_risk_reader_fails_closed(self):
        bot = object()

        self.assertIsNone(log_portfolio_risk_snapshot(bot))


if __name__ == "__main__":
    unittest.main(verbosity=2)
