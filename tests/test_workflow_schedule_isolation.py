import re
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


class WorkflowScheduleIsolationTests(unittest.TestCase):
    def read_workflow(self, name):
        return (ROOT / ".github" / "workflows" / name).read_text(encoding="utf-8")

    def test_candle_archive_writer_lock_does_not_block_pr_validation(self):
        workflow = self.read_workflow("archive-toobit-history.yml")
        header = workflow.split("\njobs:\n", 1)[0]
        validate = workflow.split("\n  validate:\n", 1)[1].split("\n  archive:\n", 1)[0]
        archive = workflow.split("\n  archive:\n", 1)[1]

        self.assertNotRegex(header, r"(?m)^concurrency:")
        self.assertNotIn("concurrency:", validate)
        self.assertIn("group: toobit-perpetual-archive-main", archive)
        self.assertIn("queue: max", archive)
        self.assertIn("needs: validate", archive)
        self.assertIn("if: github.event_name != 'pull_request'", archive)

    def test_critical_five_minute_schedules_are_offset_from_minute_zero(self):
        schedules = {
            "archive-toobit-history.yml": "2-59/5 * * * *",
            "paper_watchdog.yml": "5-59/5 * * * *",
            "run.yml": "3-59/5 * * * *",
            "archive-toobit-orderbook.yml": "1-59/5 * * * *",
            "execution-watchdog.yml": "4-59/5 * * * *",
        }
        self.assertEqual(len({value.split()[0] for value in schedules.values()}), len(schedules))
        for filename, expected in schedules.items():
            with self.subTest(workflow=filename):
                workflow = self.read_workflow(filename)
                match = re.search(r'(?m)^\s*- cron: "([^"]+)"', workflow)
                self.assertIsNotNone(match)
                self.assertEqual(match.group(1), expected)
                self.assertNotEqual(match.group(1).split()[0], "*/5")


if __name__ == "__main__":
    unittest.main()
