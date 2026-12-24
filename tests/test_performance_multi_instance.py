
import os
import tempfile
import unittest

from performance_engine import PerformanceEngine


class PerformanceMultiInstanceTests(unittest.TestCase):

    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.filename = os.path.join(
            self.temp_dir.name,
            "performance.json",
        )

    def tearDown(self):
        self.temp_dir.cleanup()

    @staticmethod
    def report(market):
        return {
            "market": market,
            "signal": "LONG",
            "strategy": "MULTI_INSTANCE_TEST",
            "quality_score": 80,
            "risk": {
                "entry": 100.0,
                "stop_loss": 95.0,
                "take_profits": [
                    105.0,
                    110.0,
                    115.0,
                ],
            },
        }

    @unittest.expectedFailure
    def test_independent_instances_preserve_each_others_records(self):
        # Both instances load the same initially empty file.
        engine_a = PerformanceEngine(filename=self.filename)
        engine_b = PerformanceEngine(filename=self.filename)

        # Each instance writes using its own in-memory state.
        engine_a.register_signal(self.report("BTC/USD"))
        engine_b.register_signal(self.report("ETH/USD"))

        # A fresh instance reads the final persisted storage.
        recovered = PerformanceEngine(filename=self.filename)

        self.assertIsNone(recovered.load_error)

        markets = [
            record["market"]
            for record in recovered.records
        ]

        self.assertCountEqual(
            markets,
            ["BTC/USD", "ETH/USD"],
        )

        ids = [
            record["id"]
            for record in recovered.records
        ]

        self.assertEqual(len(ids), len(set(ids)))


if __name__ == "__main__":
    unittest.main(verbosity=2)
