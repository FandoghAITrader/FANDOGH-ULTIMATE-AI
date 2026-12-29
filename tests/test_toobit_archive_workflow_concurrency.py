import re
import unittest
from pathlib import Path


class ToobitArchiveWorkflowConcurrencyTests(unittest.TestCase):
    def test_archive_publishers_share_one_non_cancelling_concurrency_group(self):
        root = Path(__file__).resolve().parents[1] / ".github" / "workflows"
        names = (
            "archive-toobit-history.yml",
            "archive-toobit-orderbook.yml",
        )
        sources = [(root / name).read_text(encoding="utf-8") for name in names]

        def group_name(source):
            match = re.search(
                r"(?m)^concurrency:\\s*\\n\\s+group:\\s*([^\\s#]+)",
                source,
            )
            self.assertIsNotNone(match, "archive publisher must declare concurrency")
            return match.group(1)

        self.assertEqual(group_name(sources[0]), group_name(sources[1]))
        self.assertEqual(group_name(sources[0]), "toobit-archive-main")
        for source in sources:
            self.assertIn("cancel-in-progress: false", source)
            self.assertIn("permissions:", source)
            self.assertIn("contents: write", source)


if __name__ == "__main__":
    unittest.main()
