import json
import os
import tempfile
import unittest
from unittest.mock import patch

import run_cycle


class RunCycleReportStateTests(unittest.TestCase):

    def test_missing_state_file_returns_empty_dict(self):
        with tempfile.TemporaryDirectory() as directory:
            state_path = os.path.join(
                directory, "report_state.json"
            )

            with patch.object(run_cycle, "STATE_FILE", state_path):
                self.assertEqual(
                    run_cycle.load_report_state(),
                    {},
                )

    def test_saved_state_can_be_loaded(self):
        with tempfile.TemporaryDirectory() as directory:
            state_path = os.path.join(
                directory, "report_state.json"
            )

            expected = {
                "last_report_bucket": "2026-12-24T10:30:00+00:00"
            }

            with patch.object(run_cycle, "STATE_FILE", state_path):
                run_cycle.save_report_state(expected)

                self.assertEqual(
                    run_cycle.load_report_state(),
                    expected,
                )

    def test_invalid_json_returns_empty_dict(self):
        with tempfile.TemporaryDirectory() as directory:
            state_path = os.path.join(
                directory, "report_state.json"
            )

            with open(state_path, "w", encoding="utf-8") as file:
                file.write("{invalid json")

            with patch.object(run_cycle, "STATE_FILE", state_path):
                self.assertEqual(
                    run_cycle.load_report_state(),
                    {},
                )

    def test_non_dictionary_json_returns_empty_dict(self):
        with tempfile.TemporaryDirectory() as directory:
            state_path = os.path.join(
                directory, "report_state.json"
            )

            with open(state_path, "w", encoding="utf-8") as file:
                json.dump(["invalid", "state"], file)

            with patch.object(run_cycle, "STATE_FILE", state_path):
                self.assertEqual(
                    run_cycle.load_report_state(),
                    {},
                )

    def test_save_replaces_existing_state(self):
        with tempfile.TemporaryDirectory() as directory:
            state_path = os.path.join(
                directory, "report_state.json"
            )

            with patch.object(run_cycle, "STATE_FILE", state_path):
                run_cycle.save_report_state({"old": "value"})

                expected = {
                    "last_report_bucket": "2026-12-24T11:00:00+00:00"
                }

                run_cycle.save_report_state(expected)

                self.assertEqual(
                    run_cycle.load_report_state(),
                    expected,
                )

    def test_temporary_file_is_not_left_after_successful_save(self):
        with tempfile.TemporaryDirectory() as directory:
            state_path = os.path.join(
                directory, "report_state.json"
            )

            temporary_path = state_path + ".tmp"

            with patch.object(run_cycle, "STATE_FILE", state_path):
                run_cycle.save_report_state({"status": "OK"})

                self.assertTrue(os.path.exists(state_path))
                self.assertFalse(os.path.exists(temporary_path))


if __name__ == "__main__":
    unittest.main(verbosity=2)
