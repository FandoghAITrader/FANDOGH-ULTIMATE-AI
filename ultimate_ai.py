
import logging
import os
import math
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation

import pandas as pd

from market_data import (
    fetch_market_data,
    INTERVALS,
    TIMEFRAME_MAX_AGE_MINUTES,
)
from indicators import TechnicalIndicators
from strategy_engine import StrategyEngine
from signal_engine import SignalEngine
from signal_validator import SignalValidator
from market_intelligence import MarketIntelligence
from market_regime_engine import MarketRegimeEngine
from regime_consensus_engine import RegimeConsensusEngine
from market_stress_engine import MarketStressEngine
from cross_market_stress_engine import CrossMarketStressEngine
from global_macro_event_monitor import GlobalMacroEventMonitor
from global_crisis_news_monitor import GlobalCrisisNewsMonitor
from strategy_regime_engine import (
    FakeBreakoutFilter,
    StrategyRegimeAdapter,
)
from liquidity_engine import LiquidityEngine
from order_block_engine import OrderBlockEngine
from multi_timeframe import MultiTimeframeAnalyzer
from risk_engine import RiskEngine
from position_sizing import calculate_position_size
from entry_price_guard import resolve_entry_price
from performance_engine import PerformanceEngine
from paper_metrics import PaperMetrics
from daily_loss_guard import DailyPaperLossGuard
from adaptive_risk_budget import AdaptiveRiskBudget
from decision_engine import DecisionEngine
from signal_policy import (
    MIN_SIGNAL_SCORE as SHARED_MIN_SIGNAL_SCORE,
    FOUR_HOUR_MIN_SIGNAL_SCORE,
    ONE_HOUR_MIN_VALID_TIMEFRAMES,
    FOUR_HOUR_MIN_VALID_TIMEFRAMES,
)
from telegram_bot import TelegramBot
from opportunity_audit import OpportunityAudit
from paper_funding_reconciler import reconcile_closed_futures
from execution_cost_engine import ExecutionCostEngine
from opportunity_assessment import OpportunityAssessmentEngine
from paper_research_coordinator import PaperResearchCoordinator
from instrument_review_diagnostics import audit_instrument_consistency


logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
)

logger = logging.getLogger("FANDOGH_ULTIMATE_AI")


class UltimateAI:

    MARKETS = ("BTC/USD", "XAU/USD")

    # Independent signal horizons. 15m remains a trigger/legacy evaluation feed.
    MAIN_TIMEFRAME = "15m"
    ENTRY_TIMEFRAME = "15m"
    SIGNAL_TIMEFRAMES = ("4h", "1h")
    SUPPORTED_ANALYSIS_TIMEFRAMES = ("4h", "1h", "15m")
    TIMEFRAME_ENTRY_MAP = {"4h": "1h", "1h": "15m", "15m": "15m"}
    TIMEFRAME_TRIGGER_MAP = {"4h": "15m", "1h": "5m", "15m": "5m"}
    FOUR_HOUR_MIN_SIGNAL_SCORE = FOUR_HOUR_MIN_SIGNAL_SCORE
    ONE_HOUR_MIN_VALID_TIMEFRAMES = ONE_HOUR_MIN_VALID_TIMEFRAMES
    FOUR_HOUR_MIN_VALID_TIMEFRAMES = FOUR_HOUR_MIN_VALID_TIMEFRAMES

    MAX_DATA_AGE_MINUTES = 20.0

    PAPER_INTERVAL_MS = 300_000

    MIN_SIGNAL_SCORE = SHARED_MIN_SIGNAL_SCORE
    SIGNAL_COOLDOWN_MINUTES = 15

    MIN_VALID_TIMEFRAMES = 2
    MIN_STRATEGY_VOTES = 1

    PAPER_BALANCE = 1000.0
    # Total reserved stop-loss risk across OPEN and REVIEW_REQUIRED paper positions.
    # Increased to 5% for PAPER capacity only; per-trade risk remains capped separately.
    MAX_AGGREGATE_RISK_PERCENT = 5.0
    # Stop creating new PAPER entries after realized UTC-day losses reach 2%.
    DAILY_LOSS_LIMIT_PERCENT = 2.0

    REQUIRED_COLUMNS = (
        "open",
        "high",
        "low",
        "close",
        "volume",
    )

    def __init__(self, performance_filename="performance.json", telegram=None):

        # Keep live Telegram delivery as the default. Offline analysis tools
        # may inject a no-op transport so they never need bot credentials.
        self.telegram = telegram if telegram is not None else TelegramBot()
        self.opportunity_audit = OpportunityAudit()

        self.strategy_engine = StrategyEngine()
        self.signal_engine = SignalEngine()
        self.validator = SignalValidator()

        self.market_intelligence = MarketIntelligence()
        self.market_stress_engine = MarketStressEngine(require_live_context=True)
        self.regime_consensus_engine = RegimeConsensusEngine()
        self.cross_market_stress_engine = CrossMarketStressEngine()
        self.global_macro_monitor = GlobalMacroEventMonitor()
        self.global_crisis_monitor = GlobalCrisisNewsMonitor()
        self.liquidity_engine = LiquidityEngine()
        self.order_block_engine = OrderBlockEngine()

        self.multi_timeframe = MultiTimeframeAnalyzer()
        self.risk_engine = RiskEngine()

        self.decision_engine = DecisionEngine(
            minimum_strategy_votes=self.MIN_STRATEGY_VOTES,
            minimum_timeframe_votes=self.MIN_VALID_TIMEFRAMES,
        )

        self.performance = PerformanceEngine(
            filename=performance_filename
        )

    @staticmethod
    def log_strategy_diagnostics(market, strategy):

        if not isinstance(strategy, dict):
            logger.warning(
                "%s | STRATEGY DIAGNOSTICS | invalid output",
                market,
            )
            return

        logger.info(
            "%s | STRATEGY TOTAL | signal=%s long_score=%s "
            "short_score=%s long_votes=%s short_votes=%s",
            market,
            strategy.get("signal"),
            strategy.get("long_score"),
            strategy.get("short_score"),
            strategy.get("long_votes"),
            strategy.get("short_votes"),
        )

        results = strategy.get("strategies", [])

        if not isinstance(results, list):
            logger.warning(
                "%s | STRATEGY DIAGNOSTICS | results is not a list",
                market,
            )
            return

        for item in results:

            if not isinstance(item, dict):
                logger.warning(
                    "%s | STRATEGY DIAGNOSTICS | invalid item=%s",
                    market,
                    item,
                )
                continue

            logger.info(
                "%s | STRATEGY VOTE | name=%s direction=%s "
                "long_score=%s short_score=%s reason=%s",
                market,
                item.get("name", "UNKNOWN"),
                item.get("direction", "UNKNOWN"),
                item.get("long_score", "N/A"),
                item.get("short_score", "N/A"),
                item.get("reason", item.get("reasons", "N/A")),
            )

    @staticmethod
    def log_decision_diagnostics(market, decision):

        if not isinstance(decision, dict):
            logger.warning(
                "%s | DECISION DIAGNOSTICS | invalid output",
                market,
            )
            return

        logger.info(
            "%s | DECISION SUMMARY | direction=%s analytical_direction=%s "
            "status=%s confidence=%s long_score=%s short_score=%s",
            market,
            decision.get("direction"),
            decision.get("analytical_direction"),
            decision.get("status"),
            decision.get("confidence"),
            decision.get("long_score"),
            decision.get("short_score"),
        )

        reasons = decision.get("reasons", [])

        if isinstance(reasons, (list, tuple)):
            for reason in reasons:
                logger.info(
                    "%s | DECISION REASON | %s",
                    market,
                    reason,
                )
        elif reasons:
            logger.info(
                "%s | DECISION REASON | %s",
                market,
                reasons,
            )

        breakdown = decision.get("score_breakdown", {})

        if isinstance(breakdown, dict):
            for name, details in breakdown.items():
                logger.info(
                    "%s | SCORE COMPONENT | %s=%s",
                    market,
                    name,
                    details,
                )

    @staticmethod
    def valid_number(value):

        if isinstance(value, bool) or value is None:
            return False

        try:
            return math.isfinite(float(value))
        except (TypeError, ValueError, OverflowError):
            return False

    @classmethod
    def normalize_candles(cls, candles):

        if isinstance(candles, pd.DataFrame):
            df = candles.copy()

        elif isinstance(candles, (list, tuple)):
            df = pd.DataFrame(candles)

        else:
            raise ValueError("Invalid candle collection")

        df.columns = [
            str(column).strip().lower()
            for column in df.columns
        ]

        missing = [
            column
            for column in cls.REQUIRED_COLUMNS
            if column not in df.columns
        ]

        if missing:
            raise ValueError(
                "Missing candle columns: "
                + ", ".join(missing)
            )

        for column in cls.REQUIRED_COLUMNS:
            df[column] = pd.to_numeric(
                df[column],
                errors="coerce",
            )

        df = df.dropna(
            subset=list(cls.REQUIRED_COLUMNS)
        ).copy()

        if len(df) < 250:
            raise ValueError(
                f"At least 250 valid {cls.MAIN_TIMEFRAME} candles are required"
            )

        numeric = df[
            list(cls.REQUIRED_COLUMNS)
        ].to_numpy(dtype=float)

        if not all(
            math.isfinite(float(value))
            for value in numeric.flatten()
        ):
            raise ValueError("Non-finite candle values")

        if (
            df[["open", "high", "low", "close"]] <= 0
        ).any().any():
            raise ValueError("Invalid OHLC prices")

        if (df["volume"] < 0).any():
            raise ValueError("Negative candle volume")

        invalid = (
            (df["high"] < df["low"])
            | (df["high"] < df["open"])
            | (df["high"] < df["close"])
            | (df["low"] > df["open"])
            | (df["low"] > df["close"])
        )

        if invalid.any():
            raise ValueError("Invalid OHLC candle structure")

        if "time" in df.columns:

            df["time"] = pd.to_numeric(
                df["time"],
                errors="coerce",
            )

            df = df.dropna(subset=["time"])

            df = (
                df.sort_values("time")
                .drop_duplicates("time", keep="last")
            )

        if len(df) < 250:
            raise ValueError("Insufficient unique candles")

        return df.reset_index(drop=True)

    @staticmethod
    def parse_datetime(value):

        if not value:
            return None

        try:
            result = datetime.fromisoformat(
                str(value).replace("Z", "+00:00")
            )

            if result.tzinfo is None:
                result = result.replace(
                    tzinfo=timezone.utc
                )

            return result.astimezone(timezone.utc)

        except (TypeError, ValueError, OverflowError):
            return None

    def existing_active_signal(self, market):

        records = self.performance.records_snapshot()

        for record in records:

            if (
                isinstance(record, dict)
                and record.get("market") == market
                and record.get("status") in (
                    "OPEN",
                    "REVIEW_REQUIRED",
                )
            ):
                return True

        return False

    @staticmethod
    def exchange_rules_available_for_candidate(trading_rules, watch_only=False):
        """WATCH ONLY has no order quantity, so exchange lot rules are not required."""
        if watch_only:
            return True
        return isinstance(trading_rules, dict)

    def portfolio_risk_budget(self):
        """Return a fail-closed risk budget using all unresolved paper positions."""
        self._last_portfolio_budget_block_reason = "PORTFOLIO_RISK_STATE_UNAVAILABLE"
        try:
            records = self.performance.records_snapshot()
        except Exception:
            logger.exception("Portfolio risk snapshot unavailable; rejecting new signal")
            return None

        aggregate_cap = (
            float(self.PAPER_BALANCE)
            * float(self.MAX_AGGREGATE_RISK_PERCENT) / 100.0
        )
        per_trade_cap = (
            float(self.PAPER_BALANCE)
            * float(self.risk_engine.max_risk_percent) / 100.0
        )
        if (
            not self.valid_number(aggregate_cap)
            or aggregate_cap <= 0
            or not self.valid_number(per_trade_cap)
            or per_trade_cap <= 0
        ):
            self._last_portfolio_budget_block_reason = "INVALID_PORTFOLIO_RISK_CONFIGURATION"
            return None

        active_reserved = 0.0
        open_reserved = 0.0
        review_required_reserved = 0.0
        open_count = 0
        review_required_count = 0
        active_positions = []
        for record in records:
            if (
                not isinstance(record, dict)
                or record.get("status") not in ("OPEN", "REVIEW_REQUIRED")
            ):
                continue

            position_size = record.get("position_size")
            if not isinstance(position_size, dict):
                logger.error(
                    "Portfolio risk unavailable: active record %s has no position sizing",
                    record.get("id"),
                )
                self._last_portfolio_budget_block_reason = "ACTIVE_POSITION_RISK_METADATA_UNAVAILABLE"
                return None

            reserved = position_size.get("risk_budget")
            estimated_loss = position_size.get("estimated_stop_loss")
            if (
                not self.valid_number(reserved)
                or float(reserved) <= 0
                or not self.valid_number(estimated_loss)
                or float(estimated_loss) <= 0
                or float(estimated_loss) > float(reserved) + 1e-8
            ):
                logger.error(
                    "Portfolio risk unavailable: active record %s has invalid risk metadata",
                    record.get("id"),
                )
                self._last_portfolio_budget_block_reason = "ACTIVE_POSITION_RISK_METADATA_INVALID"
                return None

            reserved = float(reserved)
            active_reserved += reserved
            if record.get("status") == "OPEN":
                open_reserved += reserved
                open_count += 1
            else:
                review_required_reserved += reserved
                review_required_count += 1
            market_context = record.get("market_context")
            if not isinstance(market_context, dict):
                market_context = {}
            active_positions.append({
                "id": record.get("id"),
                "market": record.get("market", "UNKNOWN"),
                "timeframe": record.get("timeframe", "15m"),
                "direction": record.get("direction", "UNKNOWN"),
                "status": record.get("status"),
                "risk_reserved": round(reserved, 4),
                "estimated_stop_loss": round(float(estimated_loss), 4),
                "created_at": record.get("created_at"),
                "evaluation_status": record.get("evaluation_status"),
                "review_reason": record.get("review_reason"),
                "context_data_source": market_context.get("data_source"),
                "context_contract_symbol": market_context.get("contract_symbol"),
                "context_instrument_type": market_context.get("instrument_type"),
                "position_symbol": position_size.get("symbol"),
                "position_instrument_type": position_size.get("instrument_type"),
                "position_quantity_unit": position_size.get("quantity_unit"),
                "position_sizing_mode": position_size.get("sizing_mode"),
                "position_contract_multiplier": position_size.get("contract_multiplier"),
                "entry": record.get("entry"),
                "stop_loss": record.get("stop_loss"),
                "take_profits": list(record.get("take_profits", []))
                if isinstance(record.get("take_profits"), list) else None,
                "highest_target_hit": record.get("highest_target_hit", 0),
                "last_evaluated_candle_time": record.get(
                    "last_evaluated_candle_time"
                ),
                "ambiguous_candle_time": record.get("ambiguous_candle_time"),
            })

        logger.info(
            "PORTFOLIO RISK SNAPSHOT | active_positions=%d reserved=%.4f cap=%.4f "
            "open_count=%d open_reserved=%.4f "
            "review_required_count=%d review_required_reserved=%.4f",
            len(active_positions),
            active_reserved,
            aggregate_cap,
            open_count,
            open_reserved,
            review_required_count,
            review_required_reserved,
        )
        for position in active_positions:
            logger.info(
                "PORTFOLIO RISK POSITION | id=%s market=%s timeframe=%s "
                "direction=%s status=%s reserved=%.4f stop_risk=%.4f "
                "created_at=%s evaluation=%s review_reason=%s "
                "context_source=%s context_symbol=%s context_type=%s "
                "position_symbol=%s position_type=%s quantity_unit=%s "
                "sizing_mode=%s contract_multiplier=%s "
                "entry=%s stop=%s targets=%s highest_tp=%s "
                "last_eval_candle=%s ambiguous_candle=%s",
                position["id"],
                position["market"],
                position["timeframe"],
                position["direction"],
                position["status"],
                position["risk_reserved"],
                position["estimated_stop_loss"],
                position["created_at"],
                position["evaluation_status"],
                position["review_reason"],
                position["context_data_source"],
                position["context_contract_symbol"],
                position["context_instrument_type"],
                position["position_symbol"],
                position["position_instrument_type"],
                position["position_quantity_unit"],
                position["position_sizing_mode"],
                position["position_contract_multiplier"],
                position["entry"],
                position["stop_loss"],
                position["take_profits"],
                position["highest_target_hit"],
                position["last_evaluated_candle_time"],
                position["ambiguous_candle_time"],
            )

        remaining = aggregate_cap - active_reserved
        available = min(per_trade_cap, remaining)
        if available <= 0.005:
            self._last_portfolio_budget_block_reason = "AGGREGATE_RISK_CAP_REACHED"
            logger.info(
                "No portfolio risk budget remains: active=%.4f cap=%.4f "
                "open_count=%d open_reserved=%.4f "
                "review_required_count=%d review_required_reserved=%.4f",
                active_reserved,
                aggregate_cap,
                open_count,
                open_reserved,
                review_required_count,
                review_required_reserved,
            )
            return None

        self._last_portfolio_budget_block_reason = None
        return {
            "active_reserved": round(active_reserved, 4),
            "open_reserved": round(open_reserved, 4),
            "review_required_reserved": round(review_required_reserved, 4),
            "open_count": open_count,
            "review_required_count": review_required_count,
            "aggregate_cap": aggregate_cap,
            "available": round(available, 2),
            "active_positions": active_positions,
        }

    def cooldown_block_reason(self, market, candle_time, timeframe=None):

        timeframe = timeframe or self.MAIN_TIMEFRAME
        now = datetime.now(timezone.utc)
        cooldown_seconds = self.SIGNAL_COOLDOWN_MINUTES * 60
        candle_timestamp = (
            PerformanceEngine.timestamp_ms(candle_time)
            if candle_time is not None else None
        )
        candle_key = str(candle_time) if candle_time is not None else None

        records = self.performance.records_snapshot()
        for record in records:
            if (
                not isinstance(record, dict)
                or record.get("market") != market
                or str(record.get("timeframe", "15m")).strip().lower() != str(timeframe).strip().lower()
            ):
                continue

            stored_candle = record.get("signal_candle_time")
            if stored_candle is not None:
                stored_timestamp = PerformanceEngine.timestamp_ms(stored_candle)
                if (
                    candle_timestamp is not None
                    and stored_timestamp is not None
                    and stored_timestamp == candle_timestamp
                ):
                    return (
                        "SAME_CANDLE"
                        f" | record_id={record.get('id', 'unknown')}"
                        f" | status={record.get('status', 'unknown')}"
                        f" | candle={stored_candle}"
                    )
                if (
                    candle_timestamp is None
                    and candle_key is not None
                    and str(stored_candle) == candle_key
                ):
                    return (
                        "SAME_CANDLE"
                        f" | record_id={record.get('id', 'unknown')}"
                        f" | status={record.get('status', 'unknown')}"
                        f" | candle={stored_candle}"
                    )

            created = self.parse_datetime(record.get("created_at"))
            if created is None:
                continue
            age = (now - created).total_seconds()
            if -60 <= age < cooldown_seconds:
                return (
                    "RECENT_SIGNAL_COOLDOWN"
                    f" | record_id={record.get('id', 'unknown')}"
                    f" | status={record.get('status', 'unknown')}"
                    f" | age_seconds={age:.1f}"
                    f" | cooldown_seconds={cooldown_seconds}"
                    f" | created_at={record.get('created_at')}"
                )
        return None

    def is_in_cooldown(self, market, candle_time, timeframe=None):
        return self.cooldown_block_reason(
            market, candle_time, timeframe=timeframe
        ) is not None

    @staticmethod
    def safe_component(engine, candles, name):

        try:

            result = engine.analyze(candles)

            if not isinstance(result, dict):
                raise ValueError("Invalid component output")

            return result

        except Exception:

            logger.exception(
                "%s analysis failed",
                name,
            )

            return {
                "status": "ERROR",
                "reasons": [name + " analysis failed"],
            }

    @classmethod
    def validate_risk_output(cls, risk, direction, tick_size):

        if not isinstance(risk, dict):
            return False

        if direction not in ("LONG", "SHORT"):
            return False

        if risk.get("mode") != "PAPER_ONLY":
            return False

        if risk.get("direction") != direction:
            return False

        if not cls.valid_number(tick_size):
            return False

        try:
            tick = Decimal(str(tick_size))

            if not tick.is_finite() or tick <= 0:
                return False

            risk_tick = Decimal(str(risk.get("tick_size")))

            if (
                not risk_tick.is_finite()
                or risk_tick != tick
            ):
                return False

            precision = risk.get("price_precision")

            if (
                isinstance(precision, bool)
                or not isinstance(precision, int)
                or not 0 <= precision <= 10
            ):
                return False

            entry = Decimal(str(risk.get("entry")))
            stop = Decimal(str(risk.get("stop_loss")))
            distance = Decimal(str(risk.get("risk_distance")))

            targets_raw = risk.get("take_profits")

            if (
                not isinstance(targets_raw, list)
                or len(targets_raw) != 3
            ):
                return False

            targets = [
                Decimal(str(value))
                for value in targets_raw
            ]

            values = [entry, stop, distance, *targets]

            if not all(
                value.is_finite() and value > 0
                for value in values
            ):
                return False

            prices = [entry, stop, *targets]

            for price in prices:
                if price % tick != 0:
                    return False

            if direction == "LONG":

                if not 0 < stop < entry:
                    return False

                if not (
                    entry < targets[0]
                    < targets[1]
                    < targets[2]
                ):
                    return False

            else:

                if not stop > entry:
                    return False

                if not (
                    entry > targets[0]
                    > targets[1]
                    > targets[2] > 0
                ):
                    return False

            actual_distance = abs(entry - stop)

            rounding_unit = Decimal(1).scaleb(-precision)

            tolerance = (
                tick / Decimal("2")
                + rounding_unit / Decimal("2")
            )

            if abs(actual_distance - distance) > tolerance:
                return False

            return True

        except (
            InvalidOperation,
            TypeError,
            ValueError,
            OverflowError,
        ):
            return False

    @staticmethod
    def validate_entry_confirmation(
        proposed_direction, timeframe_results, market=None,
        entry_timeframe="15m", trigger_timeframe="5m",
        reversal_context=None,
    ):
        """
        Validate the 15m setup and 5m trigger.

        A normal 15m continuation requires price on the trend side of EMA20.
        A 15m pullback is allowed only after the 5m timeframe confirms a
        same-direction recovery across its EMA20.

        Diagnostic logging is observational only; it does not alter decisions.
        """
        if proposed_direction not in ("LONG", "SHORT"):
            return False, "INVALID_DIRECTION"

        if not isinstance(timeframe_results, dict):
            return False, "INVALID_TIMEFRAME_RESULTS"

        def describe_timeframe(name):
            item = timeframe_results.get(name)
            if not isinstance(item, dict):
                return "missing"
            trend = item.get("trend", "UNKNOWN")
            position = item.get("price_position", "UNKNOWN")
            pullback = item.get("is_pullback", "UNKNOWN")
            return (
                f"trend={trend},position={position},"
                f"pullback={pullback}"
            )

        logger.info(
            "%s: ENTRY CONTEXT | proposed=%s | 4h[%s] | 1h[%s] | "
            "15m[%s] | 5m[%s]",
            market or "UNKNOWN_MARKET",
            proposed_direction,
            describe_timeframe("4h"),
            describe_timeframe("1h"),
            describe_timeframe("15m"),
            describe_timeframe("5m"),
        )

        entry = timeframe_results.get(entry_timeframe)
        if not isinstance(entry, dict):
            return False, f"MISSING_{entry_timeframe.upper()}_ENTRY_DATA"

        expected_trend = (
            "BULLISH" if proposed_direction == "LONG" else "BEARISH"
        )
        expected_position = (
            "ABOVE_EMA20" if proposed_direction == "LONG" else "BELOW_EMA20"
        )

        entry_trend = str(entry.get("trend", "")).upper()
        if entry_trend != expected_trend:
            context = reversal_context if isinstance(reversal_context, dict) else {}
            structure = context.get("structure")
            liquidity = context.get("liquidity")
            if not isinstance(structure, dict) or not isinstance(liquidity, dict):
                return False, f"{entry_timeframe.upper()}_DIRECTION_NOT_CONFIRMED"

            expected_event = (
                "CHOCH_BULLISH" if proposed_direction == "LONG"
                else "CHOCH_BEARISH"
            )
            expected_sweep = (
                "LOW_SWEEP" if proposed_direction == "LONG"
                else "HIGH_SWEEP"
            )
            structure_event = str(
                structure.get("structure_event", "")
            ).upper()
            structure_sweep = str(
                structure.get("liquidity_sweep", "")
            ).upper()
            liquidity_sweep = str(
                liquidity.get("liquidity_sweep", "")
            ).upper()
            trigger = timeframe_results.get(trigger_timeframe)
            if not isinstance(trigger, dict):
                return False, f"MISSING_{trigger_timeframe.upper()}_REVERSAL_TRIGGER"

            trigger_trend = str(trigger.get("trend", "")).upper()
            trigger_position = str(
                trigger.get("price_position", "")
            ).upper()
            trigger_confirmed = (
                trigger_trend == expected_trend
                and trigger_position == expected_position
                and trigger.get("is_pullback") is not True
            )
            if (
                structure_event == expected_event
                and structure_sweep == expected_sweep
                and liquidity_sweep == expected_sweep
                and trigger_confirmed
            ):
                return (
                    True,
                    f"{entry_timeframe.upper()}_REVERSAL_CONFIRMED_BY_"
                    f"{expected_event}_AND_{expected_sweep}_AND_"
                    f"{trigger_timeframe.upper()}",
                )
            return False, f"{entry_timeframe.upper()}_REVERSAL_EVIDENCE_INCOMPLETE"

        entry_position = str(
            entry.get("price_position", "")
        ).upper()
        is_pullback = entry.get("is_pullback") is True

        if not is_pullback:
            if entry_position != expected_position:
                return False, f"{entry_timeframe.upper()}_PRICE_POSITION_NOT_CONFIRMED"
            return True, f"{entry_timeframe.upper()}_CONTINUATION_CONFIRMED"

        trigger = timeframe_results.get(trigger_timeframe)
        if not isinstance(trigger, dict):
            return False, f"MISSING_{trigger_timeframe.upper()}_PULLBACK_TRIGGER"

        trigger_trend = str(trigger.get("trend", "")).upper()
        trigger_position = str(
            trigger.get("price_position", "")
        ).upper()

        if (
            trigger_trend != expected_trend
            or trigger_position != expected_position
            or trigger.get("is_pullback") is True
        ):
            return False, f"{trigger_timeframe.upper()}_PULLBACK_RECOVERY_NOT_CONFIRMED"

        return True, f"{entry_timeframe.upper()}_PULLBACK_CONFIRMED_BY_{trigger_timeframe.upper()}"

    @staticmethod
    def resolve_signal_candle_time(main_candles, timeframe_data, timeframe="15m"):
        """Use the signal timeframe closed candle as the duplicate key."""
        if isinstance(timeframe_data, dict):
            entry_candles = timeframe_data.get(timeframe)
            if (
                isinstance(entry_candles, (list, tuple))
                and entry_candles
                and isinstance(entry_candles[-1], dict)
            ):
                entry_time = entry_candles[-1].get("time")
                if entry_time is not None:
                    return entry_time

        if hasattr(main_candles, "columns") and "time" in main_candles.columns:
            if not main_candles.empty:
                return main_candles["time"].iloc[-1]

        return None

    def build_replay_plan(self, market, direction, item, candle_time,
                          indicators=None, timeframe_results=None):
        """Build a counterfactual plan only when all exchange and level inputs are verified."""
        try:
            if market not in self.MARKETS or direction not in ("LONG", "SHORT"):
                return None
            if not isinstance(indicators, dict) or not isinstance(timeframe_results, dict):
                return None
            if item.get("data_source") != "TOOBIT_PERPETUAL":
                return None
            expected_symbol = {
                "BTC/USD": "BTC-SWAP-USDT",
                "XAU/USD": "XAU-SWAP-USDT",
            }[market]
            rules = item.get("trading_rules")
            if (
                not isinstance(rules, dict)
                or item.get("source_symbol") != expected_symbol
                or rules.get("symbol") != expected_symbol
                or rules.get("instrument_type") != "USDT_PERPETUAL"
            ):
                return None
            tick_size = item.get("tick_size")
            atr = indicators.get("atr")
            price = indicators.get("price")
            if not self.valid_number(tick_size) or float(tick_size) <= 0:
                return None
            if not self.valid_number(atr) or float(atr) <= 0:
                return None
            if not self.valid_number(price) or float(price) <= 0:
                return None

            timeframe = str(item.get("signal_timeframe") or self.MAIN_TIMEFRAME).lower()
            entry_timeframe = self.TIMEFRAME_ENTRY_MAP.get(timeframe)
            entry_context = timeframe_results.get(entry_timeframe)
            if not isinstance(entry_context, dict):
                return None
            entry = resolve_entry_price(
                main_timeframe_price=price,
                entry_timeframe_result=entry_context,
                atr=atr,
                max_deviation_atr=1.0,
            )
            levels = self.risk_engine.calculate(
                direction=direction,
                entry=entry,
                atr=atr,
                account_balance=self.PAPER_BALANCE,
                tick_size=float(tick_size),
            )
            raw_time = float(candle_time)
            if not math.isfinite(raw_time) or raw_time <= 0:
                return None
            decision_time = int(raw_time if raw_time >= 100_000_000_000 else raw_time * 1000)
            return {
                "opportunity_id": f"{market}|{timeframe}|{direction}|{candle_time}",
                "market": market,
                "direction": direction,
                "timeframe": timeframe,
                "data_source": "TOOBIT_PERPETUAL",
                "instrument_type": "USDT_PERPETUAL",
                "contract_symbol": expected_symbol,
                "decision_time": decision_time,
                "entry": levels["entry"],
                "stop_loss": levels["stop_loss"],
                "take_profits": list(levels["take_profits"]),
                "mode": "PAPER_ONLY",
                "plan_method": "FANDOGH_RISK_ENGINE_ATR_1_5",
            }
        except (KeyError, TypeError, ValueError, OverflowError):
            return None

    def record_opportunity(self, market, direction, item, status, reason,
                           indicators=None, strategy=None, timeframe_results=None,
                           decision=None):
        """Persist directional gate outcomes and eligible replay plans without Telegram noise."""
        try:
            timeframe_results = timeframe_results if isinstance(timeframe_results, dict) else {}
            candle_time = self.resolve_signal_candle_time(
                item.get("candles"), item.get("timeframes", {}),
                item.get("signal_timeframe", self.MAIN_TIMEFRAME),
            )
            context = {
                "price": (indicators or {}).get("price"),
                "adx": (indicators or {}).get("adx"),
                "rsi": (indicators or {}).get("rsi"),
                "atr": (indicators or {}).get("atr"),
                "strategy_votes": (strategy or {}).get("strategies", []),
                "data_age_minutes": item.get("age_minutes"),
                "data_source": item.get("data_source"),
                "long_score": (strategy or {}).get("long_score"),
                "short_score": (strategy or {}).get("short_score"),
                "long_votes": (strategy or {}).get("long_votes"),
                "short_votes": (strategy or {}).get("short_votes"),
                "timeframes": {
                    name: {
                        "trend": value.get("trend"),
                        "price_position": value.get("price_position"),
                        "is_pullback": value.get("is_pullback"),
                    }
                    for name, value in timeframe_results.items()
                    if isinstance(value, dict)
                },
                "decision_status": (decision or {}).get("status"),
                "decision_score": (decision or {}).get("confidence"),
            }
            audit = getattr(self, "opportunity_audit", None)
            if audit is None:
                return
            replay_plan = None
            if (
                isinstance(status, str)
                and (status.startswith("REJECTED_") or status.startswith("SUPPRESSED_"))
                and direction in ("LONG", "SHORT")
                and candle_time is not None
            ):
                replay_plan = self.build_replay_plan(
                    market, direction, item, candle_time,
                    indicators=indicators,
                    timeframe_results=timeframe_results,
                )
            audit.record(
                market, direction, candle_time, status, reason, context,
                timeframe=item.get("signal_timeframe", self.MAIN_TIMEFRAME),
                replay_plan=replay_plan,
            )
        except Exception:
            logger.exception("%s: opportunity audit write failed", market)

    def validate_signal_instrument_context(self, market, item):
        """Fail closed unless a new signal is backed by the exact Toobit perpetual."""
        expected_symbols = {
            "BTC/USD": "BTC-SWAP-USDT",
            "XAU/USD": "XAU-SWAP-USDT",
        }
        expected_symbol = expected_symbols.get(market)
        if expected_symbol is None or not isinstance(item, dict):
            raise ValueError("Unsupported market or invalid instrument context")

        rules = item.get("trading_rules")
        if (
            item.get("data_source") != "TOOBIT_PERPETUAL"
            or item.get("source_symbol") != expected_symbol
            or not isinstance(rules, dict)
            or rules.get("symbol") != expected_symbol
            or rules.get("instrument_type") != "USDT_PERPETUAL"
        ):
            raise ValueError(
                f"{market}: new PAPER signals require the exact Toobit USDT perpetual"
            )

        multiplier = rules.get("contract_multiplier")
        if not self.valid_number(multiplier) or float(multiplier) <= 0:
            raise ValueError(
                f"{market}: Toobit perpetual contract multiplier is missing or invalid"
            )
        return True

    @staticmethod
    def resolve_analysis_entry_price(
        item, main_timeframe_price, entry_timeframe_result, atr, direction
    ):
        """Resolve a reference price without weakening live quote requirements."""
        if isinstance(item, dict) and item.get("paper_backtest_mode") is True:
            # Historical PAPER has no contemporaneous executable order book.
            # Use the latest completed entry-timeframe candle as a reference;
            # WalkForwardBacktester independently enters at the next main
            # candle open and enforces the existing one-ATR gap guard.
            return resolve_entry_price(
                main_timeframe_price=main_timeframe_price,
                entry_timeframe_result=entry_timeframe_result,
                atr=atr,
                max_deviation_atr=1.0,
            )

        # Live PAPER analysis still requires a fresh, direction-aware
        # Toobit bid/ask quote. Never weaken the live execution guard.
        return resolve_entry_price(
            main_timeframe_price=main_timeframe_price,
            entry_timeframe_result=entry_timeframe_result,
            atr=atr,
            max_deviation_atr=1.0,
            direction=direction,
            best_bid=item.get("best_bid") if isinstance(item, dict) else None,
            best_ask=item.get("best_ask") if isinstance(item, dict) else None,
            book_age_seconds=item.get("book_age_seconds") if isinstance(item, dict) else None,
            max_quote_age_seconds=30.0,
        )

    def analyze_market(self, market, item, timeframe=None):

        self.validate_signal_instrument_context(market, item)

        signal_timeframe = str(
            timeframe or item.get("signal_timeframe", self.MAIN_TIMEFRAME)
        ).lower()
        if signal_timeframe not in self.SUPPORTED_ANALYSIS_TIMEFRAMES:
            raise ValueError(f"Unsupported signal timeframe: {signal_timeframe}")
        entry_timeframe = self.TIMEFRAME_ENTRY_MAP[signal_timeframe]
        trigger_timeframe = self.TIMEFRAME_TRIGGER_MAP[signal_timeframe]

        candles = self.normalize_candles(
            item.get("candles")
        )

        market_stress = item.get("market_stress", {})

        age = item.get("age_minutes")

        if not self.valid_number(age):
            raise ValueError("Invalid market data age")

        age = float(age)

        if (
            age < 0
            or age > TIMEFRAME_MAX_AGE_MINUTES[signal_timeframe]
        ):
            raise ValueError("Market data is stale")

        indicators = TechnicalIndicators.calculate(
            candles
        )

        strategy = self.strategy_engine.analyze(
            indicators,
            candles,
        )

        # Classify the same validated Toobit Futures candle series before
        # strategy validation so the strategy votes are regime-aware.
        market_regime = MarketRegimeEngine().analyze(
            candles,
            indicators,
        )
        strategy, breakout_validation = FakeBreakoutFilter().apply(
            strategy,
            candles,
            indicators.get("atr") if isinstance(indicators, dict) else None,
        )
        strategy = StrategyRegimeAdapter().apply(
            strategy,
            market_regime,
        )
        logger.info(
            "%s | BREAKOUT VALIDATION | %s",
            market,
            breakout_validation,
        )
        logger.info(
            "%s | STRATEGY REGIME ADAPTATION | %s",
            market,
            strategy.get("strategy_regime", {}) if isinstance(strategy, dict) else {},
        )

        self.log_strategy_diagnostics(market, strategy)

        raw_direction = strategy.get("signal") if isinstance(strategy, dict) else None
        if raw_direction in ("LONG", "SHORT"):
            self.record_opportunity(
                market, raw_direction, item, "STRATEGY_DIRECTION",
                "Directional strategy output before validation",
                indicators=indicators, strategy=strategy,
                timeframe_results=item.get("timeframes"),
            )

        valid, errors = (
            self.validator.validate_with_reasons(
                market,
                indicators,
                strategy,
            )
        )

        if not valid:

            logger.info(
                "%s rejected by validation: %s",
                market,
                errors[:5],
            )
            if raw_direction in ("LONG", "SHORT"):
                self.record_opportunity(
                    market, raw_direction, item, "REJECTED_STRATEGY_VALIDATION",
                    "; ".join(str(error) for error in errors[:5]),
                    indicators=indicators, strategy=strategy,
                    timeframe_results=item.get("timeframes"),
                )
            return None

        strategy_result = self.signal_engine.analyze(
            indicators,
            strategy,
        )

        if not isinstance(strategy_result, dict):
            logger.warning(
                "%s: signal engine returned invalid output",
                market,
            )
            return None

        proposed_direction = strategy_result.get(
            "signal"
        )

        if proposed_direction in ("LONG", "SHORT"):
            self.record_opportunity(
                market, proposed_direction, item, "ANALYTICAL_SETUP",
                "Directional setup produced by strategy engine",
                indicators=indicators, strategy=strategy,
                timeframe_results=item.get("timeframes"),
            )

        if proposed_direction not in ("LONG", "SHORT"):

            logger.info(
                "%s: no directional %s setup; strategy_signal=%s "
                "long_votes=%s short_votes=%s long_score=%s short_score=%s",
                market,
                signal_timeframe,
                strategy.get("signal"),
                strategy.get("long_votes"),
                strategy.get("short_votes"),
                strategy.get("long_score"),
                strategy.get("short_score"),
            )

            return None

        structure = self.safe_component(
            self.market_intelligence,
            candles,
            "Market Intelligence",
        )

        liquidity = self.safe_component(
            self.liquidity_engine,
            candles,
            "Liquidity Engine",
        )

        order_blocks = self.safe_component(
            self.order_block_engine,
            candles,
            "Order Block Engine",
        )

        timeframe_data = item.get("timeframes")

        if not isinstance(timeframe_data, dict):
            logger.warning(
                "%s: missing timeframe data",
                market,
            )
            return None

        mtf = self.multi_timeframe.analyze(
            timeframe_data
        )

        # A HALT blocks every PAPER entry, but read-only directional analysis
        # continues so the rejected setup can be audited and replayed.
        if isinstance(market_stress, dict) and market_stress.get("status") == "HALT":
            logger.warning(
                "%s %s: new PAPER signal blocked by market stress: %s",
                market, signal_timeframe, market_stress.get("reasons", []),
            )
            if proposed_direction in ("LONG", "SHORT"):
                self.record_opportunity(
                    market, proposed_direction, item, "REJECTED_MARKET_STRESS",
                    "; ".join(str(reason) for reason in market_stress.get("reasons", [])),
                    indicators=indicators, strategy=strategy,
                    timeframe_results=mtf.get("timeframes"),
                )
            return None

        cross_market_stress = item.get("cross_market_stress", {})
        if (
            isinstance(cross_market_stress, dict)
            and cross_market_stress.get("status") == "HALT"
        ):
            logger.warning(
                "%s %s: new PAPER signal blocked by synchronized cross-market stress: %s",
                market, signal_timeframe, cross_market_stress.get("reasons", []),
            )
            if proposed_direction in ("LONG", "SHORT"):
                self.record_opportunity(
                    market, proposed_direction, item,
                    "REJECTED_CROSS_MARKET_STRESS",
                    "; ".join(
                        str(reason)
                        for reason in cross_market_stress.get("reasons", [])
                    ),
                    indicators=indicators, strategy=strategy,
                    timeframe_results=mtf.get("timeframes"),
                )
            return None

        if (
            structure.get("status") != "OK"
            or liquidity.get("status") != "OK"
            or order_blocks.get("status") != "OK"
            or mtf.get("status") not in ("OK", "PARTIAL")
        ):

            logger.info(
                "%s: required analysis component unavailable | "
                "structure=%s liquidity=%s order_blocks=%s mtf=%s",
                market,
                structure.get("status"),
                liquidity.get("status"),
                order_blocks.get("status"),
                mtf.get("status"),
            )
            self.record_opportunity(
                market, proposed_direction, item, "REJECTED_COMPONENT",
                "structure=%s liquidity=%s order_blocks=%s mtf=%s" % (
                    structure.get("status"), liquidity.get("status"),
                    order_blocks.get("status"), mtf.get("status"),
                ),
                indicators=indicators, strategy=strategy,
                timeframe_results=mtf.get("timeframes"),
            )
            return None

        valid_timeframes = mtf.get(
            "valid_timeframes",
            0,
        )

        directional_valid_timeframes = mtf.get(
            "directional_valid_timeframes",
            0,
        )

        # Keep the legacy 15m pipeline unchanged. Only the dedicated
        # 1h signal horizon gets the relaxed directional-context minimum.
        if signal_timeframe == "4h":
            required_directional_timeframes = self.FOUR_HOUR_MIN_VALID_TIMEFRAMES
        elif signal_timeframe == "1h":
            required_directional_timeframes = self.ONE_HOUR_MIN_VALID_TIMEFRAMES
        else:
            required_directional_timeframes = self.MIN_VALID_TIMEFRAMES

        if (
            isinstance(directional_valid_timeframes, bool)
            or not isinstance(directional_valid_timeframes, int)
            or directional_valid_timeframes < required_directional_timeframes
        ):
            logger.info(
                "%s: insufficient directional timeframes | received=%s required=%s",
                market,
                directional_valid_timeframes,
                required_directional_timeframes,
            )
            self.record_opportunity(
                market, proposed_direction, item, "REJECTED_TIMEFRAME_SUPPORT",
                "Directional timeframes received=%s required=%s" % (
                    directional_valid_timeframes, required_directional_timeframes,
                ),
                indicators=indicators, strategy=strategy,
                timeframe_results=mtf.get("timeframes"),
            )
            return None

        timeframe_results = mtf.get(
            "timeframes",
            {},
        )

        if not isinstance(timeframe_results, dict):
            logger.warning(
                "%s: invalid multi-timeframe results",
                market,
            )
            return None

        expected_trend = (
            "BULLISH"
            if proposed_direction == "LONG"
            else "BEARISH"
        )

        # 4h/1h are scored as context in DecisionEngine. They no longer
        # veto a valid 15m trigger merely because one higher timeframe
        # is temporarily pointing the other way.

        entry_result = timeframe_results.get(
            entry_timeframe
        )

        if not isinstance(entry_result, dict):
            logger.info(
                "%s: missing %s entry data",
                market,
                entry_timeframe,
            )
            return None

        entry_confirmed, entry_reason = (
            self.validate_entry_confirmation(
                proposed_direction,
                timeframe_results,
                market=market,
                entry_timeframe=entry_timeframe,
                trigger_timeframe=trigger_timeframe,
                reversal_context={
                    "structure": structure,
                    "liquidity": liquidity,
                },
            )
        )

        if not entry_confirmed:
            logger.info(
                "%s: entry confirmation rejected | direction=%s reason=%s",
                market,
                proposed_direction,
                entry_reason,
            )
            self.record_opportunity(
                market, proposed_direction, item, "REJECTED_ENTRY_CONFIRMATION",
                entry_reason, indicators=indicators, strategy=strategy,
                timeframe_results=timeframe_results,
            )
            return None

        logger.info(
            "%s: entry confirmation accepted | direction=%s reason=%s",
            market,
            proposed_direction,
            entry_reason,
        )

        # Market structure direction is scored in DecisionEngine;
        # only unavailable/invalid structure remains a hard data failure.

        decision_indicators = {
            "price": indicators.get("price"),
            "adx": indicators.get("adx"),
            "ema20": indicators.get("ema20"),
            "ema50": indicators.get("ema50"),
            "ema100": indicators.get("ema100"),
            "ema200": indicators.get("ema200"),
            "rsi": indicators.get("rsi"),
            "macd_histogram": indicators.get("macd_hist"),
            "atr": indicators.get("atr"),
            "plus_di": indicators.get("plus_di"),
            "minus_di": indicators.get("minus_di"),
        }

        if any(
            not self.valid_number(value)
            for value in decision_indicators.values()
        ):

            missing = [
                key
                for key, value in decision_indicators.items()
                if not self.valid_number(value)
            ]

            logger.info(
                "%s: missing or invalid decision indicators: %s",
                market,
                missing,
            )

            return None

        decision_structure = dict(structure)

        decision_structure["market_trend"] = (
            structure.get("trend", "UNKNOWN")
        )
        decision_structure["entry_confirmation_reason"] = entry_reason

        decision = self.decision_engine.analyze(
            indicators=decision_indicators,
            strategy=strategy,
            market_structure=decision_structure,
            liquidity=liquidity,
            order_blocks=order_blocks,
            multi_timeframe=mtf,
            market_regime=market_regime,
            minimum_timeframe_votes=(
                self.FOUR_HOUR_MIN_VALID_TIMEFRAMES
                if signal_timeframe == "4h"
                else self.ONE_HOUR_MIN_VALID_TIMEFRAMES
                if signal_timeframe == "1h"
                else self.MIN_VALID_TIMEFRAMES
            ),
        )

        if not isinstance(decision, dict):
            logger.warning(
                "%s: decision engine returned invalid output",
                market,
            )
            return None

        self.log_decision_diagnostics(market, decision)

        final_direction = decision.get("direction")
        quality_score = decision.get("confidence")

        if (
            final_direction not in ("LONG", "SHORT")
            or final_direction != proposed_direction
            or decision.get("status") != "PAPER_SIGNAL_CANDIDATE"
            or not self.valid_number(quality_score)
            or float(quality_score) < (
                self.FOUR_HOUR_MIN_SIGNAL_SCORE
                if signal_timeframe == "4h"
                else self.MIN_SIGNAL_SCORE
            )
        ):

            logger.info(
                "%s: no approved signal; direction=%s analytical_direction=%s "
                "status=%s score=%s minimum_score=%s proposed_direction=%s",
                market,
                final_direction,
                decision.get("analytical_direction"),
                decision.get("status"),
                quality_score,
                (
                    self.FOUR_HOUR_MIN_SIGNAL_SCORE
                    if signal_timeframe == "4h"
                    else self.MIN_SIGNAL_SCORE
                ),
                proposed_direction,
            )
            self.record_opportunity(
                market, proposed_direction, item, "REJECTED_DECISION",
                "; ".join(str(x) for x in decision.get("reasons", [])[:5]),
                indicators=indicators, strategy=strategy,
                timeframe_results=timeframe_results, decision=decision,
            )
            return None

        candle_time = self.resolve_signal_candle_time(
            candles,
            timeframe_data,
            signal_timeframe,
        )

        # Existing positions no longer block a market by themselves.
        # The portfolio risk budget below controls whether another position fits.

        cooldown_reason = self.cooldown_block_reason(
            market,
            candle_time,
            timeframe=signal_timeframe,
        )
        if cooldown_reason is not None:

            logger.info(
                "%s %s: signal suppressed by cooldown: %s",
                market,
                signal_timeframe,
                cooldown_reason,
            )
            self.record_opportunity(
                market, proposed_direction, item, "SUPPRESSED_COOLDOWN",
                cooldown_reason,
                indicators=indicators, strategy=strategy,
                timeframe_results=timeframe_results, decision=decision,
            )
            return None

        main_price = indicators.get("price")
        atr = indicators.get("atr")

        if (
            not self.valid_number(main_price)
            or not self.valid_number(atr)
        ):
            logger.warning(
                "%s: invalid main price or ATR for risk calculation",
                market,
            )
            return None

        try:
            entry = self.resolve_analysis_entry_price(
                item=item,
                main_timeframe_price=main_price,
                entry_timeframe_result=timeframe_results.get(entry_timeframe),
                atr=atr,
                direction=proposed_direction,
            )
        except ValueError as error:
            logger.info(
                "%s: signal rejected by entry price guard: %s",
                market,
                error,
            )
            return None

        tick_size = item.get("tick_size")

        if (
            not self.valid_number(tick_size)
            or float(tick_size) <= 0
        ):
            logger.error(
                "%s: missing or invalid exchange tick size",
                market,
            )
            return None

        try:
            daily_loss = DailyPaperLossGuard.evaluate(
                self.performance.records_snapshot(),
                account_balance=self.PAPER_BALANCE,
                limit_percent=self.DAILY_LOSS_LIMIT_PERCENT,
            )
        except Exception:
            logger.exception(
                "%s: daily PAPER loss guard unavailable; rejecting new signal",
                market,
            )
            daily_loss = {
                "blocked": True,
                "reason": "DAILY_LOSS_GUARD_UNAVAILABLE",
                "daily_pnl": None,
                "limit_amount": self.PAPER_BALANCE * self.DAILY_LOSS_LIMIT_PERCENT / 100.0,
                "unmeasured_trades": 0,
            }

        if daily_loss.get("blocked"):
            reason = (
                f"{daily_loss.get('reason')}; "
                f"UTC daily realized PnL={daily_loss.get('daily_pnl')}; "
                f"limit={daily_loss.get('limit_amount')}; "
                f"unmeasured={daily_loss.get('unmeasured_trades', 0)}"
            )
            logger.warning(
                "%s: new PAPER signal blocked by daily loss guard: %s",
                market,
                reason,
            )
            self.record_opportunity(
                market, proposed_direction, item, "REJECTED_DAILY_LOSS_LIMIT",
                reason, indicators=indicators, strategy=strategy,
                timeframe_results=timeframe_results, decision=decision,
            )
            return None

        portfolio_budget = self.portfolio_risk_budget()
        portfolio_block_reason = (
            getattr(self, "_last_portfolio_budget_block_reason", None)
            if portfolio_budget is None else None
        )
        watch_only_budget_blocked = (
            portfolio_budget is None
            and portfolio_block_reason == "AGGREGATE_RISK_CAP_REACHED"
        )
        if portfolio_budget is None and not watch_only_budget_blocked:
            logger.warning(
                "%s: WATCH ONLY suppressed because portfolio risk state is not trustworthy: %s",
                market, portfolio_block_reason or "UNKNOWN",
            )
            self.record_opportunity(
                market, proposed_direction, item, "REJECTED_PORTFOLIO_RISK_STATE",
                portfolio_block_reason or "Portfolio risk state unavailable",
                indicators=indicators, strategy=strategy,
                timeframe_results=timeframe_results, decision=decision,
            )
            return None

        if watch_only_budget_blocked:
            # Build transparent WATCH ONLY levels using the unchanged per-trade
            # PAPER risk ceiling. This amount is never reserved or registered.
            per_trade_risk_cap = (
                self.PAPER_BALANCE
                * float(self.risk_engine.max_risk_percent)
                / 100.0
            )
            if not self.valid_number(per_trade_risk_cap) or per_trade_risk_cap <= 0:
                logger.error("%s: cannot calculate WATCH ONLY reference risk", market)
                return None
            base_risk_amount = per_trade_risk_cap
            logger.info(
                "%s: aggregate PAPER cap reached; evaluating non-trading WATCH ONLY candidate",
                market,
            )
        else:
            base_risk_amount = portfolio_budget["available"]

        adaptive_budget = AdaptiveRiskBudget().calculate(
            base_risk_amount=base_risk_amount,
            market_regime=market_regime,
            daily_loss=daily_loss,
        )
        if adaptive_budget["blocked"]:
            logger.info(
                "%s: adaptive PAPER risk budget blocked: %s",
                market,
                adaptive_budget["reason"],
            )
            self.record_opportunity(
                market, proposed_direction, item, "REJECTED_ADAPTIVE_RISK",
                adaptive_budget["reason"],
                indicators=indicators, strategy=strategy,
                timeframe_results=timeframe_results, decision=decision,
            )
            return None

        stress_multiplier = 1.0
        if isinstance(market_stress, dict):
            candidate_multiplier = market_stress.get("risk_multiplier", 1.0)
            if self.valid_number(candidate_multiplier):
                stress_multiplier = min(1.0, max(0.0, float(candidate_multiplier)))

        global_macro = item.get("global_macro", {})
        macro_multiplier = 1.0
        if isinstance(global_macro, dict) and global_macro:
            candidate_macro_multiplier = global_macro.get("risk_multiplier", 0.75)
            if self.valid_number(candidate_macro_multiplier):
                macro_multiplier = min(1.0, max(0.0, float(candidate_macro_multiplier)))

        global_crisis = item.get("global_crisis", {})
        crisis_multiplier = 1.0
        if isinstance(global_crisis, dict) and global_crisis:
            candidate_crisis_multiplier = global_crisis.get("risk_multiplier", 0.9)
            if self.valid_number(candidate_crisis_multiplier):
                crisis_multiplier = min(1.0, max(0.0, float(candidate_crisis_multiplier)))

        regime_consensus = item.get("regime_consensus", {})
        regime_consensus_multiplier = 1.0
        if isinstance(regime_consensus, dict):
            candidate_regime_multiplier = regime_consensus.get(
                "risk_multiplier", 1.0
            )
            if self.valid_number(candidate_regime_multiplier):
                regime_consensus_multiplier = min(
                    1.0, max(0.0, float(candidate_regime_multiplier))
                )

        cross_market_stress = item.get("cross_market_stress", {})
        cross_market_multiplier = 1.0
        if isinstance(cross_market_stress, dict):
            candidate_cross_multiplier = cross_market_stress.get(
                "risk_multiplier", 1.0
            )
            if self.valid_number(candidate_cross_multiplier):
                cross_market_multiplier = min(
                    1.0, max(0.0, float(candidate_cross_multiplier))
                )

        # Macro and geopolitical headline feeds can describe the same event.
        # Apply the stricter external-event factor once to avoid double counting.
        global_event_multiplier = min(macro_multiplier, crisis_multiplier)
        combined_environment_multiplier = (
            stress_multiplier
            * cross_market_multiplier
            * regime_consensus_multiplier
            * global_event_multiplier
        )
        if combined_environment_multiplier <= 0:
            logger.warning("%s: environment risk multiplier blocks new signal", market)
            self.record_opportunity(
                market, final_direction, item, "REJECTED_ENVIRONMENT_RISK",
                "Combined market-stress and global-event risk multiplier is zero",
                indicators=indicators, strategy=strategy,
                timeframe_results=timeframe_results, decision=decision,
            )
            return None
        adaptive_budget["pre_environment_risk_amount"] = adaptive_budget["risk_amount"]
        adaptive_budget["market_stress_multiplier"] = stress_multiplier
        adaptive_budget["cross_market_stress_multiplier"] = cross_market_multiplier
        adaptive_budget["regime_consensus_multiplier"] = regime_consensus_multiplier
        adaptive_budget["global_macro_multiplier"] = macro_multiplier
        adaptive_budget["global_crisis_multiplier"] = crisis_multiplier
        adaptive_budget["global_event_multiplier"] = global_event_multiplier
        adaptive_budget["environment_risk_multiplier"] = round(
            combined_environment_multiplier, 6
        )
        adaptive_budget["risk_amount"] = round(
            float(adaptive_budget["risk_amount"]) * combined_environment_multiplier, 8
        )
        adaptive_budget["risk_multiplier"] = round(
            float(adaptive_budget["risk_multiplier"]) * combined_environment_multiplier, 6
        )
        if adaptive_budget["risk_amount"] <= 0:
            self.record_opportunity(
                market, final_direction, item, "REJECTED_ZERO_RISK_BUDGET",
                "Environment-adjusted PAPER risk amount is not positive",
                indicators=indicators, strategy=strategy,
                timeframe_results=timeframe_results, decision=decision,
            )
            return None

        risk = self.risk_engine.calculate(
            direction=final_direction,
            entry=entry,
            atr=atr,
            account_balance=self.PAPER_BALANCE,
            tick_size=float(tick_size),
            risk_amount=adaptive_budget["risk_amount"],
        )
        risk["adaptive_risk"] = adaptive_budget

        if not self.validate_risk_output(
            risk,
            final_direction,
            tick_size,
        ):

            logger.error(
                "%s: invalid risk calculation",
                market,
            )
            self.record_opportunity(
                market, final_direction, item, "REJECTED_INVALID_RISK_PLAN",
                "Risk engine output failed validation",
                indicators=indicators, strategy=strategy,
                timeframe_results=timeframe_results, decision=decision,
            )
            return None

        trading_rules = item.get("trading_rules")
        configured_cost_model = None
        if not watch_only_budget_blocked:
            try:
                configured_cost_model = PaperMetrics.configured_cost_model(market)
            except (TypeError, ValueError) as cost_error:
                logger.warning("%s: invalid PAPER fee/slippage configuration; sizing rejected: %s", market, cost_error)
                return None
            if not isinstance(configured_cost_model, dict):
                logger.warning("%s: explicit PAPER fee and slippage configuration is required; sizing rejected", market)
                return None

        if not self.exchange_rules_available_for_candidate(
            trading_rules, watch_only=watch_only_budget_blocked
        ):
            logger.error(
                "%s: exchange quantity rules are unavailable; paper sizing rejected",
                market,
            )
            return None

        if watch_only_budget_blocked:
            # WATCH ONLY carries price levels, not an order quantity. Exchange
            # minimum-quantity rules must not suppress a valid informational alert.
            position_size = None
            risk["position_size"] = None
        else:
            try:
                position_size = calculate_position_size(risk, trading_rules, configured_cost_model)
            except ValueError as error:
                logger.info(
                    "%s: paper position sizing rejected: %s",
                    market,
                    error,
                )
                return None

            risk["position_size"] = position_size

        reasons = [
            f"تحلیل اصلی بر اساس کندل بسته‌شده {signal_timeframe} انجام شده است.",
            f"تایم‌فریم {entry_timeframe} برای تأیید جهت و موقعیت ورود استفاده شده است.",
            "تایم‌فریم‌های ۴ساعته و ۱ساعته به‌عنوان شواهد هم‌جهتی بررسی شده‌اند.",
            f"قیمت مرجع تحلیل از کندل بسته‌شده {signal_timeframe} گرفته شده است.",
            f"اختلاف قیمت ورود با مرجع {signal_timeframe} حداکثر یک ATR است.",
            "ساختار بازار در امتیاز کیفیت تحلیل لحاظ شده است.",
            "شاخص‌های روند، مومنتوم و نوسان بررسی شده‌اند.",
            (
                f"تعداد تایم‌فریم‌های معتبر جهت‌دار: "
                f"{directional_valid_timeframes} از ۲"
            ),
            (
                f"امتیاز کیفیت فنی: {float(quality_score):.1f} از ۱۰۰؛ "
                "این امتیاز احتمال موفقیت نیست."
            ),
        ]

        market_context = {
            "price": indicators.get("price"),
            "adx": indicators.get("adx"),
            "ema20": indicators.get("ema20"),
            "ema50": indicators.get("ema50"),
            "ema100": indicators.get("ema100"),
            "ema200": indicators.get("ema200"),
            "rsi": indicators.get("rsi"),
            "macd_histogram": indicators.get("macd_hist"),
            "atr": indicators.get("atr"),
            "plus_di": indicators.get("plus_di"),
            "minus_di": indicators.get("minus_di"),

            "long_score": strategy.get("long_score"),
            "short_score": strategy.get("short_score"),
            "long_votes": strategy.get("long_votes"),
            "short_votes": strategy.get("short_votes"),
            # Preserve the effective per-strategy votes used after regime
            # adaptation so closed PAPER outcomes can be attributed later.
            "strategy_votes": [
                {
                    "name": vote.get("name"),
                    "direction": vote.get("direction"),
                    "raw_direction": vote.get("raw_direction"),
                    "long_score": vote.get("long_score"),
                    "short_score": vote.get("short_score"),
                    "regime_weight": vote.get("regime_weight"),
                    "breakout_validation_status": (
                        vote.get("breakout_validation", {}).get("status")
                        if isinstance(vote.get("breakout_validation"), dict)
                        else None
                    ),
                }
                for vote in strategy.get("strategies", [])
                if isinstance(vote, dict)
            ],

            "quality_score": float(quality_score),
            "market_regime": market_regime.get("regime"),
            "market_regime_direction": market_regime.get("direction"),
            "market_regime_atr_ratio": market_regime.get("atr_ratio"),
            "market_regime_efficiency": market_regime.get("trend_efficiency"),
            "market_regime_transition": market_regime.get(
                "transition_state", "UNKNOWN"
            ),
            "market_regime_transition_direction": market_regime.get(
                "transition_direction", "UNKNOWN"
            ),
            "market_regime_transition_strength": market_regime.get(
                "transition_strength", "UNKNOWN"
            ),
            "market_regime_transition_metrics": market_regime.get(
                "transition_metrics", {}
            ),
            "regime_consensus_status": (
                regime_consensus.get("status")
                if isinstance(regime_consensus, dict) else "UNKNOWN"
            ),
            "regime_consensus_multiplier": regime_consensus_multiplier,
            "regime_consensus_reasons": (
                regime_consensus.get("reasons", [])
                if isinstance(regime_consensus, dict) else []
            ),
            "regime_transition_consensus_status": (
                regime_consensus.get("transition_consensus_status", "UNKNOWN")
                if isinstance(regime_consensus, dict) else "UNKNOWN"
            ),
            "regime_transition_consensus_alerts": (
                regime_consensus.get("transition_alerts", [])
                if isinstance(regime_consensus, dict) else []
            ),
            "regime_transition_timeframes": (
                regime_consensus.get("timeframe_transitions", {})
                if isinstance(regime_consensus, dict) else {}
            ),
            "regime_consensus_timeframes": (
                regime_consensus.get("timeframe_regimes", {})
                if isinstance(regime_consensus, dict) else {}
            ),
            "market_stress_status": (
                market_stress.get("status")
                if isinstance(market_stress, dict) else "UNKNOWN"
            ),
            "market_stress_risk_multiplier": stress_multiplier,
            "market_stress_reasons": (
                market_stress.get("reasons", [])
                if isinstance(market_stress, dict) else []
            ),
            "market_stress_metrics": (
                market_stress.get("metrics", {})
                if isinstance(market_stress, dict) else {}
            ),
            "cross_market_stress_status": (
                cross_market_stress.get("status")
                if isinstance(cross_market_stress, dict) else "UNKNOWN"
            ),
            "cross_market_stress_multiplier": cross_market_multiplier,
            "cross_market_stress_reasons": (
                cross_market_stress.get("reasons", [])
                if isinstance(cross_market_stress, dict) else []
            ),
            "cross_market_stress_metrics": (
                cross_market_stress.get("metrics", {})
                if isinstance(cross_market_stress, dict) else {}
            ),
            "global_macro_status": (
                global_macro.get("status")
                if isinstance(global_macro, dict) else "UNKNOWN"
            ),
            "global_macro_risk_multiplier": macro_multiplier,
            "global_macro_events": (
                global_macro.get("events", [])[:5]
                if isinstance(global_macro, dict) else []
            ),
            "global_macro_successful_sources": (
                global_macro.get("successful_sources", [])
                if isinstance(global_macro, dict) else []
            ),
            "global_macro_failed_sources": (
                global_macro.get("failed_sources", [])
                if isinstance(global_macro, dict) else []
            ),
            "global_crisis_status": (
                global_crisis.get("status")
                if isinstance(global_crisis, dict) else None
            ),
            "global_crisis_risk_multiplier": crisis_multiplier,
            "global_event_multiplier": global_event_multiplier,
            "environment_risk_multiplier": combined_environment_multiplier,
            "global_crisis_events": (
                global_crisis.get("events", [])[:5]
                if isinstance(global_crisis, dict) else []
            ),
            "global_crisis_successful_sources": (
                global_crisis.get("successful_sources", [])
                if isinstance(global_crisis, dict) else []
            ),
            "global_crisis_failed_sources": (
                global_crisis.get("failed_sources", [])
                if isinstance(global_crisis, dict) else []
            ),

            "trend": structure.get("trend"),
            "market_trend": decision_structure.get("market_trend"),
            "structure_trend": structure.get("trend"),

            "timeframe": signal_timeframe,
            "main_timeframe": signal_timeframe,
            "entry_timeframe": entry_timeframe,

            "signal_candle_time": (
                str(candle_time)
                if candle_time is not None
                else None
            ),

            "valid_timeframes": valid_timeframes,
            "directional_valid_timeframes": (
                directional_valid_timeframes
            ),

            "four_hour_trend": (
                timeframe_results.get("4h", {}).get("trend")
            ),

            "one_hour_trend": (
                timeframe_results.get("1h", {}).get("trend")
            ),

            "main_timeframe_trend": (
                timeframe_results.get(signal_timeframe, {}).get("trend")
            ),

            "entry_timeframe_trend": (
                entry_result.get("trend")
            ),

            "price_position": entry_result.get(
                "price_position"
            ),

            "is_pullback": entry_result.get(
                "is_pullback"
            ),

            "liquidity_status": liquidity.get("status"),
            "order_block_status": order_blocks.get("status"),
            "multi_timeframe_status": mtf.get("status"),

            "data_source": item.get("data_source"),
            "data_age_minutes": age,
            "contract_symbol": item.get("source_symbol"),
            "instrument_type": (
                item.get("trading_rules", {}).get("instrument_type")
                if isinstance(item.get("trading_rules"), dict) else None
            ),
            "contract_multiplier": (
                float(item["trading_rules"]["contract_multiplier"])
                if isinstance(item.get("trading_rules"), dict)
                and self.valid_number(item["trading_rules"].get("contract_multiplier"))
                else None
            ),
            "mark_price": item.get("mark_price"),
            "mark_price_time": item.get("mark_price_time"),
            "mark_price_age_seconds": item.get("mark_price_age_seconds"),
            "mark_price_source": item.get("mark_price_source"),
            "mark_basis_bps": item.get("mark_basis_bps"),
            "best_bid": item.get("best_bid"),
            "best_ask": item.get("best_ask"),
            "best_bid_quantity": item.get("best_bid_quantity"),
            "best_ask_quantity": item.get("best_ask_quantity"),
            "book_mid_price": item.get("book_mid_price"),
            "spread_bps": item.get("spread_bps"),
            "book_time": item.get("book_time"),
            "book_age_seconds": item.get("book_age_seconds"),
            "book_source": item.get("book_source"),
            "depth_bid_quantity_5": item.get("depth_bid_quantity_5"),
            "depth_ask_quantity_5": item.get("depth_ask_quantity_5"),
            "depth_imbalance_5": item.get("depth_imbalance_5"),
            "depth_bid_quantity_20": item.get("depth_bid_quantity_20"),
            "depth_ask_quantity_20": item.get("depth_ask_quantity_20"),
            "depth_imbalance_20": item.get("depth_imbalance_20"),
            "depth_levels_received": item.get("depth_levels_received"),
            "depth_time": item.get("depth_time"),
            "depth_age_seconds": item.get("depth_age_seconds"),
            "depth_source": item.get("depth_source"),
            "funding_rate": item.get("funding_rate"),
            "funding_period": item.get("funding_period"),
            "funding_period_ms": item.get("funding_period_ms"),
            "next_funding_time": item.get("next_funding_time"),
            "funding_rate_cap": item.get("funding_rate_cap"),
            "funding_rate_floor": item.get("funding_rate_floor"),
            "funding_retrieved_at": item.get("funding_retrieved_at"),
            "funding_source": item.get("funding_source"),
        }

        # Reuse the explicit fee/slippage assumptions already applied to sizing.
        if watch_only_budget_blocked:
            entry_cost = {
                "execution_cost_status": "NOT_ESTIMATED_WATCH_ONLY",
                "entry_quote_status": "NOT_APPLICABLE_WATCH_ONLY",
                "entry_fee_status": "NOT_ESTIMATED_WATCH_ONLY",
                "entry_spread_cost_usdt": None,
                "entry_fee_estimate_usdt": None,
                "depth_impact_status": "NOT_ESTIMATED_WATCH_ONLY",
            }
        else:
            entry_cost = ExecutionCostEngine.estimate_entry(
                market=market,
                direction=final_direction,
                planned_entry=risk.get("entry"),
                position_size=position_size,
                market_context=market_context,
                fee_rate=(
                    configured_cost_model.get("fee_rate")
                    if isinstance(configured_cost_model, dict) else None
                ),
                fee_source=(
                    configured_cost_model.get("source")
                    if isinstance(configured_cost_model, dict) else None
                ),
            )
        market_context.update(entry_cost)
        opportunity_assessment = OpportunityAssessmentEngine().evaluate(
            direction=final_direction,
            liquidity=liquidity,
            regime_consensus=regime_consensus,
            execution_cost=entry_cost,
        )
        market_context["opportunity_assessment"] = opportunity_assessment
        logger.info(
            "%s UNIFIED PAPER OPPORTUNITY | status=%s score=%s coverage=%s components=%s",
            market,
            opportunity_assessment.get("status"),
            opportunity_assessment.get("score"),
            opportunity_assessment.get("coverage"),
            opportunity_assessment.get("available_components"),
        )
        logger.info(
            "%s PAPER ENTRY COST | status=%s quote_status=%s "
            "spread_cost_usdt=%s fee_estimate_usdt=%s depth_impact_status=%s",
            market,
            entry_cost["execution_cost_status"],
            entry_cost["entry_quote_status"],
            entry_cost["entry_spread_cost_usdt"],
            entry_cost["entry_fee_estimate_usdt"],
            entry_cost["depth_impact_status"],
        )

        self.record_opportunity(
            market, final_direction, item,
            "WATCH_ONLY_CANDIDATE" if watch_only_budget_blocked else "APPROVED_PAPER_SIGNAL",
            (
                "Technical setup passed; PAPER aggregate risk cap is exhausted. "
                "No position was registered."
                if watch_only_budget_blocked else "All paper-signal gates passed"
            ),
            indicators=indicators, strategy=strategy,
            timeframe_results=timeframe_results, decision=decision,
        )

        return {
            "market": market,
            "signal": final_direction,
            "strategy": "FANDOGH_MULTI_FACTOR",
            "risk": risk,
            "quality_score": float(quality_score),
            "reasons": reasons,
            "timeframe": signal_timeframe,
            "signal_candle_time": candle_time,
            "market_context": market_context,
            "aggregate_risk_cap": (
                portfolio_budget["aggregate_cap"]
                if isinstance(portfolio_budget, dict)
                else self.PAPER_BALANCE * self.MAX_AGGREGATE_RISK_PERCENT / 100.0
            ),
            "watch_only": bool(watch_only_budget_blocked),
            "watch_only_reason": (
                "AGGREGATE_PAPER_RISK_BUDGET_UNAVAILABLE"
                if watch_only_budget_blocked else None
            ),
        }

    def record_signal_registration(self, payload, status, reason, signal_id=None, rejection=None):
        """Audit the outcome after the PAPER performance store accepts or rejects a signal."""
        try:
            audit = getattr(self, "opportunity_audit", None)
            if audit is None or not isinstance(payload, dict):
                return
            market = payload.get("market")
            direction = payload.get("signal")
            candle_time = payload.get("signal_candle_time")
            timeframe = payload.get("timeframe")
            if candle_time is None:
                logger.warning(
                    "%s: cannot audit PAPER registration without signal candle time",
                    market or "UNKNOWN",
                )
                return
            context = {
                "paper_signal_id": signal_id,
                "registration_status": status,
            }
            if isinstance(rejection, dict):
                context["registration_rejection"] = rejection
            audit.record(
                market, direction, candle_time, status, reason,
                context=context, timeframe=timeframe,
            )
        except Exception:
            logger.exception(
                "%s: PAPER signal registration audit write failed",
                payload.get("market", "UNKNOWN") if isinstance(payload, dict) else "UNKNOWN",
            )

    def register_and_send(self, payload):

        report = {
            "market": payload["market"],
            "signal": payload["signal"],
            "strategy": payload["strategy"],
            "risk": payload["risk"],
            "aggregate_risk_cap": payload.get("aggregate_risk_cap"),
            "quality_score": payload["quality_score"],
            "timeframe": payload["timeframe"],
            "signal_candle_time": payload.get("signal_candle_time"),
            "market_context": payload.get("market_context", {}),
            "notification_status": "PENDING",
            "enforce_market_uniqueness": True,
            "enforce_daily_timeframe_uniqueness": False,
            "enforce_one_hour_slot_uniqueness": str(payload.get("timeframe") or "").lower() == "1h",
            "enforce_four_hour_slot_uniqueness": str(payload.get("timeframe") or "").lower() == "4h",
            "cost_model": PaperMetrics.configured_cost_model(payload.get("market")),
            "notification_reasons": list(
                payload.get("reasons", [])
            ),
        }

        signal_id = self.performance.register_signal(report)

        # ثبت نشدن سیگنال یعنی سیگنال تکراری یا ردشده است.
        # در این حالت هیچ اعلان تلگرامی نباید ارسال شود.
        if signal_id is None:
            rejection = getattr(
                self.performance, "last_registration_rejection", None
            )
            if isinstance(rejection, dict):
                reason_code = str(rejection.get("reason_code") or "UNSPECIFIED")
                reason = str(rejection.get("reason") or "Registration rejected")
            else:
                reason_code = "UNSPECIFIED"
                reason = "Performance engine did not provide a rejection reason"
            self.record_signal_registration(
                payload,
                "PAPER_SIGNAL_REGISTRATION_REJECTED",
                reason,
                rejection=rejection if isinstance(rejection, dict) else None,
            )
            logger.info(
                "%s: PAPER registration rejected | code=%s | reason=%s | Telegram delivery suppressed",
                payload.get("market", "UNKNOWN"),
                reason_code,
                reason,
            )
            return None

        self.record_signal_registration(
            payload,
            "PAPER_SIGNAL_REGISTERED",
            "Performance engine registered the PAPER trade",
            signal_id=signal_id,
        )

        logger.info(
            "Paper signal #%s registered: %s %s",
            signal_id,
            payload["market"],
            payload["signal"],
        )

        self.deliver_pending_notifications()

        return signal_id

    @staticmethod
    def format_performance_event(event):

        if not isinstance(event, dict):
            return None

        event_type = str(event.get("event", "")).upper()
        signal_id = event.get("signal_id", event.get("id", "نامشخص"))
        market = event.get("market", "نامشخص")
        level = event.get("level", "")

        def price_text(value):
            if not UltimateAI.valid_number(value):
                return "نامشخص"
            return f"{float(value):,.4f}"

        if event_type == "TARGET_HIT":
            message = (
                "🎯 حد سود معامله آزمایشی ثبت شد\n\n"
                f"📊 بازار: {market}\n"
                f"🔢 شماره سیگنال: {signal_id}\n"
                f"✅ هدف: {level}\n"
                f"💰 قیمت هدف: {price_text(event.get('price'))}\n\n"
                "📌 معامله همچنان تحت پایش است."
            )

        elif event_type == "WIN":
            message = (
                "🏆 معامله آزمایشی با موفقیت به هدف نهایی رسید\n\n"
                f"📊 بازار: {market}\n"
                f"🔢 شماره سیگنال: {signal_id}\n"
                "✅ نتیجه: حد سود سوم (TP3)\n\n"
                "💎 وضعیت معامله: بسته‌شده در حالت آزمایشی"
            )

        elif event_type == "LOSS":
            message = (
                "🛑 حد ضرر معامله آزمایشی فعال شد\n\n"
                f"📊 بازار: {market}\n"
                f"🔢 شماره سیگنال: {signal_id}\n"
                "📉 نتیجه: زیان آزمایشی\n"
                "📌 معامله بسته شد."
            )

        elif event_type == "MIXED":
            highest = event.get("highest_target_hit", 0)
            message = (
                "⚠️ معامله آزمایشی پس از برخورد به حد سود "
                "با حد ضرر بسته شد\n\n"
                f"📊 بازار: {market}\n"
                f"🔢 شماره سیگنال: {signal_id}\n"
                f"🎯 بالاترین هدف ثبت‌شده: TP{highest}\n"
                "📌 نتیجه: مختلط؛ نه برد کامل و نه زیان کامل."
            )

        elif event_type == "REVIEW_REQUIRED":
            message = (
                "⚠️ بررسی دستی معامله آزمایشی لازم است\n\n"
                f"📊 بازار: {market}\n"
                f"🔢 شماره سیگنال: {signal_id}\n"
                "📌 حد سود و حد ضرر در یک کندل لمس شده‌اند.\n"
                "سامانه ترتیب برخورد را حدس نمی‌زند."
            )

        else:
            return None

        return message

    def claim_pending_notifications(self, strict=False):
        """Persist every eligible signal/event claim before any network I/O."""
        claimed_signals = 0
        claimed_events = 0
        try:
            signal_records = self.performance.records_snapshot()
        except Exception:
            logger.exception("Could not read pending PAPER signal notifications")
            if strict:
                raise
            signal_records = []

        for snapshot in signal_records:
            if not isinstance(snapshot, dict) or snapshot.get("notification_status") != "PENDING":
                continue
            if snapshot.get("mode") != "PAPER_ONLY":
                continue
            signal_id = snapshot.get("id")
            try:
                if self.performance.claim_signal_notification(signal_id):
                    claimed_signals += 1
            except Exception:
                logger.exception("Could not persist delivery claim for signal #%s", signal_id)
                if strict:
                    raise

        try:
            pending_events = self.performance.pending_event_notifications()
            modes = {
                item.get("id"): item.get("mode")
                for item in self.performance.records_snapshot()
                if isinstance(item, dict)
            }
        except Exception:
            logger.exception("Could not read pending performance notifications")
            if strict:
                raise
            pending_events = []
            modes = {}

        for event in pending_events:
            notification_id = event.get("notification_id")
            if modes.get(event.get("signal_id")) != "PAPER_ONLY":
                continue
            if not isinstance(notification_id, str) or not notification_id:
                continue
            try:
                if self.performance.claim_event_notification(notification_id):
                    claimed_events += 1
            except Exception:
                logger.exception("Could not persist delivery claim for event %s", notification_id)
                if strict:
                    raise

        return {"signals": claimed_signals, "events": claimed_events}

    def deliver_claimed_notifications(self):
        """Send only claims already persisted as IN_FLIGHT by the caller."""
        delivered_signals = 0
        delivered_events = 0
        try:
            signal_records = self.performance.records_snapshot()
        except Exception:
            logger.exception("Could not read claimed PAPER signal notifications")
            signal_records = []

        for record in signal_records:
            if not isinstance(record, dict) or record.get("notification_status") != "IN_FLIGHT":
                continue
            if record.get("mode") != "PAPER_ONLY":
                continue

            signal_id = record.get("id")
            direction = record.get("direction")
            message = {
                "market": record.get("market"),
                "signal": direction,
                "timeframe": record.get("timeframe") or "15m",
                "risk": {
                    "mode": record.get("mode"),
                    "educational_only": record.get("mode") == "PAPER_ONLY",
                    "direction": direction,
                    "entry": record.get("entry"),
                    "stop_loss": record.get("stop_loss"),
                    "take_profits": record.get("take_profits"),
                },
                "quality_score": record.get("confidence"),
                "market_context": record.get("market_context", {}),
                "reasons": record.get("notification_reasons", []),
            }
            try:
                sent = bool(self.telegram.send_signal(message))
            except Exception:
                logger.exception("Telegram outcome is ambiguous for signal #%s; automatic retry disabled", signal_id)
                try:
                    self.performance.mark_signal_notification_unknown(signal_id)
                except Exception:
                    logger.exception("Could not persist DELIVERY_UNKNOWN for signal #%s", signal_id)
                continue
            if not sent:
                logger.warning("Telegram did not confirm signal #%s; automatic retry disabled", signal_id)
                try:
                    self.performance.mark_signal_notification_unknown(signal_id)
                except Exception:
                    logger.exception("Could not persist DELIVERY_UNKNOWN for signal #%s", signal_id)
                continue
            try:
                if self.performance.mark_signal_notification_sent(signal_id):
                    delivered_signals += 1
                else:
                    logger.error("Signal #%s was sent but SENT state could not be confirmed", signal_id)
            except Exception:
                logger.exception("Signal #%s may have been delivered but SENT persistence failed; automatic retry disabled", signal_id)

        try:
            records = self.performance.records_snapshot()
        except Exception:
            logger.exception("Could not read claimed performance event notifications")
            records = []

        for record in records:
            if not isinstance(record, dict) or record.get("mode") != "PAPER_ONLY":
                continue
            for event in record.get("pending_events", []):
                if not isinstance(event, dict) or event.get("notification_status") != "IN_FLIGHT":
                    continue
                notification_id = event.get("notification_id")
                message = self.format_performance_event(event)
                if not isinstance(notification_id, str) or not notification_id or not message:
                    continue
                try:
                    sent = bool(self.telegram.send_status(message))
                except Exception:
                    logger.exception("Telegram outcome is ambiguous for event %s; automatic retry disabled", notification_id)
                    try:
                        self.performance.mark_event_notification_unknown(notification_id)
                    except Exception:
                        logger.exception("Could not persist DELIVERY_UNKNOWN for event %s", notification_id)
                    continue
                if not sent:
                    logger.warning("Telegram did not confirm event %s; automatic retry disabled", notification_id)
                    try:
                        self.performance.mark_event_notification_unknown(notification_id)
                    except Exception:
                        logger.exception("Could not persist DELIVERY_UNKNOWN for event %s", notification_id)
                    continue
                try:
                    if self.performance.mark_event_notification_sent(notification_id):
                        delivered_events += 1
                    else:
                        logger.error("Event %s was sent but SENT state could not be confirmed", notification_id)
                except Exception:
                    logger.exception("Event %s may have been delivered but SENT persistence failed; automatic retry disabled", notification_id)

        return {"signals": delivered_signals, "events": delivered_events}

    def deliver_pending_notifications(self):
        """Convenience path for local runs; GitHub workflow defers delivery until claims are published."""
        if os.getenv("PAPER_DEFER_TELEGRAM_DELIVERY", "").strip() == "1":
            logger.info("Telegram delivery deferred until the durable state checkpoint is published")
            return
        self.claim_pending_notifications()
        self.deliver_claimed_notifications()

    def capture_rejected_opportunity_forward_data(self, market_results, completed_before_ms):
        """Feed only completed Toobit perpetual 1h/4h candles into rejected-setup replay."""
        audit = getattr(self, "opportunity_audit", None)
        capture = getattr(audit, "capture_forward_candles", None)
        if not callable(capture) or not isinstance(market_results, dict):
            return

        for market in self.MARKETS:
            item = market_results.get(market)
            if not isinstance(item, dict) or item.get("status") != "OK":
                continue
            rules = item.get("trading_rules")
            rules = rules if isinstance(rules, dict) else {}
            expected_symbol = {
                "BTC/USD": "BTC-SWAP-USDT",
                "XAU/USD": "XAU-SWAP-USDT",
            }[market]
            # Do not let a valid-looking Futures feed from another contract
            # contaminate the counterfactual replay history.
            if (
                item.get("source_symbol") != expected_symbol
                or rules.get("symbol") != expected_symbol
            ):
                logger.warning(
                    "%s rejected-opportunity replay capture skipped: contract provenance mismatch",
                    market,
                )
                continue
            data_source = item.get("data_source")
            instrument_type = rules.get("instrument_type")
            if (
                data_source != "TOOBIT_PERPETUAL"
                or instrument_type != "USDT_PERPETUAL"
            ):
                continue
            timeframe_data = item.get("timeframes")
            if not isinstance(timeframe_data, dict):
                continue

            for timeframe in ("1h", "4h"):
                raw_candles = timeframe_data.get(timeframe)
                if isinstance(raw_candles, pd.DataFrame):
                    forward_candles = raw_candles.to_dict("records")
                elif isinstance(raw_candles, (list, tuple)):
                    forward_candles = list(raw_candles)
                else:
                    continue
                try:
                    progress = capture(
                        market=market,
                        timeframe=timeframe,
                        candles=forward_candles,
                        data_source=data_source,
                        instrument_type=instrument_type,
                        completed_before_ms=completed_before_ms,
                    )
                    logger.info(
                        "%s %s REJECTED OPPORTUNITY REPLAY FEED | captured=%s completed=%s pending=%s",
                        market, timeframe,
                        progress.get("captured", 0) if isinstance(progress, dict) else "UNKNOWN",
                        progress.get("completed", 0) if isinstance(progress, dict) else "UNKNOWN",
                        progress.get("pending", 0) if isinstance(progress, dict) else "UNKNOWN",
                    )
                except Exception:
                    logger.exception(
                        "%s %s rejected-opportunity forward-candle capture failed",
                        market, timeframe,
                    )

    def collect_paper_research_diagnostics(self):
        """Coordinate read-only edge and rejected-opportunity evidence after each PAPER cycle."""
        try:
            records = self.performance.records_snapshot()
            if not isinstance(records, (list, tuple)):
                raise ValueError("PAPER performance snapshot is unavailable")
            coordinator = PaperResearchCoordinator()
            report = coordinator.evaluate(
                closed_and_open_records=records,
                opportunity_audit=getattr(self, "opportunity_audit", None),
            )
            edge = report.get("edge_quality", {})
            replay = report.get("rejected_opportunity_replay", {})
            logger.info(
                "PAPER RESEARCH COORDINATOR | status=%s closed=%s eligible_net=%s "
                "replayed=%s outcomes=%s | READ_ONLY=%s",
                report.get("status"),
                edge.get("closed_trade_count"),
                edge.get("eligible_net_trade_count"),
                replay.get("replayed_opportunities"),
                replay.get("outcome_counts"),
                report.get("read_only"),
            )
            return report
        except Exception:
            logger.exception("PAPER research coordination failed; trading decisions unchanged")
            return {
                "mode": "PAPER_ONLY",
                "status": "DEGRADED",
                "read_only": True,
                "error": "RESEARCH_DIAGNOSTICS_UNAVAILABLE",
            }

    def evaluate_market_performance(
        self,
        market,
        candles,
        timeframe=None,
        instrument_context=None,
        interval_ms=None,
        strict_initial_checkpoint=False,
    ):
        try:
            resolved_interval_ms = (
                int(interval_ms)
                if self.valid_number(interval_ms) and int(interval_ms) > 0
                else (
                    INTERVALS.get(timeframe, self.PAPER_INTERVAL_MS)
                    if timeframe else self.PAPER_INTERVAL_MS
                )
            )
            evaluation_args = {
                "market": market,
                "candles": candles,
                "interval_ms": resolved_interval_ms,
            }
            if timeframe is not None:
                evaluation_args["timeframe"] = timeframe
            if strict_initial_checkpoint:
                evaluation_args["strict_initial_checkpoint"] = True
            if instrument_context is not None:
                exit_context = dict(instrument_context)
                try:
                    # Lifecycle recovery returns validated candle records as a list;
                    # normalize to the DataFrame contract required by indicators.py.
                    current_indicators = TechnicalIndicators.calculate(
                        self.normalize_candles(candles)
                    )
                    exit_context["atr"] = (
                        current_indicators.get("atr")
                        if isinstance(current_indicators, dict) else None
                    )
                except Exception:
                    # Missing ATR must remain unknown; quote observations are
                    # still valid, but no normalized spread metric is fabricated.
                    logger.exception(
                        "%s: current ATR unavailable for exit-cost normalization",
                        market,
                    )
                    exit_context["atr"] = None
                evaluation_args["instrument_context"] = exit_context
            self.performance.evaluate_open_signals(**evaluation_args)

            self.deliver_pending_notifications()

        except Exception:
            logger.exception(
                "%s paper performance evaluation failed",
                market,
            )

    def run(self):

        try:
            self.deliver_pending_notifications()

            # Read official macro-policy headlines once per scan cycle. Feed
            # failures are explicit UNKNOWN/DEGRADED states, never NORMAL.
            try:
                macro_context = self.global_macro_monitor.assess()
            except Exception:
                logger.exception("Global macro event monitor failed")
                macro_context = {
                    "status": "UNKNOWN",
                    "risk_multiplier": 0.75,
                    "events": [],
                    "successful_sources": [],
                    "failed_sources": ["MONITOR_EXCEPTION"],
                    "mode": "PAPER_ONLY",
                }
            logger.info(
                "GLOBAL MACRO RADAR | status=%s risk_multiplier=%s "
                "high=%s medium=%s successful=%s failed=%s",
                macro_context.get("status"),
                macro_context.get("risk_multiplier"),
                macro_context.get("high_impact_count"),
                macro_context.get("medium_impact_count"),
                macro_context.get("successful_sources"),
                macro_context.get("failed_sources"),
            )
            try:
                crisis_context = self.global_crisis_monitor.assess()
            except Exception:
                logger.exception("Global crisis news monitor failed")
                crisis_context = {
                    "status": "UNKNOWN",
                    "risk_multiplier": 0.9,
                    "events": [],
                    "successful_sources": [],
                    "failed_sources": ["MONITOR_EXCEPTION"],
                    "mode": "PAPER_ONLY",
                }
            logger.info(
                "GLOBAL CRISIS RADAR | status=%s risk_multiplier=%s "
                "corroborated=%s single_source=%s successful=%s failed=%s",
                crisis_context.get("status"),
                crisis_context.get("risk_multiplier"),
                crisis_context.get("corroborated_event_count"),
                crisis_context.get("single_source_event_count"),
                crisis_context.get("successful_sources"),
                crisis_context.get("failed_sources"),
            )

            # Reconcile already-closed futures PAPER positions independently
            # of the live candle feed. Public historical data only; no orders.
            try:
                reconcile_closed_futures(self.performance)
            except Exception:
                logger.exception("Closed PAPER futures funding reconciliation failed")

            try:
                market_results = fetch_market_data()
            except Exception:
                logger.exception("Market data collection failed")
                return

            if not isinstance(market_results, dict):
                logger.error("Invalid market data response")
                return

            # Compare BTC and XAU only on exactly synchronized, closed Toobit
            # perpetual candles. Missing/misaligned data remains UNKNOWN.
            try:
                cross_payloads = {
                    cross_market: market_results.get(cross_market)
                    for cross_market in self.MARKETS
                }
                cross_engine = getattr(
                    self, "cross_market_stress_engine",
                    CrossMarketStressEngine(),
                )
                cross_market_context = cross_engine.analyze(cross_payloads)
                logger.info(
                    "CROSS-MARKET SYSTEMIC STRESS | status=%s multiplier=%s "
                    "reasons=%s metrics=%s",
                    cross_market_context.get("status"),
                    cross_market_context.get("risk_multiplier"),
                    cross_market_context.get("reasons"),
                    cross_market_context.get("metrics"),
                )
            except Exception:
                logger.exception("Cross-market stress monitor failed")
                cross_market_context = {
                    "status": "UNKNOWN",
                    # Monitor failure is not evidence of normal conditions.
                    # Apply the same conservative PAPER haircut as other UNKNOWN
                    # cross-market data states.
                    "risk_multiplier": 0.75,
                    "reasons": ["CROSS_MARKET_MONITOR_EXCEPTION"],
                    "metrics": {},
                    "mode": "PAPER_ONLY",
                }
            for cross_market in self.MARKETS:
                cross_item = market_results.get(cross_market)
                if isinstance(cross_item, dict) and cross_item.get("status") == "OK":
                    cross_item["cross_market_stress"] = cross_market_context

            # Read-only field-level diagnostics for quarantined PAPER positions.
            # This never releases reserved risk or reopens a REVIEW_REQUIRED trade.
            try:
                snapshot_method = getattr(self.performance, "records_snapshot", None)
                paper_records = (
                    snapshot_method() if callable(snapshot_method) else None
                )
                if not isinstance(paper_records, (list, tuple)):
                    # Test doubles and older adapters may expose a non-callable
                    # or unconfigured snapshot method. Fall back only to a
                    # concrete in-memory list; never pass a mock/object into
                    # the diagnostic engine.
                    fallback_records = getattr(self.performance, "records", [])
                    paper_records = (
                        fallback_records
                        if isinstance(fallback_records, (list, tuple))
                        else []
                    )
                current_instruments = {}
                for audit_market in self.MARKETS:
                    audit_item = market_results.get(audit_market)
                    if not isinstance(audit_item, dict) or audit_item.get("status") != "OK":
                        current_instruments[audit_market] = None
                        continue
                    audit_rules = audit_item.get("trading_rules")
                    if not isinstance(audit_rules, dict):
                        audit_rules = {}
                    current_instruments[audit_market] = {
                        "data_source": audit_item.get("data_source"),
                        "contract_symbol": audit_item.get("source_symbol"),
                        "instrument_type": audit_rules.get("instrument_type"),
                        "contract_multiplier": audit_rules.get("contract_multiplier"),
                    }
                instrument_audit = audit_instrument_consistency(
                    paper_records, current_instruments
                )
                tracked_review_required = sum(
                    1 for record in paper_records
                    if isinstance(record, dict)
                    and record.get("market") in ("BTC/USD", "XAU/USD")
                    and record.get("status") == "REVIEW_REQUIRED"
                    and record.get("evaluation_status") == "INSTRUMENT_SOURCE_MISMATCH"
                )
                logger.info(
                    "PAPER INSTRUMENT REVIEW AUDIT SUMMARY | records=%d "
                    "tracked_review_required=%d findings=%d market_counts=%s "
                    "reason_counts=%s current_contexts=%s",
                    len(paper_records),
                    tracked_review_required,
                    instrument_audit["finding_count"],
                    instrument_audit["market_counts"],
                    instrument_audit["reason_counts"],
                    current_instruments,
                )
                for finding in instrument_audit["findings"]:
                    logger.warning(
                        "PAPER INSTRUMENT REVIEW AUDIT | id=%s market=%s "
                        "status=%s reasons=%s risk_reserved=%s",
                        finding["signal_id"],
                        finding["market"],
                        finding["status"],
                        ",".join(finding["reasons"]),
                        finding["risk_reserved"],
                    )
            except Exception:
                logger.exception("Read-only PAPER instrument review audit failed")

            now_ms = int(datetime.now(timezone.utc).timestamp() * 1000)
            self.capture_rejected_opportunity_forward_data(market_results, now_ms)
            signal_candidates = []

            for market in self.MARKETS:
                item = market_results.get(market)
                if not isinstance(item, dict) or item.get("status") != "OK":
                    logger.warning(
                        "%s data unavailable: %s",
                        market,
                        item.get("error", "No market data")
                        if isinstance(item, dict) else "No market response",
                    )
                    continue

                try:
                    item["global_macro"] = macro_context
                    item["global_crisis"] = crisis_context
                    rules = item.get("trading_rules")
                    rules = rules if isinstance(rules, dict) else {}
                    instrument_context = {
                        "data_source": item.get("data_source"),
                        "contract_symbol": item.get("source_symbol"),
                        "instrument_type": rules.get("instrument_type"),
                        "contract_multiplier": rules.get("contract_multiplier"),
                        "best_bid": item.get("best_bid"),
                        "best_ask": item.get("best_ask"),
                        "book_mid_price": item.get("book_mid_price"),
                        "book_time": item.get("book_time"),
                        "book_age_seconds": item.get("book_age_seconds"),
                        "book_source": item.get("book_source"),
                    }

                    # Continue managing compatible 15m PAPER positions, but
                    # quarantine any legacy instrument that does not match the
                    # current verified Toobit perpetual contract.
                    main_candles = self.normalize_candles(item.get("candles"))
                    stress_engine = getattr(
                        self, "market_stress_engine", MarketStressEngine()
                    )
                    market_stress = stress_engine.analyze(
                        main_candles,
                        {
                            "best_bid": item.get("best_bid"),
                            "best_ask": item.get("best_ask"),
                            "book_age_seconds": item.get("book_age_seconds"),
                            "funding_rate": item.get("funding_rate"),
                            "mark_basis_bps": item.get("mark_basis_bps"),
                            "depth_imbalance_5": item.get("depth_imbalance_5"),
                        },
                    )
                    item["market_stress"] = market_stress
                    logger.info(
                        "%s | MARKET STRESS | status=%s risk_multiplier=%s reasons=%s metrics=%s",
                        market, market_stress.get("status"),
                        market_stress.get("risk_multiplier"),
                        market_stress.get("reasons"), market_stress.get("metrics"),
                    )
                    self.evaluate_market_performance(
                        market, main_candles, timeframe="15m",
                        instrument_context=instrument_context,
                    )

                    timeframe_data = item.get("timeframes")
                    if not isinstance(timeframe_data, dict):
                        logger.warning("%s: timeframe data unavailable", market)
                        continue

                    # Build one regime snapshot per closed timeframe. 4h and
                    # 1h anchor risk consensus; 15m is a smaller modifier.
                    try:
                        regime_snapshots = {}
                        for regime_timeframe in ("4h", "1h", "15m"):
                            raw_regime_candles = (
                                main_candles if regime_timeframe == "15m"
                                else timeframe_data.get(regime_timeframe)
                            )
                            if not isinstance(raw_regime_candles, (list, tuple, pd.DataFrame)):
                                continue
                            try:
                                # fetch_market_data has already validated and
                                # closed-candle filtered each timeframe. Reuse
                                # that data directly to avoid duplicate
                                # normalization and preserve the main scan path.
                                regime_candles = (
                                    raw_regime_candles.copy()
                                    if isinstance(raw_regime_candles, pd.DataFrame)
                                    else pd.DataFrame(raw_regime_candles)
                                )
                                regime_candles.columns = [
                                    str(column).strip().lower()
                                    for column in regime_candles.columns
                                ]
                                regime_indicators = TechnicalIndicators.calculate(
                                    regime_candles
                                )
                                regime_snapshots[regime_timeframe] = (
                                    MarketRegimeEngine().analyze(
                                        regime_candles, regime_indicators
                                    )
                                )
                            except ValueError as exc:
                                # Insufficient closed candles are a normal
                                # warm-up/data-coverage condition, not an
                                # unexpected application crash. Keep the
                                # timeframe unavailable and surface it clearly.
                                logger.warning(
                                    "%s %s regime snapshot unavailable: %s",
                                    market, regime_timeframe, exc,
                                )
                            except Exception:
                                logger.exception(
                                    "%s %s regime snapshot failed",
                                    market, regime_timeframe,
                                )
                        consensus_engine = getattr(
                            self, "regime_consensus_engine",
                            RegimeConsensusEngine(),
                        )
                        regime_consensus = consensus_engine.analyze(
                            regime_snapshots
                        )
                        item["regime_consensus"] = regime_consensus
                        logger.info(
                            "%s | MULTI-TIMEFRAME REGIME CONSENSUS | "
                            "status=%s multiplier=%s reasons=%s regimes=%s",
                            market,
                            regime_consensus.get("status"),
                            regime_consensus.get("risk_multiplier"),
                            regime_consensus.get("reasons"),
                            regime_consensus.get("timeframe_regimes"),
                        )
                    except Exception:
                        logger.exception(
                            "%s multi-timeframe regime consensus failed", market
                        )
                        item["regime_consensus"] = {
                            "status": "UNKNOWN",
                            # A failed consensus monitor must not imply
                            # normal market conditions.
                            "risk_multiplier": 0.75,
                            "reasons": ["REGIME_CONSENSUS_MONITOR_EXCEPTION"],
                            "timeframe_regimes": {},
                            "mode": "PAPER_ONLY",
                        }

                    for signal_timeframe in self.SIGNAL_TIMEFRAMES:
                        raw_candles = timeframe_data.get(signal_timeframe)
                        if not isinstance(raw_candles, (list, tuple)) or not raw_candles:
                            logger.warning(
                                "%s %s signal skipped: candles unavailable",
                                market, signal_timeframe,
                            )
                            continue

                        try:
                            candles = self.normalize_candles(raw_candles)
                            if hasattr(candles, "columns") and "time" in candles.columns:
                                last_open = candles["time"].iloc[-1]
                            elif isinstance(candles, (list, tuple)) and candles:
                                last_open = candles[-1].get("time")
                            else:
                                raise ValueError("Signal timeframe candles have no timestamps")
                            last_open = float(last_open)
                            if last_open < 100_000_000_000:
                                last_open *= 1000
                            last_close_time = int(last_open) + INTERVALS[signal_timeframe]
                            age_minutes = max(
                                0.0, (now_ms - last_close_time) / 60000.0
                            )
                            max_age = TIMEFRAME_MAX_AGE_MINUTES[signal_timeframe]
                            if age_minutes > max_age:
                                logger.warning(
                                    "%s %s signal skipped: stale closed candle %.1f min (max %.1f)",
                                    market, signal_timeframe, age_minutes, max_age,
                                )
                                continue

                            self.evaluate_market_performance(
                                market, candles, timeframe=signal_timeframe,
                                instrument_context=instrument_context,
                            )
                            signal_item = {
                                **item,
                                "candles": candles,
                                "age_minutes": age_minutes,
                                "signal_timeframe": signal_timeframe,
                            }
                            payload = self.analyze_market(
                                market, signal_item, timeframe=signal_timeframe
                            )
                            if payload is not None:
                                signal_candidates.append(payload)

                        except Exception:
                            logger.exception(
                                "%s %s analysis cycle failed",
                                market, signal_timeframe,
                            )

                except Exception:
                    logger.exception("%s market cycle failed", market)

            # Compare BTC and XAU candidates before dispatch.
            # Select one best 4h signal globally per UTC four-hour slot,
            # plus one exceptional 1h signal globally per UTC hour.
            for candidate_timeframe in ("4h", "1h"):
                eligible = [
                    candidate for candidate in signal_candidates
                    if str(candidate.get("timeframe") or "").lower()
                    == candidate_timeframe
                ]
                if not eligible:
                    continue
                best_candidate = max(
                    eligible,
                    key=lambda candidate: float(candidate.get("quality_score", 0.0)),
                )
                logger.info(
                    "SIGNAL DISPATCH | timeframe=%s selected=%s %s score=%s candidates=%d",
                    candidate_timeframe,
                    best_candidate.get("market"),
                    best_candidate.get("signal"),
                    best_candidate.get("quality_score"),
                    len(eligible),
                )
                self.register_and_send(best_candidate)

            # Read-only research feedback: no strategy, signal, or risk mutation.
            self.collect_paper_research_diagnostics()

        finally:
            try:
                self.performance.save()
            except Exception:
                logger.exception("Paper performance save failed")

            try:
                self.telegram.close()
            except Exception:
                logger.exception("Telegram session close failed")



if __name__ == "__main__":
    UltimateAI().run()
