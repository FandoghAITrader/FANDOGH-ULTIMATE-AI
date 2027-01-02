import re
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
HISTORY_WORKFLOW = ROOT / ".github/workflows/archive-toobit-history.yml"
ORDERBOOK_WORKFLOW = ROOT / ".github/workflows/archive-toobit-orderbook.yml"


def workflow_text(path):
    return path.read_text(encoding="utf-8")


def concurrency_group(text):
    match = re.search(
        r"(?m)^( *)concurrency:\s*\n\1  group:\s*([^\s#]+)\s*\n\1  queue:\s*(max)\s*\n\1  cancel-in-progress:\s*(true|false)\s*$",
        text,
    )
    if not match:
        raise AssertionError("Missing explicit concurrency group")
    return match.group(2), match.group(3), match.group(4)


class ToobitArchiveConcurrencyTests(unittest.TestCase):
    def test_append_only_collectors_use_independent_non_cancelling_locks(self):
        history_group, history_queue, history_cancel = concurrency_group(
            workflow_text(HISTORY_WORKFLOW)
        )
        orderbook_group, orderbook_queue, orderbook_cancel = concurrency_group(
            workflow_text(ORDERBOOK_WORKFLOW)
        )

        self.assertEqual(history_group, "toobit-perpetual-candle-archive-main")
        self.assertEqual(orderbook_group, "toobit-perpetual-orderbook-archive-main")
        self.assertNotEqual(history_group, orderbook_group)
        self.assertEqual(history_queue, "max")
        self.assertEqual(history_cancel, "false")
        self.assertEqual(orderbook_queue, "max")
        self.assertEqual(orderbook_cancel, "false")

    def test_history_writer_rebases_and_retries_without_force_push(self):
        text = workflow_text(HISTORY_WORKFLOW)
        self.assertIn('for attempt in 1 2 3; do', text)
        self.assertIn("git fetch origin main", text)
        self.assertIn("git rebase origin/main", text)
        self.assertIn("git push origin HEAD:main", text)
        self.assertIn("git rebase --abort", text)
        self.assertNotRegex(text, r"git\s+push[^\n]*--force")

    def test_orderbook_writer_keeps_bounded_non_force_retry(self):
        text = workflow_text(ORDERBOOK_WORKFLOW)
        self.assertIn('for attempt in 1 2 3; do', text)
        self.assertIn("git fetch origin main", text)
        self.assertIn("git rebase origin/main", text)
        self.assertIn("git push origin HEAD:main", text)
        self.assertIn("git rebase --abort", text)
        self.assertNotRegex(text, r"git\s+push[^\n]*--force")

    def test_existing_collection_cadences_and_feed_steps_are_preserved(self):
        history = workflow_text(HISTORY_WORKFLOW)
        orderbook = workflow_text(ORDERBOOK_WORKFLOW)
        self.assertIn('cron: "2-59/5 * * * *"', history)
        self.assertIn("scripts/archive_toobit_history.py", history)
        self.assertIn("scripts/archive_toobit_mark_prices.py", history)
        self.assertIn("scripts/archive_toobit_mark_prices_1m.py", history)
        self.assertIn('cron: "4-59/5 * * * *"', orderbook)
        self.assertIn("scripts/archive_toobit_orderbook.py", orderbook)


if __name__ == "__main__":
    unittest.main()
