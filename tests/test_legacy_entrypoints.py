import subprocess
import sys
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


class LegacyEntrypointTests(unittest.TestCase):

    def test_run_bot_refuses_to_start_legacy_loop(self):
        result = subprocess.run(
            [sys.executable, str(ROOT / "run_bot.py")],
            capture_output=True,
            text=True,
            timeout=10,
        )
        self.assertEqual(result.returncode, 2)
        self.assertIn("deprecated", result.stderr.lower())
        self.assertIn("run_cycle.py", result.stderr)
        self.assertIn("No independent process was started", result.stderr)

    def test_main_refuses_to_start_legacy_loop(self):
        result = subprocess.run(
            [sys.executable, str(ROOT / "main.py")],
            capture_output=True,
            text=True,
            timeout=10,
        )
        self.assertEqual(result.returncode, 2)
        self.assertIn("deprecated", result.stderr.lower())
        self.assertIn("run_cycle.py", result.stderr)
        self.assertIn("No independent process was started", result.stderr)


if __name__ == "__main__":
    unittest.main(verbosity=2)
