import tempfile
import unittest
from pathlib import Path

from research_pipeline import MARKET_DIR, aggregate_timeframe, build_research_report, load_15m_archive


def candle(timestamp, price):
    return {"time": timestamp, "open": price, "high": price + 1,
            "low": price - 1, "close": price + 0.5, "volume": 1}


class ResearchPipelineTests(unittest.TestCase):
    def test_aggregate_requires_complete_bucket(self):
        base = [candle(i * 900_000, 100 + i) for i in range(4)]
        self.assertEqual(len(aggregate_timeframe(base, "1h")), 1)
        self.assertEqual(aggregate_timeframe(base[:3], "1h"), [])

    def test_archive_loader_rejects_gaps(self):
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp) / "BTC_USDT_PERPETUAL" / "15m"
            folder.mkdir(parents=True)
            path = folder / "2026-01-01.csv"
            path.write_text(
                "time,open,high,low,close,volume\n"
                "1767225600000,100,102,99,101,1\n"
                "1767227400000,101,103,100,102,1\n",
                encoding="utf-8",
            )
            with self.assertRaisesRegex(ValueError, "ARCHIVE_COVERAGE_GAP"):
                load_15m_archive(Path(temp), "BTC/USD")

    def test_report_reconstructs_atr_and_price_for_legacy_rejected_opportunity(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            folder = root / "BTC_USDT_PERPETUAL" / "15m"
            folder.mkdir(parents=True)
            rows = ["time,open,high,low,close,volume"]
            start = 1_767_225_600_000
            for index in range(4 * 30):
                price = 100 + index * 0.1
                rows.append(f"{start + index * 900000},{price},{price+1},{price-1},{price+0.5},1")
            (folder / "2026-01-01.csv").write_text("\n".join(rows) + "\n", encoding="utf-8")
            signal_time = start + 13 * 3_600_000
            opportunities = [{
                "opportunity_id": "BTC/USD|1h|SHORT|legacy",
                "market": "BTC/USD", "timeframe": "1h", "direction": "SHORT",
                "signal_candle_time": str(signal_time),
                "latest_status": "REJECTED_DECISION", "latest_context": {},
            }]
            report = build_research_report(opportunities, [], root, [])
        outcome = report["opportunity_outcomes"][0]
        self.assertNotEqual(outcome["evaluation_status"], "NOT_EVALUABLE")
        self.assertEqual(outcome["risk_basis"], "ARCHIVE_RECONSTRUCTED_ATR14_1_5X")
        self.assertEqual(outcome["reference_price_basis"], "SIGNAL_CANDLE_CLOSE_PROXY")

    def test_report_classifies_15m_closed_trade_regime(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            folder = root / "BTC_USDT_PERPETUAL" / "15m"
            folder.mkdir(parents=True)
            rows = ["time,open,high,low,close,volume"]
            start = 1_767_225_600_000
            for index in range(40):
                price = 100 + index * 0.1
                rows.append(f"{start + index * 900000},{price},{price+1},{price-1},{price+0.5},1")
            (folder / "2026-01-01.csv").write_text("\n".join(rows) + "\n", encoding="utf-8")
            trade = {
                "status": "CLOSED", "mode": "PAPER_ONLY", "market": "BTC/USD",
                "timeframe": "15m", "direction": "LONG",
                "signal_candle_time": str(start + 30 * 900000),
                "entry": 100, "stop_loss": 99, "take_profits": [101, 102, 103],
                "highest_target_hit": 0, "evaluation_status": "STOP_LOSS_TOUCHED",
                "result": "LOSS", "strategy": "FANDOGH_MULTI_FACTOR",
            }
            report = build_research_report([], [trade], root, [])
        self.assertEqual(report["strategy_comparison"]["groups"][0]["regime"], "TRENDING")

    def test_rejection_diagnostics_separates_complete_and_partial_windows(self):
        from research_pipeline import aggregate_rejection_diagnostics
        rows = [
            {"market": "BTC/USD", "timeframe": "1h",
             "source_status": "REJECTED_DECISION",
             "reason": "ADX 14 is below configured minimum",
             "horizon_candles": 24, "evaluation_status": "COMPLETE",
             "mfe_r": 1.0, "mae_r": 0.5},
            {"market": "BTC/USD", "timeframe": "1h",
             "source_status": "REJECTED_DECISION",
             "reason": "ADX 15 is below configured minimum",
             "horizon_candles": 24, "evaluation_status": "PARTIAL",
             "mfe_r": 2.0, "mae_r": 0.25},
            {"market": "BTC/USD", "timeframe": "1h",
             "source_status": "APPROVED_PAPER_SIGNAL",
             "reason": "accepted", "horizon_candles": 24,
             "evaluation_status": "COMPLETE", "mfe_r": 3.0, "mae_r": 0.1},
        ]
        result = aggregate_rejection_diagnostics(rows)
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]["reason_category"], "ADX_BELOW_MINIMUM")
        self.assertEqual(result[0]["complete_samples"], 1)
        self.assertEqual(result[0]["partial_samples"], 1)
        self.assertEqual(result[0]["mean_mfe_r_complete"], 1.0)
        self.assertEqual(result[0]["mean_mfe_r_partial"], 2.0)
        self.assertEqual(result[0]["interpretation"], "MIXED_COMPLETE_AND_PARTIAL")

    def test_report_counts_historical_approved_audit_events(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            folder = root / "BTC_USDT_PERPETUAL" / "15m"
            folder.mkdir(parents=True)
            rows = ["time,open,high,low,close,volume"]
            start = 1_767_225_600_000
            for index in range(40):
                price = 100 + index * 0.1
                rows.append(f"{start + index * 900000},{price},{price+1},{price-1},{price+0.5},1")
            (folder / "2026-01-01.csv").write_text("\\n".join(rows) + "\\n", encoding="utf-8")
            signal_time = start + 28 * 900000
            opportunity = {
                "opportunity_id": "BTC/USD|1h|LONG|1767225600000",
                "market": "BTC/USD", "timeframe": "1h", "direction": "LONG",
                "signal_candle_time": str(signal_time),
                "latest_status": "REJECTED_DECISION",
                "events": [{"status": "APPROVED_PAPER_SIGNAL"}, {"status": "REJECTED_DECISION"}],
            }
            report = build_research_report([opportunity], [], root, [])
        counts = report["counts"]
        self.assertEqual(counts["opportunity_statuses"]["REJECTED_DECISION"], 1)
        self.assertEqual(counts["audit_event_statuses"]["APPROVED_PAPER_SIGNAL"], 1)
        self.assertEqual(counts["approved_latest_opportunities"], 0)
        self.assertEqual(counts["approved_historical_opportunities"], 1)

    def test_registration_lifecycle_reconciles_approved_and_legacy_trades(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            opportunities = [
                {
                    "opportunity_id": "BTC/USD|1h|LONG|1767225600000",
                    "market": "BTC/USD", "timeframe": "1h", "direction": "LONG",
                    "signal_candle_time": "1767225600000",
                    "latest_status": "PAPER_SIGNAL_REGISTERED",
                    "events": [
                        {"status": "APPROVED_PAPER_SIGNAL"},
                        {"status": "PAPER_SIGNAL_REGISTERED"},
                    ],
                },
                {
                    "opportunity_id": "XAU/USD|4h|SHORT|1767225600000",
                    "market": "XAU/USD", "timeframe": "4h", "direction": "SHORT",
                    "signal_candle_time": "1767225600000",
                    "latest_status": "PAPER_SIGNAL_REGISTRATION_REJECTED",
                    "events": [
                        {"status": "APPROVED_PAPER_SIGNAL"},
                        {"status": "PAPER_SIGNAL_REGISTRATION_REJECTED"},
                    ],
                },
            ]
            trades = [
                {
                    "market": "BTC/USD", "timeframe": "1h", "direction": "LONG",
                    "signal_candle_time": "1767225600000", "status": "OPEN",
                },
                {
                    "market": "BTC/USD", "timeframe": "15m", "direction": "LONG",
                    "signal_candle_time": "1767226500000", "status": "CLOSED",
                },
            ]
            report = build_research_report(opportunities, trades, root, [])

        counts = report["counts"]
        self.assertEqual(counts["approved_historical_opportunities"], 2)
        self.assertEqual(counts["approved_historical_opportunities_with_trade_match"], 1)
        self.assertEqual(counts["paper_registration_events"]["PAPER_SIGNAL_REGISTERED"], 1)
        self.assertEqual(counts["paper_registration_events"]["PAPER_SIGNAL_REGISTRATION_REJECTED"], 1)
        self.assertEqual(counts["paper_registered_opportunities"], 1)
        self.assertEqual(counts["paper_registration_rejected_opportunities"], 1)
        self.assertEqual(counts["trades_without_matching_approved_opportunity_by_timeframe"], {"15m": 1})

    def test_report_blocks_promotion_without_oos_folds(self):
        with tempfile.TemporaryDirectory() as temp:
            report = build_research_report([], [], Path(temp), [])
        self.assertFalse(report["promotion_gate"]["eligible_for_human_review"])
        self.assertFalse(report["automatic_promotion"])
        self.assertEqual(report["mode"], "READ_ONLY_PAPER_RESEARCH")

    def test_old_opportunity_is_not_scored_from_late_archive_start(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            folder = root / "BTC_USDT_PERPETUAL" / "15m"
            folder.mkdir(parents=True)
            rows = ["time,open,high,low,close,volume"]
            start = 1_767_225_600_000
            for index in range(4 * 30):
                price = 100 + index * 0.1
                rows.append(f"{start + index * 900000},{price},{price+1},{price-1},{price+0.5},1")
            (folder / "2026-01-01.csv").write_text("\n".join(rows) + "\n", encoding="utf-8")
            signal_open = start - 2 * 3_600_000
            opportunities = [{
                "opportunity_id": "BTC/USD|1h|LONG|old",
                "market": "BTC/USD", "timeframe": "1h", "direction": "LONG",
                "signal_candle_time": str(signal_open),
                "latest_status": "REJECTED_ENTRY_CONFIRMATION",
                "latest_context": {"price": 100.0, "atr": 2.0},
            }]
            report = build_research_report(opportunities, [], root, [])
        self.assertEqual(report["counts"]["outcome_statuses"].get("NOT_EVALUABLE"), 1)
        self.assertEqual(
            report["opportunity_outcomes"][0]["reason"],
            "POST_SIGNAL_ARCHIVE_COVERAGE_GAP",
        )

    def test_report_uses_actual_stop_for_matched_signal(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            folder = root / "BTC_USDT_PERPETUAL" / "15m"
            folder.mkdir(parents=True)
            rows = ["time,open,high,low,close,volume"]
            start = 1_767_225_600_000
            for index in range(4 * 30):
                price = 100 + index * 0.1
                rows.append(f"{start + index * 900000},{price},{price+1},{price-1},{price+0.5},1")
            (folder / "2026-01-01.csv").write_text("\n".join(rows) + "\n", encoding="utf-8")
            opportunities = [{
                "opportunity_id": "BTC/USD|1h|LONG|1767225600000",
                "market": "BTC/USD", "timeframe": "1h", "direction": "LONG",
                "signal_candle_time": str(start),
                "latest_status": "APPROVED_PAPER_SIGNAL",
                "latest_context": {"price": 100.5, "atr": 2.0, "strategy_votes": [{"name": "MOMENTUM", "direction": "LONG"}]},
            }]
            trades = [{
                "market": "BTC/USD", "timeframe": "1h", "direction": "LONG",
                "signal_candle_time": str(start),
                "entry": 101, "stop_loss": 99, "strategy": "FANDOGH_MULTI_FACTOR",
            }]
            report = build_research_report(opportunities, trades, root, [])
        self.assertEqual(report["opportunity_outcomes"][0]["risk_basis"], "ACTUAL_PAPER_SIGNAL_STOP")
        self.assertEqual(report["opportunity_outcomes"][0]["strategy_votes"][0]["name"], "MOMENTUM")
        self.assertTrue(report["strategy_vote_outcomes"]["groups"])



    def test_instrument_provenance_audit_separates_legacy_missing_from_mismatch(self):
        from research_pipeline import audit_trade_instrument_provenance
        trades = [
            {
                "id": 1, "market": "BTC/USD", "status": "OPEN",
                "market_context": {
                    "data_source": "TOOBIT_PERPETUAL",
                    "contract_symbol": "BTC-SWAP-USDT",
                },
                "position_size": {
                    "symbol": "BTC-SWAP-USDT",
                    "instrument_type": "USDT_PERPETUAL",
                    "contract_multiplier": 0.001,
                },
            },
            {
                "id": 2, "market": "XAU/USD", "status": "CLOSED",
                "market_context": {"data_source": "TOOBIT_SPOT"},
                "position_size": {
                    "symbol": "XAUUSDT", "instrument_type": "SPOT",
                    "contract_multiplier": 1,
                },
            },
            {
                "id": 3, "market": "BTC/USD", "status": "CLOSED",
                "market_context": {}, "position_size": {},
            },
        ]
        result = audit_trade_instrument_provenance(trades)
        self.assertEqual(result["audited_trade_count"], 3)
        self.assertEqual(result["finding_count"], 2)
        self.assertEqual(
            result["classification_counts"],
            {"EXPLICIT_MISMATCH": 1, "LEGACY_PROVENANCE_INCOMPLETE": 1},
        )
        mismatch = next(x for x in result["findings"] if x["trade_id"] == 2)
        self.assertIn("DATA_SOURCE_MISMATCH", mismatch["mismatch_reasons"])
        self.assertIn("POSITION_SYMBOL_MISMATCH", mismatch["mismatch_reasons"])
        self.assertIn("INSTRUMENT_TYPE_MISMATCH", mismatch["mismatch_reasons"])
        legacy = next(x for x in result["findings"] if x["trade_id"] == 3)
        self.assertEqual(legacy["classification"], "LEGACY_PROVENANCE_INCOMPLETE")
        self.assertTrue(result["read_only"])
        self.assertFalse(result["trade_status_changed"])
        self.assertFalse(result["risk_reservations_changed"])

    def test_report_exposes_read_only_instrument_provenance_audit(self):
        trade = {
            "id": 4, "market": "BTC/USD", "status": "CLOSED",
            "market_context": {"data_source": "TOOBIT_PERPETUAL",
                               "contract_symbol": "BTC-SWAP-USDT"},
            "position_size": {"symbol": "BTC-SWAP-USDT",
                              "instrument_type": "USDT_PERPETUAL",
                              "contract_multiplier": 0.001},
        }
        report = build_research_report([], [trade], Path("."), [])
        audit = report["instrument_provenance_diagnostics"]
        self.assertEqual(audit["audited_trade_count"], 1)
        self.assertEqual(audit["finding_count"], 0)
        self.assertTrue(audit["read_only"])

    def test_research_archive_mapping_uses_only_toobit_perpetual_contracts(self):
        self.assertEqual(MARKET_DIR, {
            "BTC/USD": "BTC_USDT_PERPETUAL",
            "XAU/USD": "XAU_USDT_PERPETUAL",
        })

    def test_strategy_comparison_includes_net_r_only_with_complete_perpetual_funding(self):
        trade = {
            "mode": "PAPER_ONLY", "status": "CLOSED",
            "market": "BTC/USD", "timeframe": "1h",
            "strategy": "TREND_FOLLOWING", "direction": "LONG",
            "entry": 100.0, "stop_loss": 95.0,
            "take_profits": [105.0, 110.0, 115.0],
            "highest_target_hit": 3, "result": "WIN",
            "evaluation_status": "TP3_TOUCHED",
            "position_size": {
                "quantity": 3000.0, "quantity_unit": "CONTRACTS",
                "underlying_quantity": 3.0, "contract_multiplier": 0.001,
                "contract_quantity_step": 0.1,
                "underlying_step_size": 0.0001,
                "min_underlying_quantity": 0.0001,
                "symbol": "BTC-SWAP-USDT", "estimated_stop_loss": 15.0,
                "instrument_type": "USDT_PERPETUAL",
            },
            "cost_model": {
                "fee_rate": 0.001, "slippage_bps": 10.0,
                "source": "UNIT_TEST_EXPLICIT_CONFIGURATION",
            },
            "funding_included": True, "funding_pnl": -0.25,
        }
        report = build_research_report([], [trade], Path("."), [])
        group = report["strategy_comparison"]["groups"][0]
        self.assertEqual(group["net_r_samples"], 1)
        self.assertTrue(group["cost_coverage_complete"])
        self.assertIsNotNone(group["expectancy_net_r"])

if __name__ == "__main__":
    unittest.main()
