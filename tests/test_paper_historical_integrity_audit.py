import csv
import csv
import json
import tempfile
import unittest
from pathlib import Path

from paper_historical_integrity_audit import audit_historical_records


class HistoricalPaperIntegrityAuditTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.archive = self.root / "BTC_USDT_PERPETUAL" / "5m"
        self.archive.mkdir(parents=True)
        self.candle_time = 1_798_502_400_000
        with (self.archive / "2026-12-29.csv").open("w", newline="", encoding="utf-8") as handle:
            writer = csv.DictWriter(handle, fieldnames=["time", "open", "high", "low", "close", "volume"])
            writer.writeheader()
            writer.writerow({
                "time": self.candle_time, "open": 100, "high": 106,
                "low": 94, "close": 101, "volume": 10,
            })

    def tearDown(self):
        self.temp.cleanup()

    def trade(self, **updates):
        record = {
            "id": 41,
            "market": "BTC/USD",
            "direction": "LONG",
            "status": "CLOSED",
            "result": "WIN",
            "evaluation_status": "TP3_TOUCHED",
            "highest_target_hit": 3,
            "entry": 100,
            "stop_loss": 95,
            "take_profits": [105, 110, 115],
            "created_at": "2026-12-29T00:02:00+00:00",
            "entry_candle_time": self.candle_time,
            "exit_candle_time": self.candle_time + 900_000,
            "candle_interval_ms": 300_000,
            "lifecycle_policy_version": 1,
            "cost_model": None,
            "position_size": None,
            "funding_included": False,
        }
        record.update(updates)
        return record

    def test_detects_legacy_entry_overlap_and_stop_target_ambiguity_read_only(self):
        record = self.trade()
        before = json.dumps(record, sort_keys=True)
        report = audit_historical_records([record], self.root)
        finding = report["findings"][0]
        self.assertIn("ENTRY_CANDLE_OVERLAP_CANDIDATE", finding["reasons"])
        self.assertIn("ENTRY_CANDLE_LEVEL_TOUCH_UNVERIFIED", finding["reasons"])
        self.assertIn("ENTRY_CANDLE_STOP_TARGET_AMBIGUITY", finding["reasons"])
        self.assertEqual(finding["evidence"]["entry_candle_archive"], "MATCHED_TOOBIT_PERPETUAL_OHLC")
        self.assertEqual(json.dumps(record, sort_keys=True), before)
        self.assertTrue(report["read_only"])
        self.assertEqual(report["records_mutated"], 0)
        self.assertFalse(report["full_intrabar_replay_verified"])

    def test_flags_result_evaluation_contradiction(self):
        report = audit_historical_records(
            [self.trade(result="LOSS", created_at="2026-12-29T00:10:00+00:00")],
            self.root,
        )
        self.assertIn("RESULT_EVALUATION_CONTRADICTION", report["findings"][0]["reasons"])

    def test_missing_exact_archive_candle_is_not_filled_or_guessed(self):
        record = self.trade(
            entry_candle_time=self.candle_time + 300_000,
            created_at="2026-12-29T00:06:00+00:00",
        )
        report = audit_historical_records([record], self.root)
        self.assertIn("ENTRY_CANDLE_ARCHIVE_GAP", report["findings"][0]["reasons"])
        self.assertEqual(
            report["findings"][0]["evidence"]["entry_candle_archive"],
            "EXACT_CANDLE_NOT_FOUND",
        )

    def test_one_minute_mark_price_is_never_treated_as_contract_ohlc(self):
        record = self.trade(
            candle_interval_ms=60_000,
            entry_candle_time=self.candle_time,
            created_at="2026-12-29T00:00:30+00:00",
        )
        report = audit_historical_records([record], self.root)
        self.assertEqual(
            report["findings"][0]["evidence"]["entry_candle_archive"],
            "NO_1M_TRADED_CONTRACT_OHLC_ARCHIVE",
        )

    def test_one_minute_traded_contract_archive_is_used_when_exact_candle_exists(self):
        directory = self.root / "BTC_USDT_PERPETUAL" / "1m"
        directory.mkdir(parents=True)
        with (directory / "2026-12-29.csv").open("w", newline="", encoding="utf-8") as handle:
            writer = csv.DictWriter(
                handle, fieldnames=["time", "open", "high", "low", "close", "volume"]
            )
            writer.writeheader()
            writer.writerow({
                "time": self.candle_time, "open": 100, "high": 106,
                "low": 94, "close": 101, "volume": 10,
            })
        record = self.trade(
            candle_interval_ms=60_000,
            created_at="2026-12-29T00:00:30+00:00",
        )
        report = audit_historical_records([record], self.root)
        finding = report["findings"][0]
        self.assertEqual(
            finding["evidence"]["entry_candle_archive"],
            "MATCHED_TOOBIT_PERPETUAL_OHLC",
        )
        self.assertIn("STOP_LOSS", finding["evidence"]["entry_candle_level_touches"])
        self.assertIn("TP1", finding["evidence"]["entry_candle_level_touches"])
        self.assertIn("ENTRY_CANDLE_STOP_TARGET_AMBIGUITY", finding["reasons"])

    def test_current_policy_version_is_counted_separately(self):
        record = self.trade(
            lifecycle_policy_version=2,
            created_at="2026-12-29T00:10:00+00:00",
        )
        report = audit_historical_records([record], self.root)
        self.assertEqual(report["counts"]["current_policy_records"], 1)
        self.assertEqual(report["counts"]["legacy_policy_records"], 0)

    def test_open_records_are_not_in_historical_closed_audit(self):
        report = audit_historical_records(
            [self.trade(status="OPEN")],
            self.root,
        )
        self.assertEqual(report["counts"]["closed_records"], 0)
        self.assertEqual(report["finding_count"], 0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
