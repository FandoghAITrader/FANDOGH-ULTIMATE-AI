import re
import unittest
from pathlib import Path


class PaperStateWorkflowConcurrencyTests(unittest.TestCase):
    def test_all_paper_state_writers_share_one_repository_concurrency_group(self):
        root = Path(__file__).resolve().parents[1]
        workflows = root / ".github" / "workflows"
        primary = (workflows / "run.yml").read_text(encoding="utf-8")
        four_hour = (workflows / "four_hour_best_paper_signal.yml").read_text(
            encoding="utf-8"
        )

        def group_name(source):
            match = re.search(
                r"(?m)^concurrency:\\s*\\n\\s+group:\\s*([^\\s#]+)",
                source,
            )
            self.assertIsNotNone(match, "workflow must declare concurrency group")
            return match.group(1)

        self.assertEqual(group_name(primary), group_name(four_hour))
        self.assertIn("cancel-in-progress: false", primary)
        self.assertIn("cancel-in-progress: false", four_hour)

    def test_four_hour_workflow_persists_only_encrypted_state(self):
        root = Path(__file__).resolve().parents[1]
        workflow = (
            root / ".github" / "workflows" / "four_hour_best_paper_signal.yml"
        ).read_text(encoding="utf-8")

        self.assertIn("performance.json.enc", workflow)
        self.assertIn("report_state.json.enc", workflow)
        self.assertIn("opportunities.json.enc", workflow)
        self.assertNotIn("git add performance.json ", workflow)
        self.assertNotIn("git add report_state.json ", workflow)
        self.assertNotIn("git add opportunities.json ", workflow)


if __name__ == "__main__":
    unittest.main()
