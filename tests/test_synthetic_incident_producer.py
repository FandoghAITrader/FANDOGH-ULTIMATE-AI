import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".github", "scripts"))

from repair_diagnosis import build_repair_diagnosis
from repair_lifecycle import load_sentinel_incident
from synthetic_incident_producer import build_synthetic_incident_envelope, write_synthetic_incident_envelope


class SyntheticIncidentProducerTests(unittest.TestCase):
    def test_fixture_is_valid_bounded_and_diagnosable(self):
        payload = build_synthetic_incident_envelope(
            123456, "FandoghAITrader/FANDOGH-ULTIMATE-AI", "https://github.com"
        )
        with tempfile.TemporaryDirectory(dir=os.getcwd()) as temp:
            path = Path(temp) / "incident.json"
            path.write_text(__import__("json").dumps(payload), encoding="utf-8")
            relative = str(path.relative_to(Path.cwd()))
            loaded = load_sentinel_incident(relative)
        self.assertEqual(loaded["run"]["id"], 123456)
        self.assertEqual(loaded["incident"]["conclusion"], "failure")
        diagnosis = build_repair_diagnosis(
            loaded["incident"], loaded["run"],
            jobs=loaded["jobs"], log_excerpt=loaded["log_excerpt"],
        )
        self.assertEqual(diagnosis["category"], "rate_limit")
        self.assertEqual(diagnosis["confidence"], "medium")
        self.assertTrue(diagnosis["repair_allowed"])

    def test_writer_stays_inside_workspace_and_enforces_run_id(self):
        with tempfile.TemporaryDirectory(dir=os.getcwd()) as temp:
            path = Path(temp) / "incident.json"
            write_synthetic_incident_envelope(
                path, 123457, "owner/repo", "https://github.com"
            )
            self.assertTrue(path.is_file())
        with self.assertRaises(ValueError):
            build_synthetic_incident_envelope(True, "owner/repo", "https://github.com")
        with self.assertRaises(ValueError):
            build_synthetic_incident_envelope(0, "owner/repo", "https://github.com")

    def test_invalid_repo_or_non_https_server_is_rejected(self):
        with self.assertRaises(ValueError):
            build_synthetic_incident_envelope(123, "", "https://github.com")
        with self.assertRaises(ValueError):
            build_synthetic_incident_envelope(123, "owner/repo", "http://github.com")


if __name__ == "__main__":
    unittest.main()
