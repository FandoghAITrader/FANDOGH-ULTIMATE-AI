import os
import tempfile
import unittest
from unittest.mock import patch

from performance_engine import PerformanceEngine


class PerformanceDurabilityIntegrationTests(unittest.TestCase):
    def test_performance_save_syncs_parent_directory_after_replace(self):
        with tempfile.TemporaryDirectory() as directory:
            filename = os.path.join(directory, "performance.json")
            engine = PerformanceEngine(filename)

            with patch("performance_engine.fsync_directory") as sync_directory:
                engine.save()

            sync_directory.assert_called_once_with(directory)
            self.assertTrue(os.path.isfile(filename))


if __name__ == "__main__":
    unittest.main(verbosity=2)
