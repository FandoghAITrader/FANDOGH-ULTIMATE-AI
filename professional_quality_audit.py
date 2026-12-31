"""Read-only, fail-closed audit of FANDOGH's seven professional quality pillars.

This tool reports evidence and gaps. It never edits files, changes trading state,
contacts an exchange, or submits orders.
"""
from __future__ import annotations

import argparse
import json
import re
from pathlib import Path


ACTION_REF = re.compile(r"^\s*(?:-\s*)?uses:\s*([^\s#]+)", re.MULTILINE)
SHA_REF = re.compile(r"^[^@]+@[0-9a-f]{40}$", re.IGNORECASE)


def _read(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8")
    except (OSError, UnicodeError):
        return ""


def _pillar(status: str, evidence: list[str], gaps: list[str]) -> dict:
    return {"status": status, "evidence": evidence, "gaps": gaps}


def audit_repository(root: str | Path) -> dict:
    root = Path(root).resolve()
    if not root.is_dir():
        raise ValueError("Audit root must be an existing directory")

    paths = sorted(
        p for p in root.rglob("*")
        if p.is_file() and "__pycache__" not in p.parts and p.suffix != ".pyc"
    )
    relative = [p.relative_to(root).as_posix() for p in paths]
    path_set = set(relative)

    def has(path: str) -> bool:
        return path in path_set

    def content(path: str) -> str:
        return _read(root / path)

    def json_content(path: str):
        raw = content(path)
        if not raw:
            return None
        try:
            value = json.loads(raw)
        except (TypeError, ValueError):
            return None
        return value if isinstance(value, dict) else None

    market_history_report = json_content("archive_integrity_report.json")
    orderbook_report = json_content("orderbook_archive_quality_report.json")
    pillars = {}

    # 1. Statistical evidence: implementation is not the same as a validated edge.
    stats = content("backtest_statistics.py")
    profitability = content("profitability_evidence.py")
    stats_evidence = []
    stats_gaps = []
    if stats and profitability:
        stats_evidence.append("Dependence-aware statistics and profitability evidence modules exist")
        if "MINIMUM_INTERPRETATION_SAMPLE = 30" in stats:
            stats_evidence.append("Minimum interpretation sample is explicitly set to 30 trades")
        else:
            stats_gaps.append("Minimum sample threshold is missing or changed; review statistical policy")
        if "MINIMUM_BOOTSTRAP_DAYS = 10" in stats:
            stats_evidence.append("Minimum independent bootstrap coverage is explicitly set to 10 UTC days")
        else:
            stats_gaps.append("Minimum independent-day threshold is missing or changed")
    else:
        stats_gaps.append("Backtest statistics or profitability evidence module is missing")
    stats_gaps.append("A code audit cannot establish a live, independent, sufficiently large out-of-sample trade sample")
    pillars["statistical_edge"] = _pillar("IMPLEMENTED_NOT_PROVEN" if stats_evidence else "MISSING", stats_evidence, stats_gaps)

    # 2. Execution costs: unknown exchange semantics must remain unknown, not guessed.
    costs = content("execution_cost_engine.py")
    walk = content("walk_forward_backtest.py")
    funding = content("funding_engine.py")
    runner = content("run_paper_backtest.py")
    statistics = content("backtest_statistics.py")
    cost_evidence = []
    cost_gaps = []
    if costs and walk and "_trade_costs" in walk:
        cost_evidence.append("PAPER walk-forward includes an explicit fee/slippage cost model")
        if "WITHHELD_UNVERIFIED_DEPTH_QUANTITY_UNIT" in costs:
            cost_evidence.append("Unverified order-book quantity units are explicitly withheld")
        else:
            cost_gaps.append("No explicit guard for unverified order-book depth units")
        if "fee_multipliers" in statistics and "slippage_multipliers" in statistics:
            cost_evidence.append("Joint fee and slippage stress scenarios are evaluated without changing signals or risk")
        else:
            cost_gaps.append("Joint fee/slippage sensitivity analysis is missing")
        if funding and runner and "apply_historical_funding" in runner and "funding_included" in funding:
            cost_evidence.append("Historical funding is integrated with fail-closed completeness and settlement checks")
        else:
            cost_gaps.append("Historical funding settlement integration was not found in the PAPER runner")
    else:
        cost_gaps.append("Execution cost model is missing or not connected to walk-forward")
    if isinstance(orderbook_report, dict):
        orderbook_status = str(orderbook_report.get("overall_status") or "UNKNOWN")
        orderbook_markets = orderbook_report.get("markets", [])
        cost_evidence.append("Latest archived order-book audit status: " + orderbook_status)
        for item in orderbook_markets if isinstance(orderbook_markets, list) else []:
            if not isinstance(item, dict):
                continue
            market_name = str(item.get("market") or "unknown")
            market_status = str(item.get("status") or "UNKNOWN")
            if market_status != "FRESH_AND_REGULAR":
                cost_gaps.append(
                    f"Archived order-book sampling for {market_name} is {market_status}; "
                    "do not use it for depth-impact or fill claims"
                )
    else:
        cost_gaps.append("Current order-book archive quality report was not supplied to this audit")
    cost_gaps.append("Depth impact remains withheld until Toobit depth quantity units are authoritatively verified")
    cost_gaps.append("Top-of-book observations are not fills; validate conservative slippage assumptions and fee-tier provenance against independent evidence")
    pillars["execution_costs"] = _pillar("PARTIAL" if cost_evidence else "MISSING", cost_evidence, cost_gaps)

    # 3. Sentinel: orchestration is deliberately gated; synthetic failure E2E still matters.
    repair = content(".github/scripts/repair_lifecycle.py")
    repair_workflow = content(".github/workflows/repair-lifecycle.yml")
    sentinel_e2e_test = content("tests/test_sentinel_failure_handoff_e2e.py")
    sentinel_evidence = []
    sentinel_gaps = []
    if repair and repair_workflow:
        sentinel_evidence.append("Guarded repair coordinator and workflow exist")
        if "REQUIRED_TESTS" in repair and "diff_reviewed" in repair and "workflow_run" in repair_workflow:
            sentinel_evidence.append("Test gates, independent diff review and workflow handoff are present")
        else:
            sentinel_gaps.append("One or more human-review or workflow-handoff gates need verification")
        if "never writes source patches" in repair:
            sentinel_evidence.append("Coordinator documents that it does not apply source patches")
    else:
        sentinel_gaps.append("Guarded repair coordinator or workflow is missing")
    if sentinel_e2e_test and "test_sentinel_failure_handoff_e2e.py" in repair_workflow:
        sentinel_evidence.append("Synthetic failure evidence-to-diagnosis-to-human-gate E2E test is wired into the lifecycle workflow")
    else:
        sentinel_gaps.append("Synthetic failure handoff E2E test is missing from the lifecycle workflow")
    if (has(".github/scripts/synthetic_incident_producer.py")
            and has("tests/test_synthetic_incident_producer.py")
            and has(".github/workflows/sentinel-failure-handoff-e2e.yml")
            and "FANDOGH Sentinel Failure Handoff E2E" in repair_workflow):
        sentinel_evidence.append("Manual-only synthetic failure producer, bounded evidence builder, consumer allowlist and unit tests are configured")
        sentinel_gaps.append("Dispatch the controlled failure workflow on main and verify that workflow_run consumes the uploaded artifact")
        sentinel_status = "LIVE_HANDOFF_DISPATCH_PENDING"
    else:
        sentinel_gaps.append("Controlled synthetic producer workflow and bounded evidence tests are missing")
        sentinel_status = "SYNTHETIC_E2E_COVERED_HANDOFF_PENDING" if sentinel_evidence else "MISSING"
    pillars["sentinel_repair"] = _pillar(sentinel_status, sentinel_evidence, sentinel_gaps)

    # 4. Historical validity: no-lookahead tests do not guarantee sufficient history.
    history_audit = content("scripts/audit_market_history_archive.py")
    history_gate = content("scripts/check_backtest_archive_readiness.py")
    history_gate_test = content("tests/test_backtest_archive_readiness.py")
    history_workflow = content(".github/workflows/toobit-archive-integrity-audit.yml")
    history_evidence = []
    history_gaps = []
    if has("walk_forward_backtest.py") and has("run_paper_backtest.py") and has("tests/test_walk_forward_backtest.py"):
        history_evidence.append("Deterministic walk-forward evaluator, runner and tests exist")
        if "next" in content("walk_forward_backtest.py").lower() and "UNRESOLVED" in content("walk_forward_backtest.py"):
            history_evidence.append("Walk-forward implementation includes next-candle execution and unresolved-trade handling")
    else:
        history_gaps.append("Walk-forward evaluator, runner or tests are missing")
    if history_audit and history_workflow and "1h_90d" in history_audit and "4h_90d" in history_audit:
        history_evidence.append("Target-specific Toobit Futures archive integrity and 21d/84d/90d coverage audit is automated")
    if history_gate and history_gate_test and "check_backtest_archive_readiness.py" in content(".github/workflows/paper-walk-forward-backtest.yml"):
        history_evidence.append("PAPER backtests are gated by tested, target-specific freshness and contiguous-coverage checks")
    if isinstance(market_history_report, dict):
        ready_targets = market_history_report.get("ready_targets", [])
        history_evidence.append(
            "Latest local Futures archive audit: "
            + str(market_history_report.get("overall_status") or "UNKNOWN")
            + "; auxiliary targets ready: "
            + ", ".join(str(item) for item in ready_targets)
        )
        for feed in market_history_report.get("feeds", []):
            if not isinstance(feed, dict):
                continue
            history_evidence.append(
                f'{feed.get("market", "unknown")} {feed.get("interval", "unknown")}: '
                f'{feed.get("coverage_days", 0)} days, '
                f'{feed.get("freshness_status", "UNKNOWN")} freshness, '
                f'{feed.get("gap_count", 0)} gaps'
            )
        if not market_history_report.get("all_targets_ready", False):
            pending = [
                str(name) for name, result in (market_history_report.get("targets") or {}).items()
                if isinstance(result, dict) and not result.get("auxiliary_archive_ready", False)
            ]
            history_gaps.append(
                "Auxiliary history targets remain incomplete: "
                + ", ".join(pending or ["90-day multi-regime holdout"])
            )
    else:
        history_gaps.append("Latest Futures archive integrity report was not supplied; current contiguous coverage cannot be certified")
    history_gaps.append("Auxiliary archive readiness is not a full historical backtest; main-timeframe history, funding completeness and out-of-sample results still require separate validation")
    pillars["historical_validation"] = _pillar("IMPLEMENTED_COVERAGE_PENDING" if history_evidence else "MISSING", history_evidence, history_gaps)

    # 5. Strategy independence: count strategy families, but do not assume independence.
    strategy = content("strategy_engine.py")
    regime = content("strategy_regime_engine.py")
    strategy_evidence = []
    strategy_gaps = []
    if strategy and regime:
        strategy_evidence.append("Multi-family strategy engine and regime-aware filter exist")
    else:
        strategy_gaps.append("Strategy or regime engine is missing")
    ablation_files = [p for p in relative if p == "strategy_ablation.py" or "strategy_independence" in p.lower()]
    if ablation_files:
        strategy_evidence.append("Leave-one-strategy-out score ablation diagnostics and tests exist: " + ", ".join(ablation_files[:8]))
    else:
        strategy_gaps.append("No dedicated leave-one-strategy-out evaluation was found")
    if has("feature_dependence_audit.py") and has("tests/test_feature_dependence_audit.py"):
        strategy_evidence.append("Pairwise-complete Pearson/Spearman feature-dependence audit and tests exist")
    else:
        strategy_gaps.append("Feature-level correlation audit or tests are missing")
    strategy_gaps.append("Feature and strategy ablation still need to run on aligned out-of-sample Futures history; diagnostic tools do not establish predictive edge")
    strategy_status = "ABLATION_TOOLS_READY" if strategy_evidence else "MISSING"
    pillars["strategy_independence"] = _pillar(strategy_status, strategy_evidence, strategy_gaps)

    # 6. Market isolation: legacy spot files are reported, never deleted by this audit.
    spot_files = [p for p in relative if "spot" in p.lower() and p.lower().endswith((".csv", ".parquet", ".json"))]
    production_refs = []
    for path in relative:
        if (not path.endswith(".py") or path.startswith("tests/")
                or path == "professional_quality_audit.py"):
            continue
        source = content(path)
        if re.search(r"BTC_USDT_SPOT|market_history/[^\s\"']*SPOT|SPOT_MARKET_HISTORY", source, re.IGNORECASE):
            production_refs.append(path)
    market = content("market_data.py")
    spot_quarantine_test = content("tests/test_legacy_spot_archive_quarantine.py")
    isolation_evidence = []
    isolation_gaps = []
    if "require_perpetual_market_config" in market and "TOOBIT_PERPETUAL" in market and "USDT_PERPETUAL" in market:
        isolation_evidence.append("Market data layer enforces approved Toobit USDT perpetual configuration")
    else:
        isolation_gaps.append("Exact Toobit USDT perpetual source guard was not found")
    if spot_files:
        isolation_evidence.append(f"{len(spot_files)} legacy Spot archive files detected and listed for quarantine review")
        if spot_quarantine_test and "load_archived_low_timeframe_candles" in spot_quarantine_test:
            isolation_evidence.append("Regression tests prove the Futures backtest loader ignores legacy Spot archive directories")
            isolation_gaps.append("Legacy Spot files remain in the repository; removal or relocation requires a separate data-retention review")
        else:
            isolation_gaps.append("Legacy Spot archives remain in repository; prove no reader consumes them before removal")
    if production_refs:
        isolation_gaps.append("Potential Spot references in production Python files: " + ", ".join(production_refs[:12]))
    else:
        isolation_evidence.append("No direct legacy Spot archive reference found in production Python source by static scan")
    pillars["market_data_isolation"] = _pillar("REVIEW_REQUIRED" if isolation_gaps else "GUARDED", isolation_evidence, isolation_gaps)

    # 7. Actions supply-chain: report immutable refs and least-privilege declarations.
    workflow_paths = [p for p in relative if p.startswith(".github/workflows/") and p.endswith((".yml", ".yaml"))]
    action_refs = []
    unpinned = []
    workflows_without_permissions = []
    for path in workflow_paths:
        source = content(path)
        for ref in ACTION_REF.findall(source):
            item = {"workflow": path, "reference": ref}
            action_refs.append(item)
            if not SHA_REF.match(ref):
                unpinned.append(item)
        if not re.search(r"^permissions:[ \t]*(?:\r?\n|$)", source, re.MULTILINE):
            workflows_without_permissions.append(path)
    security_evidence = [
        f"Scanned {len(workflow_paths)} workflow files and {len(action_refs)} action references",
        f"{len(action_refs) - len(unpinned)} action references use full 40-character commit SHAs",
    ]
    security_gaps = []
    if unpinned:
        security_gaps.append(f"{len(unpinned)} action references are tag/branch pinned or otherwise not immutable")
    if workflows_without_permissions:
        security_gaps.append("Workflows without explicit top-level permissions: " + ", ".join(workflows_without_permissions[:12]))
    pillars["actions_supply_chain"] = _pillar("HARDENING_REQUIRED" if security_gaps else "GUARDED", security_evidence, security_gaps)

    all_gaps = sum(len(item["gaps"]) for item in pillars.values())
    return {
        "audit_name": "FANDOGH_ULTIMATE_AI_SEVEN_PILLAR_QUALITY_AUDIT",
        "schema_version": 1,
        "mode": "READ_ONLY_PAPER_ONLY",
        "overall_status": "NOT_PRODUCTION_READY" if all_gaps else "REVIEW_REQUIRED",
        "pillar_count": len(pillars),
        "gap_count": all_gaps,
        "pillars": pillars,
        "supply_chain": {
            "workflow_count": len(workflow_paths),
            "action_reference_count": len(action_refs),
            "unpinned_references": unpinned,
            "workflows_without_explicit_permissions": workflows_without_permissions,
        },
        "market_isolation": {
            "legacy_spot_archive_file_count": len(spot_files),
            "legacy_spot_archive_sample": spot_files[:20],
            "potential_production_spot_references": production_refs,
        },
        "runtime_evidence": {
            "market_history_archive": market_history_report,
            "orderbook_archive": orderbook_report,
        },
        "safety": {
            "live_trading_enabled": False,
            "exchange_order_submission": False,
            "automatic_patch_application": False,
            "automatic_merge": False,
            "automatic_rollback": False,
        },
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", default=".", help="Repository root to audit")
    parser.add_argument("--output", help="Optional JSON output path")
    args = parser.parse_args()
    report = audit_repository(args.root)
    rendered = json.dumps(report, indent=2, sort_keys=True) + "\n"
    if args.output:
        Path(args.output).write_text(rendered, encoding="utf-8")
    else:
        print(rendered, end="")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
