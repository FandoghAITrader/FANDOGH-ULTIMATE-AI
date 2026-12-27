import tempfile
import unittest
from pathlib import Path

from scripts.run_available_history_research import evaluate, load_feed


class AvailableHistoryResearchTests(unittest.TestCase):
    def make_rows(self, count=140):
        rows = []
        price = 100.0
        for index in range(count):
            price += 0.15 if index < 70 else -0.22
            rows.append({
                "time": (index + 1) * 300_000,
                "open": price - 0.05, "high": price + 0.5,
                "low": price - 0.5, "close": price, "volume": 10.0,
            })
        return rows

    def test_short_history_is_not_misreported_as_backtest(self):
        result = evaluate(self.make_rows(50))
        self.assertEqual(result["status"], "INSUFFICIENT_SAMPLE")
        self.assertEqual(result["trades"], [])

    def test_valid_history_is_labeled_research_only(self):
        result = evaluate(self.make_rows())
        self.assertEqual(result["status"], "RESEARCH_ONLY")
        self.assertIn("NOT the production", result["limitations"][0])
        self.assertNotIn("net_pnl", result)

    def test_archive_gap_fails_closed(self):
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp) / "BTC_USDT_SPOT" / "5m"
            folder.mkdir(parents=True)
            path = folder / "2026-01-01.csv"
            path.write_text(
                "time,open,high,low,close,volume\n"
                "300000,100,101,99,100,1\n"
                "900000,100,101,99,100,1\n",
                encoding="utf-8",
            )
            with self.assertRaisesRegex(ValueError, "gap"):
                load_feed(temp, "BTC_USDT_SPOT", "5m", 300_000)


if __name__ == "__main__":
    unittest.main()
