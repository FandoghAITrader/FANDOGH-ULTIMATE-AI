import re
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
ARCHIVE_WORKFLOWS = (
    ROOT / ".github" / "workflows" / "archive-toobit-history.yml",
    ROOT / ".github" / "workflows" / "archive-toobit-orderbook.yml",
)


class ToobitArchiveConcurrencyTests(unittest.TestCase):
    def test_append_only_collectors_share_a_bounded_non_cancelling_queue(self):
        configurations = []
        for path in ARCHIVE_WORKFLOWS:
            workflow = path.read_text(encoding="utf-8")
            match = re.search(
                r"(?ms)^concurrency:\n(?P<body>(?:^[ \\t]+.*\\n?)*)",
                workflow,
            )
            self.assertIsNotNone(match, f"Missing concurrency configuration: {path.name}")
            body = match.group("body")
            group = re.search(r"(?m)^  group: (.+)$", body)
            self.assertIsNotNone(group, f"Missing concurrency group: {path.name}")
            self.assertRegex(body, r"(?m)^  queue: max$")
            self.assertRegex(body, r"(?m)^  cancel-in-progress: false$")
            configurations.append(group.group(1).strip())

        self.assertEqual(configurations, ["toobit-perpetual-archive-main"] * 2)

    def test_serialized_collectors_keep_bounded_non_force_publish_retries(self):
        for path in ARCHIVE_WORKFLOWS:
            workflow = path.read_text(encoding="utf-8")
            self.assertIn("git rebase origin/main", workflow, path.name)
            self.assertIn("git push origin HEAD:main", workflow, path.name)
            self.assertNotRegex(workflow, r"git\\s+push[^\\n]*--force", path.name)


if __name__ == "__main__":
    unittest.main(verbosity=2)
