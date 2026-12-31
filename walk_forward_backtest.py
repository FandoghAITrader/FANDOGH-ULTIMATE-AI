"""Deterministic, no-lookahead PAPER walk-forward evaluator.

The signal provider receives only candles that have fully closed before the
entry candle. Orders are simulated at the following candle's open. No live
orders, exchange calls, or parameter optimization are performed here.
"""
import math
from statistics import median

import pandas as pd

from risk_engine import RiskEngine
from position_sizing import calculate_position_size, split_position_into_thirds
from backtest_statistics import evaluate_trade_sample, evaluate_execution_cost_stress
from profitability_evidence import evaluate_profitability_evidence
from signal_context_diagnostics import summarize_signal_context
from execution_cost_engine import ExecutionCostEngine
from orderbook_archive_loader import load_orderbook_snapshot
from orderbook_observation_diagnostics import summarize_orderbook_observations
from market_data import INTERVALS


class WalkForwardBacktester:
    REQUIRED_COLUMNS = ("time", "open", "high", "low", "close", "volume")

    def __init__(self, risk_engine=None):
        self.risk_engine = risk_engine or RiskEngine()

    @staticmethod
    def _finite(value):
        if isinstance(value, bool):
            return False
        try:
            return math.isfinite(float(value))
        except (TypeError, ValueError, OverflowError):
            return False

    @classmethod
    def _validate_candles(cls, candles):
        if not isinstance(candles, pd.DataFrame):
            raise ValueError("candles must be a pandas DataFrame")
        missing = [name for name in cls.REQUIRED_COLUMNS if name not in candles]
        if missing:
            raise ValueError("Missing candle columns: " + ", ".join(missing))
        frame = candles.loc[:, list(cls.REQUIRED_COLUMNS)].copy()
        for name in cls.REQUIRED_COLUMNS:
            frame[name] = pd.to_numeric(frame[name], errors="coerce")
        if frame.isna().any().any():
            raise ValueError("Candle data contains missing or non-numeric values")
        if not all(math.isfinite(float(x)) for x in frame.to_numpy().ravel()):
            raise ValueError("Candle data contains non-finite values")
        if (frame["time"] <= 0).any() or (frame["volume"] < 0).any():
            raise ValueError("Invalid candle timestamp or volume")
        if (frame[["open", "high", "low", "close"]] <= 0).any().any():
            raise ValueError("Candle prices must be positive")
        if (frame["high"] < frame["low"]).any():
            raise ValueError("Candle high is below low")
        if (frame["high"] < frame[["open", "close"]].max(axis=1)).any():
            raise ValueError("Candle high is inconsistent with OHLC")
        if (frame["low"] > frame[["open", "close"]].min(axis=1)).any():
            raise ValueError("Candle low is inconsistent with OHLC")
        frame = frame.sort_values("time").reset_index(drop=True)
        if frame["time"].duplicated().any():
            raise ValueError("Duplicate candle timestamps are not allowed")
        if not frame["time"].is_monotonic_increasing:
            raise ValueError("Candle timestamps must be chronological")
        return frame

    @staticmethod
    def _trade_result(direction, entry, stop, targets, highest, exit_price=None, weights=None):
        risk = abs(entry - stop)
        if risk <= 0:
            return None
        weights = weights or [1.0 / 3.0] * 3
        if len(weights) != 3 or any(not math.isfinite(float(x)) or float(x) < 0 for x in weights):
            return None
        if not math.isclose(sum(weights), 1.0, rel_tol=1e-9, abs_tol=1e-9):
            return None
        realized = sum(
            (((targets[i] - entry) if direction == "LONG" else (entry - targets[i])) / risk) * weights[i]
            for i in range(highest)
        )
        if exit_price is None:
            return realized - sum(weights[highest:])
        remaining_r = (
            (exit_price - entry) / risk
            if direction == "LONG"
            else (entry - exit_price) / risk
        )
        return realized + remaining_r * sum(weights[highest:])


    @staticmethod
    def _trade_costs(direction, entry, exit_prices, position_size, cost_model, instrument_type):
        """Estimate perpetual fees/slippage; net PnL remains withheld until funding."""
        if (
            instrument_type != "USDT_PERPETUAL"
            or not isinstance(cost_model, dict)
            or not isinstance(position_size, dict)
        ):
            return None
        try:
            fee_rate = float(cost_model["fee_rate"])
            slippage_bps = float(cost_model["slippage_bps"])
            quantity = float(position_size["underlying_quantity"])
            entry = float(entry)
            exits = [float(value) for value in exit_prices]
        except (KeyError, TypeError, ValueError, OverflowError):
            return None
        if (
            not math.isfinite(fee_rate) or not 0 <= fee_rate < 0.05
            or not math.isfinite(slippage_bps) or not 0 <= slippage_bps <= 1000
            or not math.isfinite(quantity) or quantity <= 0
            or not exits or not all(math.isfinite(value) and value > 0 for value in exits)
            or direction not in ("LONG", "SHORT")
            or not math.isfinite(entry) or entry <= 0
        ):
            return None
        legs = split_position_into_thirds(position_size)
        if legs is None:
            return None
        if len(exits) == 3:
            exit_quantities = legs
        elif len(exits) >= 1:
            exit_quantities = legs[:len(exits) - 1] + [sum(legs[len(exits) - 1:])]
        else:
            return None
        if len(exit_quantities) != len(exits):
            return None
        slip = slippage_bps / 10000.0
        entry_fill = entry * (1 + slip if direction == "LONG" else 1 - slip)
        gross_pnl = pnl_after_slippage = exit_notional = 0.0
        for raw_exit, units in zip(exits, exit_quantities):
            exit_fill = raw_exit * (1 - slip if direction == "LONG" else 1 + slip)
            if direction == "LONG":
                gross_pnl += units * (raw_exit - entry)
                pnl_after_slippage += units * (exit_fill - entry_fill)
            else:
                gross_pnl += units * (entry - raw_exit)
                pnl_after_slippage += units * (entry_fill - exit_fill)
            exit_notional += units * exit_fill
        fees = fee_rate * (quantity * entry_fill + exit_notional)
        slippage_cost = gross_pnl - pnl_after_slippage
        before_funding = pnl_after_slippage - fees
        return {
            "gross_pnl": round(gross_pnl, 8),
            "fees": round(fees, 8),
            "slippage_bps": slippage_bps,
            "slippage_cost": round(slippage_cost, 8),
            "net_pnl_before_funding": round(before_funding, 8),
            "net_pnl": None,
            "funding_included": False,
            "net_pnl_status": "FUNDING_NOT_INCLUDED",
            "fee_rate": fee_rate,
            "cost_model_source": str(cost_model.get("source", "EXPLICIT_CONFIGURATION")),
        }


    def _simulate_trade(self, frame, entry_index, direction, atr, balance, risk_percent, tick_size, trading_rules=None, cost_model=None):
        if isinstance(trading_rules, dict) and trading_rules.get("instrument_type") != "USDT_PERPETUAL":
            return {"status":"REJECTED","entry_index":entry_index,"exit_index":None,
                    "direction":direction,"entry":float(frame.iloc[entry_index]["open"]),
                    "stop_loss":None,"take_profits":[],"risk_budget":None,
                    "highest_target_hit":0,"gross_r":None,"position_size":None,
                    "reason":"NON_PERPETUAL_INSTRUMENT_REJECTED"}
        entry = float(frame.iloc[entry_index]["open"])
        engine_risk_percent = float(getattr(self.risk_engine, "max_risk_percent", 1.0))
        if not math.isfinite(engine_risk_percent) or engine_risk_percent <= 0:
            raise ValueError("Risk engine has invalid max_risk_percent")
        adjusted_balance = balance * risk_percent / engine_risk_percent
        risk = self.risk_engine.calculate(direction=direction, entry=entry, atr=atr,
            account_balance=adjusted_balance, tick_size=tick_size)
        stop = float(risk["stop_loss"])
        targets = [float(value) for value in risk["take_profits"]]
        position_size = None
        if trading_rules is not None:
            try:
                position_size = calculate_position_size({"direction": direction, "entry":entry,"stop_loss":stop,
                    "risk_amount":risk["risk_amount"]}, trading_rules, cost_model)
                if split_position_into_thirds(position_size) is None:
                    return {"status":"REJECTED","entry_index":entry_index,"exit_index":None,
                        "direction":direction,"entry":entry,"stop_loss":stop,
                        "take_profits":targets,"risk_budget":risk.get("risk_amount"),
                        "highest_target_hit":0,"gross_r":None,"position_size":None,
                        "reason":"UNREPRESENTABLE_PARTIAL_EXIT_LOT_SIZE"}
            except (KeyError, TypeError, ValueError) as error:
                return {"status":"REJECTED","entry_index":entry_index,"exit_index":None,
                    "direction":direction,"entry":entry,"stop_loss":stop,
                    "take_profits":targets,"risk_budget":risk.get("risk_amount"),
                    "highest_target_hit":0,"gross_r":None,"position_size":None,
                    "reason":"EXCHANGE_POSITION_SIZE_REJECTED","sizing_error":str(error)}
        exit_weights = None
        if position_size is not None:
            exit_legs = split_position_into_thirds(position_size)
            if exit_legs is None:
                return {"status":"REJECTED","entry_index":entry_index,"exit_index":None,
                    "direction":direction,"entry":entry,"stop_loss":stop,
                    "take_profits":targets,"risk_budget":risk.get("risk_amount"),
                    "highest_target_hit":0,"gross_r":None,"position_size":None,
                    "reason":"UNREPRESENTABLE_PARTIAL_EXIT_LOT_SIZE"}
            exit_total = sum(exit_legs)
            exit_weights = [value / exit_total for value in exit_legs]
        highest = 0
        target_hit_indices = [None,None,None]
        for index in range(entry_index,len(frame)):
            candle = frame.iloc[index]
            if direction == "LONG":
                stop_hit = float(candle["low"]) <= stop
                hit_targets = [i+1 for i,target in enumerate(targets) if float(candle["high"]) >= target]
            else:
                stop_hit = float(candle["high"]) >= stop
                hit_targets = [i+1 for i,target in enumerate(targets) if float(candle["low"]) <= target]
            new_highest = max([highest]+hit_targets)
            if stop_hit and new_highest > highest:
                return {"status":"AMBIGUOUS","entry_index":entry_index,"exit_index":index,
                    "direction":direction,"entry":entry,"stop_loss":stop,"take_profits":targets,
                    "risk_budget":risk.get("risk_amount"),"position_size":position_size,
                    "highest_target_hit":highest,"gross_r":None,
                    "reason":"STOP_AND_TARGET_TOUCHED_SAME_CANDLE"}
            for target_index in range(highest,new_highest):
                target_hit_indices[target_index] = index
            if stop_hit:
                stop_fill = min(stop,float(candle["open"])) if direction == "LONG" else max(stop,float(candle["open"]))
                return {"status":"CLOSED","entry_index":entry_index,"exit_index":index,
                    "exit_candle_time":int(candle["time"]),
                    "target_hit_candle_times":[int(frame.iloc[x]["time"]) if x is not None else None for x in target_hit_indices],
                    "direction":direction,"entry":entry,"stop_loss":stop,"exit_price":stop_fill,
                    "take_profits":targets,"risk_budget":risk.get("risk_amount"),
                    "position_size":position_size,
                    "costs":self._trade_costs(direction,entry,targets[:highest]+[stop_fill],
                        position_size,cost_model,(trading_rules or {}).get("instrument_type")),
                    "highest_target_hit":highest,
                    "gross_r":self._trade_result(direction,entry,stop,targets,highest,exit_price=stop_fill,weights=exit_weights),
                    "reason":"STOP_LOSS"}
            highest = new_highest
            if highest == 3:
                return {"status":"CLOSED","entry_index":entry_index,"exit_index":index,
                    "exit_candle_time":int(candle["time"]),
                    "target_hit_candle_times":[int(frame.iloc[x]["time"]) if x is not None else None for x in target_hit_indices],
                    "direction":direction,"entry":entry,"stop_loss":stop,"take_profits":targets,
                    "risk_budget":risk.get("risk_amount"),"position_size":position_size,
                    "costs":self._trade_costs(direction,entry,targets,position_size,cost_model,
                        (trading_rules or {}).get("instrument_type")),
                    "highest_target_hit":highest,
                    "gross_r":self._trade_result(
                        direction,entry,stop,targets,highest,
                        weights=exit_weights),
                    "reason":"TP3"}
        return {"status":"UNRESOLVED","entry_index":entry_index,"exit_index":None,
            "direction":direction,"entry":entry,"stop_loss":stop,"take_profits":targets,
            "risk_budget":risk.get("risk_amount"),"position_size":position_size,
            "highest_target_hit":highest,"gross_r":None,
            "reason":"END_OF_TEST_WINDOW_BEFORE_EXIT"}

    @staticmethod
    def _summarize(trades):
        measured_trades = [
            item for item in trades
            if item.get("status") == "CLOSED" and item.get("gross_r") is not None
        ]
        measured = [float(item["gross_r"]) for item in measured_trades]
        measured_timestamps = [item.get("entry_candle_time") for item in measured_trades]
        wins = [value for value in measured if value > 0]
        losses = [value for value in measured if value < 0]
        gross_profit = sum(wins)
        gross_loss = abs(sum(losses))
        equity = peak = max_drawdown = 0.0
        for value in measured:
            equity += value
            peak = max(peak, equity)
            max_drawdown = max(max_drawdown, peak - equity)

        closed = [item for item in trades if item.get("status") == "CLOSED"]
        quote_scenarios = [
            item.get("quote_crossing_cost_scenario")
            for item in closed
            if isinstance(item.get("quote_crossing_cost_scenario"), dict)
            and item["quote_crossing_cost_scenario"].get("status")
            == "COMPLETE_QUOTE_CROSSING_ESTIMATE_BEFORE_FUNDING"
        ]
        quote_scenario_complete = bool(closed) and len(quote_scenarios) == len(closed)
        cost_records = [
            item["costs"] for item in closed
            if isinstance(item.get("costs"), dict)
            and item["costs"].get("net_pnl_before_funding") is not None
        ]
        complete_cost_coverage = bool(closed) and len(cost_records) == len(closed)
        has_perpetual = any(
            item.get("net_pnl") is None
            or not item.get("funding_included")
            for item in cost_records
        )
        if not complete_cost_coverage:
            net_status = "INCOMPLETE_COST_COVERAGE" if closed else "NO_CLOSED_TRADES"
        elif has_perpetual:
            net_status = "FUNDING_NOT_INCLUDED"
        elif all(item.get("funding_included") for item in cost_records):
            net_status = "COMPLETE_WITH_HISTORICAL_FUNDING"
        else:
            net_status = "FUNDING_NOT_INCLUDED"

        return {
            "closed_trades": len(measured),
            "wins": len(wins),
            "losses": len(losses),
            "win_rate_percent": round(len(wins) / len(measured) * 100, 2) if measured else None,
            "expectancy_gross_r": round(sum(measured) / len(measured), 6) if measured else None,
            "profit_factor": round(gross_profit / gross_loss, 6) if gross_loss > 0 else None,
            "max_drawdown_r": round(max_drawdown, 6),
            "total_gross_r": round(sum(measured), 6),
            "ambiguous_trades": sum(item.get("status") == "AMBIGUOUS" for item in trades),
            "unresolved_trades": sum(item.get("status") == "UNRESOLVED" for item in trades),
            "rejected_entries": sum(item.get("status") == "REJECTED" for item in trades),
            "costs_included": complete_cost_coverage,
            "cost_coverage_trades": len(cost_records),
            "cost_missing_trades": len(closed) - len(cost_records),
            "net_pnl_status": net_status,
            "net_pnl": (
                round(sum(item["net_pnl"] for item in cost_records), 8)
                if complete_cost_coverage and not has_perpetual else None
            ),
            "net_pnl_before_funding": (
                round(sum(item["net_pnl_before_funding"] for item in cost_records), 8)
                if complete_cost_coverage else None
            ),
            "quote_crossing_scenario_status": (
                "COMPLETE_BEFORE_FUNDING" if quote_scenario_complete
                else ("INCOMPLETE_COVERAGE" if closed else "NO_CLOSED_TRADES")
            ),
            "quote_crossing_scenario_trades": len(quote_scenarios),
            "quote_crossing_scenario_missing_trades": len(closed) - len(quote_scenarios),
            "quote_crossing_pnl_before_funding_usdt": (
                round(sum(item["pnl_before_funding_usdt"] for item in quote_scenarios), 8)
                if quote_scenario_complete else None
            ),
            "quote_crossing_net_pnl_usdt": None,
            "statistical_evaluation": evaluate_trade_sample(measured, measured_timestamps),
            "funding_excluded_trades": sum(
                item.get("net_pnl") is None
                for item in cost_records
            ),
            "profitability_evidence": evaluate_profitability_evidence(trades),
            "execution_cost_stress": evaluate_execution_cost_stress(trades),
        }

    @classmethod
    def _summarize_by_execution_class(cls, trades):
        """Separate validated perpetual PAPER trades from unclassified research rows."""
        grouped = {}
        for trade in trades:
            if not isinstance(trade, dict):
                continue
            execution_class = trade.get("execution_class")
            if execution_class not in ("PERPETUAL_PAPER", "UNCLASSIFIED", "INVALID_INSTRUMENT_REJECTED"):
                execution_class = "UNCLASSIFIED"
            grouped.setdefault(execution_class, []).append(trade)
        return {
            execution_class: cls._summarize(items)
            for execution_class, items in sorted(grouped.items())
        }

    @classmethod
    def _summarize_by_strategy(cls, trades):
        """Keep strategy performance separate; never hide weak strategies in a total."""
        grouped = {}
        for trade in trades:
            if not isinstance(trade, dict):
                continue
            strategy = str(trade.get("strategy") or "UNKNOWN")
            grouped.setdefault(strategy, []).append(trade)
        return {
            strategy: cls._summarize(items)
            for strategy, items in sorted(grouped.items())
        }

    @classmethod
    def _summarize_by_regime(cls, trades):
        """Keep out-of-sample results separated by the regime observed at entry."""
        grouped = {}
        for trade in trades:
            if not isinstance(trade, dict):
                continue
            context = trade.get("signal_context")
            regime = (
                context.get("market_regime")
                if isinstance(context, dict) else None
            ) or trade.get("regime") or "UNKNOWN"
            grouped.setdefault(str(regime).upper(), []).append(trade)
        return {
            regime: cls._summarize(items)
            for regime, items in sorted(grouped.items())
        }

    @staticmethod
    def _summarize_fold_stability(folds):
        """Describe consistency across non-overlapping out-of-sample folds."""
        if not isinstance(folds, (list, tuple)):
            raise ValueError("folds must be a list or tuple")
        values = []
        net_values = []
        for fold in folds:
            if not isinstance(fold, dict) or not isinstance(fold.get("trades"), dict):
                continue
            summary = fold["trades"]
            expectancy = summary.get("expectancy_gross_r")
            count = summary.get("closed_trades", 0)
            if (
                isinstance(count, bool) or not isinstance(count, int) or count <= 0
                or isinstance(expectancy, bool)
            ):
                continue
            try:
                expectancy = float(expectancy)
            except (TypeError, ValueError, OverflowError):
                continue
            if math.isfinite(expectancy):
                values.append(expectancy)
            net = summary.get("net_pnl")
            if summary.get("net_pnl_status") == "COMPLETE_WITH_HISTORICAL_FUNDING":
                try:
                    net = float(net)
                except (TypeError, ValueError, OverflowError):
                    net = None
                if net is not None and math.isfinite(net):
                    net_values.append(net)
        positives = sum(value > 0 for value in values)
        return {
            "status": "AVAILABLE" if values else "NO_MEASURED_FOLDS",
            "measured_folds": len(values),
            "positive_expectancy_folds": positives,
            "positive_expectancy_fold_rate_percent": (
                round(100.0 * positives / len(values), 2) if values else None
            ),
            "median_expectancy_gross_r": (
                round(float(median(values)), 6)
                if values else None
            ),
            "worst_fold_expectancy_gross_r": round(min(values), 6) if values else None,
            "best_fold_expectancy_gross_r": round(max(values), 6) if values else None,
            "funding_complete_net_folds": len(net_values),
            "positive_net_folds": sum(value > 0 for value in net_values),
            "median_net_pnl": (
                round(float(median(net_values)), 8)
                if net_values else None
            ),
            "interpretation": (
                "Fold consistency is a stability diagnostic, not proof of future profitability. "
                "Gross expectancy and fully funded net PnL are reported separately."
            ),
        }

    @staticmethod
    def _capture_exit_execution_observations(
        trade, archive_root, market, timeframe, trading_rules, cost_model, atr,
    ):
        """Capture post-candle Toobit quotes for every simulated exit leg.

        These are historical top-of-book observations, never assumed fills.
        A quote must occur after the exit candle closes and within the
        configured archive tolerance; missing evidence is kept explicit.
        """
        if not isinstance(trade, dict) or trade.get("status") != "CLOSED":
            return []
        position = trade.get("position_size")
        if not isinstance(position, dict):
            return []
        try:
            total_quantity = float(position["underlying_quantity"])
        except (KeyError, TypeError, ValueError, OverflowError):
            return []
        if not math.isfinite(total_quantity) or total_quantity <= 0:
            return []

        reason = trade.get("reason")
        highest = trade.get("highest_target_hit")
        if isinstance(highest, bool) or not isinstance(highest, int) or not 0 <= highest <= 3:
            return []
        targets = trade.get("take_profits")
        target_times = trade.get("target_hit_candle_times")
        if not isinstance(targets, (list, tuple)) or len(targets) != 3:
            return []
        if not isinstance(target_times, (list, tuple)) or len(target_times) != 3:
            return []

        legs = []
        if reason == "TP3" and highest == 3:
            for index in range(3):
                legs.append((f"TP{index + 1}", targets[index], target_times[index]))
        elif reason == "STOP_LOSS":
            for index in range(highest):
                legs.append((f"TP{index + 1}", targets[index], target_times[index]))
            legs.append(("STOP_LOSS", trade.get("exit_price"), trade.get("exit_candle_time")))
        else:
            return []

        # Archived top-of-book observations are currently retained only
        # for the validated archive cadence. The live PAPER lifecycle may use
        # 1m candles, but that does not imply a matching 1m order-book archive.
        supported_archive_timeframes = {"5m", "15m", "1h", "4h"}
        interval_ms = (
            INTERVALS.get(timeframe)
            if timeframe in supported_archive_timeframes else None
        )
        if interval_ms is None:
            return [{
                "level": level,
                "status": "UNAVAILABLE",
                "reason": "UNSUPPORTED_TIMEFRAME_FOR_EXIT_QUOTE",
                "observation_type": "POST_CANDLE_TOP_OF_BOOK_OBSERVATION_NOT_EXECUTION",
            } for level, _, _ in legs]

        try:
            multiplier = float(trading_rules["contract_multiplier"])
            if (
                trading_rules.get("instrument_type") != "USDT_PERPETUAL"
                or not math.isfinite(multiplier) or multiplier <= 0
            ):
                raise ValueError("invalid perpetual contract metadata")
        except (KeyError, TypeError, ValueError, OverflowError):
            return [{
                "level": level,
                "status": "UNAVAILABLE",
                "reason": "INVALID_PERPETUAL_CONTRACT_METADATA",
                "observation_type": "POST_CANDLE_TOP_OF_BOOK_OBSERVATION_NOT_EXECUTION",
            } for level, _, _ in legs]

        fee_rate = cost_model.get("fee_rate") if isinstance(cost_model, dict) else None
        lot_keys = ("contract_quantity_step", "underlying_step_size", "min_underlying_quantity")
        has_lot_metadata = any(key in position for key in lot_keys)
        if has_lot_metadata:
            if not all(key in position for key in lot_keys):
                exit_quantities = None
            else:
                full_lot_legs = split_position_into_thirds(position)
                if full_lot_legs is None:
                    exit_quantities = None
                elif len(legs) == 3:
                    exit_quantities = full_lot_legs
                else:
                    exit_quantities = (
                        full_lot_legs[:len(legs) - 1]
                        + [sum(full_lot_legs[len(legs) - 1:])]
                    )
            if exit_quantities is None or len(exit_quantities) != len(legs):
                return [{
                    "level": level,
                    "status": "UNAVAILABLE",
                    "reason": "INVALID_OR_INCOMPLETE_EXIT_LOT_METADATA",
                    "observation_type": "POST_CANDLE_TOP_OF_BOOK_OBSERVATION_NOT_EXECUTION",
                } for level, _, _ in legs]
            if not math.isclose(sum(exit_quantities), total_quantity, rel_tol=1e-8, abs_tol=1e-10):
                return [{
                    "level": level,
                    "status": "UNAVAILABLE",
                    "reason": "EXIT_LOT_QUANTITY_MISMATCH",
                    "observation_type": "POST_CANDLE_TOP_OF_BOOK_OBSERVATION_NOT_EXECUTION",
                } for level, _, _ in legs]
        else:
            # Current all-in-risk positions must carry exchange lot metadata.
            # Equal-third estimates are reserved for older archived positions.
            if "estimated_total_stop_risk_usdt" in position:
                return [{
                    "level": level,
                    "status": "UNAVAILABLE",
                    "reason": "MISSING_EXIT_LOT_METADATA_FOR_CURRENT_PERPETUAL",
                    "observation_type": "POST_CANDLE_TOP_OF_BOOK_OBSERVATION_NOT_EXECUTION",
                } for level, _, _ in legs]
            base_quantity = total_quantity / 3.0
            exit_quantities = [
                base_quantity if index < len(legs) - 1
                else total_quantity - base_quantity * (len(legs) - 1)
                for index in range(len(legs))
            ]

        observations = []
        for (level, theoretical_price, candle_time), quantity in zip(legs, exit_quantities):
            base = {
                "level": level,
                "status": "UNAVAILABLE",
                "reason": None,
                "observation_type": "POST_CANDLE_TOP_OF_BOOK_OBSERVATION_NOT_EXECUTION",
                "quantity_underlying": quantity,
            }
            try:
                if isinstance(candle_time, bool) or candle_time is None:
                    raise ValueError("missing exit candle timestamp")
                candle_open_ms = int(candle_time)
                if candle_open_ms <= 0:
                    raise ValueError("invalid exit candle timestamp")
                candle_close_ms = candle_open_ms + interval_ms
                decision_time_ms = candle_close_ms + int(
                    ExecutionCostEngine.MAX_BOOK_AGE_SECONDS * 1000
                )
                book = load_orderbook_snapshot(
                    archive_root,
                    market,
                    decision_time_ms,
                    max_age_seconds=ExecutionCostEngine.MAX_BOOK_AGE_SECONDS,
                )
                if not isinstance(book, dict) or book.get("status") != "OK":
                    raise ValueError(
                        book.get("reason", "exit order-book snapshot unavailable")
                        if isinstance(book, dict) else "invalid order-book snapshot"
                    )
                context = {
                    "data_source": book.get("data_source"),
                    "instrument_type": book.get("instrument_type"),
                    "contract_symbol": book.get("contract_symbol"),
                    "best_bid": book.get("best_bid"),
                    "best_ask": book.get("best_ask"),
                    "book_mid_price": book.get("book_mid_price"),
                    "book_time": book.get("book_time"),
                    "contract_multiplier": multiplier,
                    "atr": atr,
                }
                observation = ExecutionCostEngine.estimate_exit_observation(
                    market=market,
                    direction=trade.get("direction"),
                    theoretical_exit_price=theoretical_price,
                    exit_quantity=quantity,
                    position_size=position,
                    market_context=context,
                    candle_time=candle_open_ms,
                    interval_ms=interval_ms,
                    fee_rate=fee_rate,
                    now_ms=decision_time_ms,
                )
                observation.update({
                    "level": level,
                    "observation_type": "POST_CANDLE_TOP_OF_BOOK_OBSERVATION_NOT_EXECUTION",
                    "theoretical_exit_price": theoretical_price,
                    "book_source": book.get("book_source"),
                    "book_age_seconds_at_archive_cutoff": book.get("book_age_seconds"),
                })
                observations.append(observation)
            except (OSError, ValueError, TypeError, KeyError, OverflowError) as error:
                base["reason"] = f"{type(error).__name__}: {error}"
                observations.append(base)
        return observations

    @staticmethod
    def _quote_crossing_cost_scenario(trade, cost_model):
        """Estimate conservative quote-crossing PnL; never treat quotes as fills."""
        base = {
            "status": "UNAVAILABLE",
            "scope": "OBSERVED_TOP_OF_BOOK_CROSSING_SCENARIO_NOT_EXECUTION",
            "diagnostic_only": True,
            "gross_pnl_theoretical_usdt": None,
            "entry_adverse_cost_usdt": None,
            "exit_adverse_cost_usdt": None,
            "total_quote_adverse_cost_usdt": None,
            "fees_estimate_usdt": None,
            "pnl_before_funding_usdt": None,
            "net_pnl_usdt": None,
            "funding_status": "NOT_INCLUDED",
            "market_impact_status": "NOT_ESTIMATED_UNVERIFIED_DEPTH_UNIT",
        }
        if not isinstance(trade, dict) or trade.get("status") != "CLOSED":
            base["status"] = "NOT_CLOSED"
            return base
        costs = trade.get("costs")
        entry = trade.get("entry_execution_observation")
        exits = trade.get("exit_execution_observations")
        if not isinstance(costs, dict) or not isinstance(entry, dict) or not isinstance(exits, list):
            base["status"] = "QUOTE_EVIDENCE_MISSING"
            return base
        if (
            entry.get("entry_quote_status") != "OK"
            or entry.get("observation_type") != "ENTRY_TOP_OF_BOOK_OBSERVATION_NOT_EXECUTION"
        ):
            base["status"] = "ENTRY_QUOTE_UNAVAILABLE"
            return base

        reason = trade.get("reason")
        highest = trade.get("highest_target_hit")
        if isinstance(highest, bool) or not isinstance(highest, int) or not 0 <= highest <= 3:
            base["status"] = "INVALID_EXIT_PATTERN"
            return base
        if reason == "TP3" and highest == 3:
            expected = ["TP1", "TP2", "TP3"]
        elif reason == "STOP_LOSS":
            expected = [f"TP{i}" for i in range(1, highest + 1)] + ["STOP_LOSS"]
        else:
            base["status"] = "UNSUPPORTED_EXIT_PATTERN"
            return base
        by_level = {}
        for observation in exits:
            if isinstance(observation, dict) and observation.get("level") in expected:
                level = observation["level"]
                if level in by_level:
                    base["status"] = "DUPLICATE_EXIT_QUOTE_OBSERVATION"
                    return base
                by_level[level] = observation
        if any(level not in by_level for level in expected):
            base["status"] = "INCOMPLETE_EXIT_QUOTE_COVERAGE"
            return base
        if any(
            by_level[level].get("status") != "QUOTE_OBSERVED"
            or by_level[level].get("observation_type")
            != "POST_CANDLE_TOP_OF_BOOK_OBSERVATION_NOT_EXECUTION"
            for level in expected
        ):
            base["status"] = "EXIT_QUOTE_UNAVAILABLE"
            return base

        def finite_nonnegative(value):
            if isinstance(value, bool):
                return None
            try:
                number = float(value)
            except (TypeError, ValueError, OverflowError):
                return None
            return number if math.isfinite(number) and number >= 0 else None

        gross = costs.get("gross_pnl")
        entry_adverse = finite_nonnegative(entry.get("entry_quote_adverse_cost_usdt"))
        exit_adverse_values = [
            finite_nonnegative(by_level[level].get(
                "adverse_vs_theoretical_exit_usdt_estimate"
            ))
            for level in expected
        ]
        if (
            isinstance(gross, bool)
            or not WalkForwardBacktester._finite(gross)
            or entry_adverse is None
            or any(value is None for value in exit_adverse_values)
        ):
            base["status"] = "INVALID_QUOTE_COST_EVIDENCE"
            return base
        position = trade.get("position_size")
        total_quantity = (
            finite_nonnegative(position.get("underlying_quantity"))
            if isinstance(position, dict) else None
        )
        if total_quantity is None or total_quantity <= 0:
            base["status"] = "EXIT_QUANTITY_DOES_NOT_MATCH_POSITION"
            return base

        lot_keys = (
            "contract_quantity_step", "underlying_step_size",
            "min_underlying_quantity",
        )
        has_lot_metadata = isinstance(position, dict) and any(
            key in position for key in lot_keys
        )
        if has_lot_metadata:
            if not all(key in position for key in lot_keys):
                base["status"] = "INVALID_EXIT_LOT_METADATA"
                return base
            from position_sizing import split_position_into_thirds
            split = split_position_into_thirds(position)
            if split is None:
                base["status"] = "INVALID_EXIT_LOT_METADATA"
                return base
            expected_quantities = (
                split if len(expected) == 3
                else split[:highest] + [sum(split[highest:])]
            )
        else:
            if "estimated_total_stop_risk_usdt" in position:
                base["status"] = "MISSING_CURRENT_EXIT_LOT_METADATA"
                return base
            first = total_quantity / 3.0
            split = [first, first, total_quantity - 2.0 * first]
            expected_quantities = (
                split if len(expected) == 3
                else split[:highest] + [sum(split[highest:])]
            )

        observed_quantities = [
            finite_nonnegative(by_level[level].get("quantity_underlying"))
            for level in expected
        ]
        if (
            len(expected_quantities) != len(expected)
            or any(value is None for value in observed_quantities)
            or any(
                not math.isclose(observed, target, rel_tol=1e-7, abs_tol=1e-10)
                for observed, target in zip(observed_quantities, expected_quantities)
            )
            or not math.isclose(
                sum(observed_quantities), total_quantity,
                rel_tol=1e-7, abs_tol=1e-10,
            )
        ):
            base["status"] = "EXIT_QUANTITY_DOES_NOT_MATCH_LOT_VALID_LEGS"
            return base

        exit_adverse = sum(exit_adverse_values)
        total_adverse = entry_adverse + exit_adverse
        quote_adjusted_before_fees = float(gross) - total_adverse
        base.update({
            "gross_pnl_theoretical_usdt": round(float(gross), 8),
            "entry_adverse_cost_usdt": round(entry_adverse, 8),
            "exit_adverse_cost_usdt": round(exit_adverse, 8),
            "total_quote_adverse_cost_usdt": round(total_adverse, 8),
            "pnl_before_fees_and_funding_usdt": round(quote_adjusted_before_fees, 8),
        })

        configured_fee = (
            cost_model.get("fee_rate")
            if isinstance(cost_model, dict) else None
        )
        fee_values = [finite_nonnegative(entry.get("entry_fee_estimate_usdt"))]
        fee_rates = [entry.get("entry_fee_rate")]
        fee_valid = entry.get("entry_fee_status") == "ESTIMATED_FROM_EXPLICIT_RATE"
        for level in expected:
            observation = by_level[level]
            fee_values.append(finite_nonnegative(observation.get("fee_estimate_usdt")))
            fee_rates.append(observation.get("fee_rate"))
            fee_valid = fee_valid and observation.get("fee_status") == "ESTIMATED_FROM_SNAPSHOTTED_RATE"
        if configured_fee is None or not WalkForwardBacktester._finite(configured_fee):
            fee_valid = False
        else:
            try:
                configured_fee = float(configured_fee)
            except (TypeError, ValueError, OverflowError):
                fee_valid = False
            if fee_valid:
                fee_valid = all(
                    WalkForwardBacktester._finite(rate)
                    and math.isclose(float(rate), configured_fee, rel_tol=1e-10, abs_tol=1e-12)
                    for rate in fee_rates
                )
        if not fee_valid or any(value is None for value in fee_values):
            base["status"] = "COMPLETE_QUOTES_FEES_NOT_CONFIGURED"
            return base
        fees = sum(fee_values)
        base.update({
            "status": "COMPLETE_QUOTE_CROSSING_ESTIMATE_BEFORE_FUNDING",
            "fees_estimate_usdt": round(fees, 8),
            "pnl_before_funding_usdt": round(quote_adjusted_before_fees - fees, 8),
            "net_pnl_usdt": None,
        })
        return base


    def run(
        self,
        candles,
        signal_provider,
        market,
        timeframe,
        warmup=250,
        test_window=250,
        step=None,
        account_balance=1000.0,
        risk_percent=1.0,
        tick_size=None,
        data_source="USER_SUPPLIED_CANDLES",
        trading_rules=None,
        cost_model=None,
        orderbook_archive_root=None,
    ):
        """Evaluate sequential test folds; provider sees only the past prefix.

        signal_provider(history) must return a mapping with signal LONG/SHORT/WAIT
        and ATR measured only from the supplied history. It must not access any
        external future data. Entry is the next candle open.
        """
        frame = self._validate_candles(candles)
        if not callable(signal_provider):
            raise ValueError("signal_provider must be callable")
        if not isinstance(market, str) or not market.strip():
            raise ValueError("market is required")
        if not isinstance(timeframe, str) or not timeframe.strip():
            raise ValueError("timeframe is required")
        if not isinstance(data_source, str) or not data_source.strip():
            raise ValueError("data_source is required")
        for name, value in (("warmup", warmup), ("test_window", test_window)):
            if isinstance(value, bool) or not isinstance(value, int) or value < 2:
                raise ValueError(f"{name} must be an integer >= 2")
        if step is None:
            step = test_window
        if isinstance(step, bool) or not isinstance(step, int) or step < test_window:
            raise ValueError("step must be an integer >= test_window to prevent overlapping test folds")
        if not self._finite(account_balance) or float(account_balance) <= 0:
            raise ValueError("account_balance must be positive and finite")
        if not self._finite(risk_percent) or not 0 < float(risk_percent) <= 1:
            raise ValueError("risk_percent must be between 0 and 1")
        if tick_size is not None and (not self._finite(tick_size) or float(tick_size) <= 0):
            raise ValueError("tick_size must be positive and finite")

        if len(frame) <= warmup + 1:
            raise ValueError("Insufficient candles after warmup for out-of-sample testing")

        all_trades = []
        folds = []
        fold_number = 0
        test_start = warmup

        while test_start < len(frame) - 1:
            fold_number += 1
            test_end = min(test_start + test_window, len(frame))
            fold_trades = []
            # The first out-of-sample signal is formed from exactly the
            # warmup candles; its simulated entry is the next candle open.
            cursor = test_start - 1
            while cursor < test_end - 1:
                history = frame.iloc[:cursor + 1].copy()
                candidate = signal_provider(history)
                if candidate is None:
                    cursor += 1
                    continue
                if not isinstance(candidate, dict):
                    raise ValueError("signal_provider must return a dictionary or None")
                direction = candidate.get("signal", "WAIT")
                if direction == "WAIT":
                    cursor += 1
                    continue
                if direction not in ("LONG", "SHORT"):
                    raise ValueError("signal_provider returned an invalid direction")
                atr = candidate.get("atr")
                if not self._finite(atr) or float(atr) <= 0:
                    raise ValueError("signal_provider returned invalid ATR")
                entry_index = cursor + 1
                entry_price = float(frame.iloc[entry_index]["open"])
                reference_entry = candidate.get("reference_entry")
                max_entry_deviation_atr = candidate.get(
                    "max_entry_deviation_atr", 1.0
                )
                if (
                    reference_entry is not None
                    and (
                        not self._finite(reference_entry)
                        or not self._finite(max_entry_deviation_atr)
                        or float(reference_entry) <= 0
                        or float(max_entry_deviation_atr) < 0
                    )
                ):
                    raise ValueError("Invalid reference entry gap guard")
                if (
                    reference_entry is not None
                    and abs(entry_price - float(reference_entry))
                    > float(atr) * float(max_entry_deviation_atr)
                ):
                    trade = {
                        "status": "REJECTED",
                        "entry_index": entry_index,
                        "exit_index": None,
                        "direction": direction,
                        "entry": entry_price,
                        "stop_loss": None,
                        "take_profits": [],
                        "highest_target_hit": 0,
                        "gross_r": None,
                        "reason": "NEXT_OPEN_EXCEEDED_MAX_ATR_DEVIATION",
                    }
                else:
                    trade = self._simulate_trade(
                        frame.iloc[:test_end],
                        entry_index,
                        direction,
                        float(atr),
                        float(account_balance),
                        float(risk_percent),
                        tick_size,
                        trading_rules=trading_rules,
                        cost_model=cost_model,
                    )
                instrument_type = (
                    trading_rules.get("instrument_type")
                    if isinstance(trading_rules, dict) else None
                )
                if instrument_type == "USDT_PERPETUAL":
                    trade["execution_class"] = "PERPETUAL_PAPER"
                elif isinstance(trading_rules, dict):
                    trade["execution_class"] = "INVALID_INSTRUMENT_REJECTED"
                else:
                    trade["execution_class"] = "UNCLASSIFIED"
                if (
                    orderbook_archive_root is not None
                    and trade.get("position_size") is not None
                    and isinstance(trading_rules, dict)
                    and trading_rules.get("instrument_type") == "USDT_PERPETUAL"
                ):
                    # The next candle open is the simulated entry timestamp.
                    # Only a Toobit snapshot at/before that instant is eligible.
                    entry_time_ms = int(frame.iloc[entry_index]["time"])
                    try:
                        book_context = load_orderbook_snapshot(
                            orderbook_archive_root,
                            market,
                            entry_time_ms,
                            max_age_seconds=ExecutionCostEngine.MAX_BOOK_AGE_SECONDS,
                        )
                        if book_context.get("status") != "OK":
                            observation = {
                                "entry_quote_status": "UNAVAILABLE",
                                "execution_cost_status": "UNAVAILABLE",
                                "reason": book_context.get("reason"),
                                "book_time": None,
                                "book_age_seconds": None,
                                "book_source": "TOOBIT_PERPETUAL_ORDER_BOOK_ARCHIVE",
                            }
                        else:
                            book_context["contract_multiplier"] = float(
                                trading_rules["contract_multiplier"]
                            )
                            book_context["atr"] = float(atr)
                            fee_rate = (
                                cost_model.get("fee_rate")
                                if isinstance(cost_model, dict) else None
                            )
                            observation = ExecutionCostEngine.estimate_entry(
                                market=market,
                                direction=direction,
                                planned_entry=entry_price,
                                position_size=trade["position_size"],
                                market_context=book_context,
                                fee_rate=fee_rate,
                                fee_source=(
                                    cost_model.get("source")
                                    if isinstance(cost_model, dict) else None
                                ),
                                now_ms=entry_time_ms,
                            )
                            observation["book_time"] = book_context["book_time"]
                            observation["book_age_seconds"] = book_context["book_age_seconds"]
                            observation["book_source"] = book_context["book_source"]
                        observation["observation_type"] = (
                            "ENTRY_TOP_OF_BOOK_OBSERVATION_NOT_EXECUTION"
                        )
                        trade["entry_execution_observation"] = observation
                    except (OSError, ValueError, TypeError, KeyError) as error:
                        trade["entry_execution_observation"] = {
                            "entry_quote_status": "ARCHIVE_INVALID_OR_UNAVAILABLE",
                            "execution_cost_status": "UNAVAILABLE",
                            "reason": f"{type(error).__name__}: {error}",
                            "observation_type": (
                                "ENTRY_TOP_OF_BOOK_OBSERVATION_NOT_EXECUTION"
                            ),
                        }
                elif orderbook_archive_root is not None:
                    trade["entry_execution_observation"] = {
                        "entry_quote_status": "POSITION_OR_INSTRUMENT_UNAVAILABLE",
                        "execution_cost_status": "UNAVAILABLE",
                        "observation_type": (
                            "ENTRY_TOP_OF_BOOK_OBSERVATION_NOT_EXECUTION"
                        ),
                    }
                if (
                    orderbook_archive_root is not None
                    and trade.get("status") == "CLOSED"
                    and trade.get("position_size") is not None
                    and isinstance(trading_rules, dict)
                    and trading_rules.get("instrument_type") == "USDT_PERPETUAL"
                ):
                    trade["exit_execution_observations"] = (
                        self._capture_exit_execution_observations(
                            trade=trade,
                            archive_root=orderbook_archive_root,
                            market=market,
                            timeframe=timeframe,
                            trading_rules=trading_rules,
                            cost_model=cost_model,
                            atr=float(atr),
                        )
                    )
                elif orderbook_archive_root is not None:
                    trade["exit_execution_observations"] = []

                if orderbook_archive_root is not None and trade.get("status") == "CLOSED":
                    trade["quote_crossing_cost_scenario"] = (
                        self._quote_crossing_cost_scenario(trade, cost_model)
                    )

                trade.update({
                    "market": market,
                    "timeframe": timeframe,
                    "fold": fold_number,
                    "signal_candle_time": int(frame.iloc[cursor]["time"]),
                    "entry_candle_time": int(frame.iloc[entry_index]["time"]),
                    "quality_score": candidate.get("quality_score"),
                    "strategy": candidate.get("strategy"),
                    "signal_context": (
                        dict(candidate.get("signal_context"))
                        if isinstance(candidate.get("signal_context"), dict)
                        else {}
                    ),
                    "signal_reasons": (
                        list(candidate.get("signal_reasons"))
                        if isinstance(candidate.get("signal_reasons"), (list, tuple))
                        else []
                    ),
                })
                fold_trades.append(trade)
                all_trades.append(trade)
                if trade["status"] == "REJECTED":
                    cursor = entry_index
                    continue
                if trade["exit_index"] is None:
                    break
                cursor = trade["exit_index"] + 1

            fold_summary = self._summarize(fold_trades)
            fold_test_candles = test_end - test_start
            folds.append({
                "fold": fold_number,
                "history_start_time": int(frame.iloc[0]["time"]),
                "test_start_time": int(frame.iloc[test_start]["time"]),
                "test_end_time": int(frame.iloc[test_end - 1]["time"]),
                "test_candles": fold_test_candles,
                "requested_test_window_candles": test_window,
                "test_window_complete": fold_test_candles == test_window,
                "trades": fold_summary,
            })
            test_start += step

        summary = self._summarize(all_trades)
        actual_test_candles = sum(fold["test_candles"] for fold in folds)
        requested_test_candles = test_window * len(folds)
        test_window_complete = bool(folds) and all(
            fold["test_window_complete"] for fold in folds
        )
        return {
            "mode": "PAPER_BACKTEST_ONLY",
            "method": "EXPANDING_HISTORY_NEXT_OPEN_ENTRY",
            "market": market,
            "timeframe": timeframe,
            "data_source": data_source,
            "candles": len(frame),
            "warmup_candles": warmup,
            "test_window_candles": test_window,
            "actual_test_candles": actual_test_candles,
            "test_window_complete": test_window_complete,
            "test_window_status": "COMPLETE" if test_window_complete else "PARTIAL",
            "test_window_coverage_percent": (
                round(actual_test_candles / requested_test_candles * 100, 2)
                if requested_test_candles else 0.0
            ),
            "partial_test_fold_count": sum(
                not fold["test_window_complete"] for fold in folds
            ),
            "step_candles": step,
            "data_start_time": int(frame.iloc[0]["time"]),
            "data_end_time": int(frame.iloc[-1]["time"]),
            "risk_percent": float(risk_percent),
            "entry_model": "NEXT_CANDLE_OPEN",
            "exit_model": (
                "THREE_LOT_VALID_PARTIALS_STOP_OR_TP3"
                if isinstance(trading_rules, dict)
                and trading_rules.get("instrument_type") == "USDT_PERPETUAL"
                else "THREE_EQUAL_PARTIALS_STOP_OR_TP3"
            ),
            "same_candle_stop_target_policy": "AMBIGUOUS_EXCLUDED",
            "lookahead_policy": "SIGNAL_PROVIDER_RECEIVES_ONLY_CLOSED_PREFIX",
            "costs_included": bool(cost_model),
            "cost_model_source": cost_model.get("source") if isinstance(cost_model, dict) else None,
            "funding_policy": (
                "HISTORICAL_SETTLEMENTS_AND_1M_PREFERRED_15M_EXACT_BOUNDARY_MARK_OPEN_PROXY; "
                "WITHHOLD_ON_INCOMPLETE_OR_INTRABAR_AMBIGUITY"
            ),
            "net_pnl": summary.get("net_pnl"),
            "net_pnl_before_funding": summary.get("net_pnl_before_funding"),
            "position_sizing": (
                "TOOBIT_CURRENT_EXCHANGE_RULES"
                if trading_rules is not None else "NOT_APPLIED"
            ),
            "exchange_rules_snapshot": trading_rules,
            "instrument_policy": "TOOBIT_USDT_PERPETUAL_ONLY",
            "spot_execution_supported": False,
            "summary": summary,
            "summary_by_strategy": self._summarize_by_strategy(all_trades),
            "summary_by_regime": self._summarize_by_regime(all_trades),
            "summary_by_execution_class": self._summarize_by_execution_class(all_trades),
            "fold_stability": self._summarize_fold_stability(folds),
            "signal_context_diagnostics": summarize_signal_context(all_trades),
            "orderbook_observation_diagnostics": summarize_orderbook_observations(all_trades),
            "folds": folds,
            "trades": all_trades,
        }
