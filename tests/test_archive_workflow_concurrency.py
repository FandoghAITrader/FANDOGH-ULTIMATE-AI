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
            lines = path.read_text(encoding="utf-8").splitlines()
            index = lines.index("concurrency:")
            body = lines[index + 1:index + 5]
            group_lines = [line for line in body if line.startswith("  group: ")]
            self.assertEqual(len(group_lines), 1, path.name)
            self.assertIn("  queue: max", body, path.name)
            self.assertIn("  cancel-in-progress: false", body, path.name)
            configurations.append(group_lines[0].split(":", 1)[1].strip())

        self.assertEqual(configurations, ["toobit-perpetual-archive-main"] * 2)

    def test_serialized_collectors_keep_bounded_non_force_publish_retries(self):
        for path in ARCHIVE_WORKFLOWS:
            workflow = path.read_text(encoding="utf-8")
            self.assertIn("git rebase origin/main", workflow, path.name)
            self.assertIn("git push origin HEAD:main", workflow, path.name)
            self.assertNotIn("--force", workflow, path.name)


if __name__ == "__main__":
    unittest.main(verbosity=2)
