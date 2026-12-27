import unittest
from unittest.mock import Mock, patch

from run_cycle import reconcile_closed_paper_funding


class RunCycleFundingReconciliationTests(unittest.TestCase):
    def test_closed_paper_futures_are_reconciled(self):
        performance = Mock()
        bot = Mock()
        bot.performance = performance
        expected = {"eligible": 2, "updated": 2, "failed": 0}

        with patch(
            "run_cycle.reconcile_closed_futures",
            return_value=expected,
        ) as reconcile:
            result = reconcile_closed_paper_funding(bot)

        self.assertEqual(result, expected)
        reconcile.assert_called_once_with(performance)

    def test_reconciliation_failure_does_not_interrupt_market_cycle(self):
        bot = Mock()
        bot.performance = Mock()

        with patch(
            "run_cycle.reconcile_closed_futures",
            side_effect=RuntimeError("temporary Toobit API failure"),
        ):
            result = reconcile_closed_paper_funding(bot)

        self.assertEqual(
            result,
            {"eligible": 0, "updated": 0, "failed": 1},
        )

    def test_missing_performance_store_is_skipped_safely(self):
        bot = object()

        with patch("run_cycle.reconcile_closed_futures") as reconcile:
            result = reconcile_closed_paper_funding(bot)

        self.assertEqual(
            result,
            {"eligible": 0, "updated": 0, "failed": 0},
        )
        reconcile.assert_not_called()


if __name__ == "__main__":
    unittest.main()
