import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
HISTORY_WORKFLOW = ROOT / ".github" / "workflows" / "archive-toobit-history.yml"
ORDERBOOK_WORKFLOW = ROOT / ".github" / "workflows" / "archive-toobit-orderbook.yml"


def text(path):
    return path.read_text(encoding="utf-8")


class ToobitArchiveConcurrencyTests(unittest.TestCase):
    def test_append_only_collectors_have_independent_writer_queues_without_blocking_pr_validation(self):
        history = text(HISTORY_WORKFLOW)
        orderbook = text(ORDERBOOK_WORKFLOW)

        history_header = history.split("\njobs:\n", 1)[0]
        history_validate = history.split("\n  validate:\n", 1)[1].split("\n  archive:\n", 1)[0]
        history_writer = history.split("\n  archive:\n", 1)[1]
        orderbook_header = orderbook.split("\njobs:\n", 1)[0]

        self.assertNotIn("concurrency:", history_header)
        self.assertNotIn("concurrency:", history_validate)
        self.assertIn("concurrency:", history_writer)
        self.assertIn("group: toobit-perpetual-candle-archive-main", history_writer)
        self.assertNotEqual("toobit-perpetual-candle-archive-main", "toobit-perpetual-orderbook-archive-main")
        self.assertIn("queue: max", history_writer)
        self.assertIn("cancel-in-progress: false", history_writer)

        self.assertIn("concurrency:", orderbook_header)
        self.assertIn("group: toobit-perpetual-orderbook-archive-main", orderbook_header)
        self.assertIn("queue: max", orderbook_header)
        self.assertIn("cancel-in-progress: false", orderbook_header)

    def test_serialized_collectors_keep_bounded_non_force_publish_retries(self):
        for path in (HISTORY_WORKFLOW, ORDERBOOK_WORKFLOW):
            workflow = text(path)
            self.assertIn("git rebase origin/main", workflow, path.name)
            self.assertIn("git push origin HEAD:main", workflow, path.name)
            self.assertNotIn("--force", workflow, path.name)


if __name__ == "__main__":
    unittest.main(verbosity=2)
