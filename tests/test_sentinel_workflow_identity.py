import importlib.util
import unittest
from datetime import datetime, timezone
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / ".github" / "scripts" / "sentinel_report.py"
SPEC = importlib.util.spec_from_file_location("fandogh_sentinel_report", SCRIPT)
SENTINEL = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(SENTINEL)


class SentinelWorkflowIdentityTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2027, 1, 1, 12, 0, tzinfo=timezone.utc)

    def test_orderbook_schedule_uses_workflow_path_not_display_name(self):
        run = {
            "name": "Unexpected display name",
            "path": ".github/workflows/archive-toobit-orderbook.yml@refs/heads/main",
            "head_branch": "main",
            "event": "schedule",
            "status": "completed",
            "conclusion": "success",
            "created_at": self.now.isoformat(),
            "id": 1001,
        }
        check = next(
            item for item in SENTINEL.build_checks([run], self.now)
            if item["name"] == "Toobit Perpetual Order Book Archive"
        )
        self.assertEqual(check["status"], "healthy")
        self.assertEqual(check["run_id"], 1001)

    def test_orderbook_collection_uses_workflow_path_not_display_name(self):
        run = {
            "name": "Renamed collection workflow",
            "path": ".github/workflows/archive-toobit-orderbook.yml@refs/heads/main",
            "head_branch": "main",
            "event": "workflow_dispatch",
            "status": "completed",
            "conclusion": "success",
            "created_at": self.now.isoformat(),
            "id": 1002,
        }
        check = next(
            item for item in SENTINEL.build_collection_checks([run], self.now)
            if item["name"] == "Toobit Perpetual Order Book Collection"
        )
        self.assertEqual(check["status"], "healthy")
        self.assertEqual(check["run_id"], 1002)

    def test_wrong_workflow_path_overrides_a_matching_display_name(self):
        run = {
            "name": "Toobit Perpetual Order Book Archive",
            "path": ".github/workflows/unrelated.yml@refs/heads/main",
            "head_branch": "main",
            "event": "schedule",
            "status": "completed",
            "conclusion": "success",
            "created_at": self.now.isoformat(),
        }
        check = next(
            item for item in SENTINEL.build_checks([run], self.now)
            if item["name"] == "Toobit Perpetual Order Book Archive"
        )
        self.assertEqual(check["status"], "unknown")

    def test_legacy_payload_without_path_keeps_name_fallback(self):
        run = {
            "name": "Toobit Perpetual Order Book Archive",
            "head_branch": "main",
            "event": "schedule",
            "status": "completed",
            "conclusion": "success",
            "created_at": self.now.isoformat(),
        }
        check = next(
            item for item in SENTINEL.build_checks([run], self.now)
            if item["name"] == "Toobit Perpetual Order Book Archive"
        )
        self.assertEqual(check["status"], "healthy")


if __name__ == "__main__":
    unittest.main()
