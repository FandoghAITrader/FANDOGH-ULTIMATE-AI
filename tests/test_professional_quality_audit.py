import tempfile
import unittest
from pathlib import Path

from professional_quality_audit import audit_repository


class ProfessionalQualityAuditTests(unittest.TestCase):
    def make_repo(self, root):
        files = {
            "backtest_statistics.py": (
                "MINIMUM_INTERPRETATION_SAMPLE = 30\n"
                "MINIMUM_BOOTSTRAP_DAYS = 10\n"
                "fee_multipliers = (1.0, 1.25, 1.5)\n"
                "slippage_multipliers = (1.0, 1.5, 2.0)\n"
            ),
            "profitability_evidence.py": "# evidence gate\n",
            "execution_cost_engine.py": (
                'depth_impact_status = "WITHHELD_UNVERIFIED_DEPTH_QUANTITY_UNIT"\n'
            ),
            "walk_forward_backtest.py": (
                "def _trade_costs(): pass\n"
                'status = "FUNDING_NOT_INCLUDED"\n'
                'state = "UNRESOLVED"\n'
            ),
            "run_paper_backtest.py": "apply_historical_funding()\n",
            "funding_engine.py": "funding_included = False\n",
            "tests/test_walk_forward_backtest.py": "# test\n",
            "scripts/audit_market_history_archive.py": "1h_90d 4h_90d\n",
            ".github/workflows/toobit-archive-integrity-audit.yml": "archive audit workflow\n",
            ".github/scripts/repair_lifecycle.py": (
                "REQUIRED_TESTS = ()\n"
                "diff_reviewed = True\n"
                '"""never writes source patches"""\n'
            ),
            ".github/workflows/repair-lifecycle.yml": (
                "on:\n  workflow_run:\n"
                "run: test_sentinel_failure_handoff_e2e.py\n"
            ),
            "tests/test_sentinel_failure_handoff_e2e.py": "# synthetic e2e test\n",
            "strategy_engine.py": "# strategies\n",
            "strategy_regime_engine.py": "# regimes\n",
            "strategy_ablation.py": "def evaluate_strategy_ablation(): pass\n",
            "tests/test_strategy_ablation.py": "# ablation tests\n",
            "market_data.py": (
                "def require_perpetual_market_config(): pass\n"
                'source = "TOOBIT_PERPETUAL"\n'
                'kind = "USDT_PERPETUAL"\n'
            ),
            ".github/workflows/ci.yml": (
                "permissions:\n  contents: read\n"
                "steps:\n  - name: Checkout\n    uses: actions/checkout@v4\n"
                "  - name: Python\n    uses: actions/setup-python@0000000000000000000000000000000000000000\n"
            ),
            "data/market_history/BTC_USDT_SPOT/15m/sample.csv": "legacy\n",
            "tests/test_legacy_spot_archive_quarantine.py": "load_archived_low_timeframe_candles()\n",
        }
        for name, value in files.items():
            path = Path(root) / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(value, encoding="utf-8")

    def test_audit_reports_all_seven_pillars_and_preserves_safety(self):
        with tempfile.TemporaryDirectory() as temp:
            self.make_repo(temp)
            report = audit_repository(temp)

        self.assertEqual(report["pillar_count"], 7)
        self.assertEqual(set(report["pillars"]), {
            "statistical_edge", "execution_costs", "sentinel_repair",
            "historical_validation", "strategy_independence",
            "market_data_isolation", "actions_supply_chain",
        })
        self.assertEqual(report["mode"], "READ_ONLY_PAPER_ONLY")
        self.assertFalse(report["safety"]["live_trading_enabled"])
        self.assertFalse(report["safety"]["exchange_order_submission"])
        self.assertEqual(report["overall_status"], "NOT_PRODUCTION_READY")
        self.assertTrue(any(
            "coverage audit is automated" in evidence
            for evidence in report["pillars"]["historical_validation"]["evidence"]
        ))
        self.assertEqual(
            report["pillars"]["strategy_independence"]["status"],
            "ABLATION_IMPLEMENTED_HISTORICAL_EVIDENCE_PENDING",
        )
        self.assertTrue(any(
            "Historical funding is integrated" in evidence
            for evidence in report["pillars"]["execution_costs"]["evidence"]
        ))
        self.assertTrue(any(
            "Joint fee and slippage stress" in evidence
            for evidence in report["pillars"]["execution_costs"]["evidence"]
        ))

    def test_audit_detects_unpinned_actions_and_legacy_spot_archive(self):
        with tempfile.TemporaryDirectory() as temp:
            self.make_repo(temp)
            report = audit_repository(temp)

        self.assertEqual(report["market_isolation"]["legacy_spot_archive_file_count"], 1)
        self.assertEqual(report["market_isolation"]["potential_production_spot_references"], [])
        self.assertTrue(any(
            "ignores legacy Spot" in evidence
            for evidence in report["pillars"]["market_data_isolation"]["evidence"]
        ))
        self.assertEqual(len(report["supply_chain"]["unpinned_references"]), 1)
        self.assertEqual(report["supply_chain"]["action_reference_count"], 2)

    def test_audit_does_not_claim_statistical_edge_is_proven(self):
        with tempfile.TemporaryDirectory() as temp:
            self.make_repo(temp)
            report = audit_repository(temp)

        self.assertEqual(
            report["pillars"]["statistical_edge"]["status"],
            "IMPLEMENTED_NOT_PROVEN",
        )
        self.assertTrue(any(
            "cannot establish" in gap
            for gap in report["pillars"]["statistical_edge"]["gaps"]
        ))


if __name__ == "__main__":
    unittest.main()
