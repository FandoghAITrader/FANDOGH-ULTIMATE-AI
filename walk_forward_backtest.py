"""Deterministic, no-lookahead PAPER walk-forward evaluator.

The signal provider receives only candles that have fully closed before the
entry candle. Orders are simulated at the following candle's open. No live
orders, exchange calls, or parameter optimization are performed here.
"""
import math
import pandas as pd

from risk_engine import RiskEngine
from position_sizing import calculate_position_size
from backtest_statistics import evaluate_trade_sample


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
    def _trade_result(direction, entry, stop, targets, highest, exit_price=None):
        risk = abs(entry - stop)
        if risk <= 0:
            return None
        realized = sum(
            ((targets[i] - entry) if direction == "LONG" else (entry - targets[i])) / risk / 3.0
            for i in range(highest)
        )
        if exit_price is None:
            return realized - (3 - highest) / 3.0
        remaining_r = (
            (exit_price - entry) / risk
            if direction == "LONG"
            else (entry - exit_price) / risk
        )
        return realized + remaining_r * (3 - highest) / 3.0


    @staticmethod
    def _trade_costs(direction, entry, exit_prices, position_size, cost_model, instrument_type):
        if not isinstance(cost_model, dict) or not isinstance(position_size, dict):
            return None
        try:
            fee_rate = float(cost_model["fee_rate"])
            slippage_bps = float(cost_model["slippage_bps"])
            quantity = float(position_size["underlying_quantity"])
        except (KeyError, TypeError, ValueError, OverflowError):
            return None
        if (
            not math.isfinite(fee_rate) or not 0 <= fee_rate < 0.05
            or not math.isfinite(slippage_bps) or not 0 <= slippage_bps <= 1000
            or not math.isfinite(quantity) or quantity <= 0
            or not exit_prices
            or direction not in ("LONG", "SHORT")
            or instrument_type not in ("SPOT", "USDT_PERPETUAL", "PAPER_SYNTHETIC_SHORT")
            or not math.isfinite(float(entry)) or float(entry) <= 0
        ):
            return None
        slip = slippage_bps / 10000.0
        entry_fill = entry * (1 + slip if direction == "LONG" else 1 - slip)
        gross_pnl = pnl_after_slippage = exit_notional = 0.0
        for index, raw_exit in enumerate(exit_prices):
            units = quantity / 3.0 if index < len(exit_prices) - 1 else quantity - quantity / 3.0 * (len(exit_prices) - 1)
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
        perpetual = instrument_type == "USDT_PERPETUAL"
        synthetic_short = instrument_type == "PAPER_SYNTHETIC_SHORT"
        return {
            "gross_pnl": round(gross_pnl, 8),
            "fees": round(fees, 8),
            "slippage_bps": slippage_bps,
            "slippage_cost": round(slippage_cost, 8),
            "net_pnl_before_funding": round(before_funding, 8),
            "net_pnl": (
                None if perpetual or synthetic_short else round(before_funding, 8)
            ),
            "funding_included": False,
            "net_pnl_status": (
                "FUNDING_NOT_INCLUDED" if perpetual
                else "SYNTHETIC_SHORT_BORROW_COST_EXCLUDED" if synthetic_short
                else "SPOT_COSTS_APPLIED"
            ),
            "fee_rate": fee_rate,
            "cost_model_source": str(cost_model.get("source", "EXPLICIT_CONFIGURATION")),
        }

    def _simulate_trade(self, frame, entry_index, direction, atr, balance, risk_percent, tick_size, trading_rules=None, cost_model=None):
        synthetic_short = (
            isinstance(trading_rules, dict)
            and trading_rules.get("instrument_type") == "SPOT"
            and direction == "SHORT"
        )
        entry_bar = frame.iloc[entry_index]
        entry = float(entry_bar["open"])
        engine_risk_percent = float(
            getattr(self.risk_engine, "max_risk_percent", 1.0)
        )
        if not math.isfinite(engine_risk_percent) or engine_risk_percent <= 0:
            raise ValueError("Risk engine has invalid max_risk_percent")
        adjusted_balance = balance * risk_percent / engine_risk_percent
        risk = self.risk_engine.calculate(
            direction=direction,
            entry=entry,
            atr=atr,
            account_balance=adjusted_balance,
            tick_size=tick_size,
        )
        stop = float(risk["stop_loss"])
        targets = [float(value) for value in risk["take_profits"]]
        position_size = None
        if synthetic_short:
            # This is a virtual short for strategy evaluation only. Size it
            # from the risk budget; do not pretend that spot exchange rules
            # permit borrowing or short execution.
            risk_distance = abs(entry - stop)
            quantity = float(risk["risk_amount"]) / risk_distance
            position_size = {
                "quantity": quantity,
                "quantity_unit": "BASE_ASSET",
                "underlying_quantity": quantity,
                "contract_multiplier": 1.0,
                "notional_value": quantity * entry,
                "estimated_stop_loss": float(risk["risk_amount"]),
                "risk_budget": float(risk["risk_amount"]),
                "risk_utilization_percent": 100.0,
                "symbol": (trading_rules or {}).get("symbol"),
                "instrument_type": "PAPER_SYNTHETIC_SHORT",
                "sizing_mode": "PAPER_ONLY_SYNTHETIC_SHORT",
            }
        elif trading_rules is not None:
            try:
                position_size = calculate_position_size({
                    "entry": entry,
                    "stop_loss": stop,
                    "risk_amount": risk["risk_amount"],
                }, trading_rules)
            except (KeyError, TypeError, ValueError) as error:
                return {
                    "status": "REJECTED",
                    "entry_index": entry_index,
                    "exit_index": None,
                    "direction": direction,
                    "entry": entry,
                    "stop_loss": stop,
                    "take_profits": targets,
                    "risk_budget": risk.get("risk_amount"),
                    "highest_target_hit": 0,
                    "gross_r": None,
                    "position_size": None,
                    "reason": "EXCHANGE_POSITION_SIZE_REJECTED",
                    "sizing_error": str(error),
                }
        highest = 0
        target_hit_indices = [None, None, None]

        for index in range(entry_index, len(frame)):
            candle = frame.iloc[index]
            if direction == "LONG":
                stop_hit = float(candle["low"]) <= stop
                hit_targets = [i + 1 for i, target in enumerate(targets) if float(candle["high"]) >= target]
            else:
                stop_hit = float(candle["high"]) >= stop
                hit_targets = [i + 1 for i, target in enumerate(targets) if float(candle["low"]) <= target]

            new_highest = max([highest] + hit_targets)
            if stop_hit and new_highest > highest:
                return {
                    "status": "AMBIGUOUS",
                    "entry_index": entry_index,
                    "exit_index": index,
                    "direction": direction,
                    "entry": entry,
                    "stop_loss": stop,
                    "take_profits": targets,
                    "risk_budget": risk.get("risk_amount"),
                    "position_size": position_size,
                    "highest_target_hit": highest,
                    "gross_r": None,
                    "reason": "STOP_AND_TARGET_TOUCHED_SAME_CANDLE",
                }
            for target_index in range(highest, new_highest):
                target_hit_indices[target_index] = index
            if stop_hit:
                stop_fill = (
                    min(stop, float(candle["open"]))
                    if direction == "LONG"
                    else max(stop, float(candle["open"]))
                )
                return {
                    "status": "CLOSED",
                    "entry_index": entry_index,
                    "exit_index": index,
                    "exit_candle_time": int(candle["time"]),
                    "target_hit_candle_times": [
                        int(frame.iloc[target_index]["time"])
                        if target_index is not None else None
                        for target_index in target_hit_indices
                    ],
                    "direction": direction,
                    "entry": entry,
                    "stop_loss": stop,
                    "exit_price": stop_fill,
                    "take_profits": targets,
                    "risk_budget": risk.get("risk_amount"),
                    "position_size": position_size,
                    "costs": self._trade_costs(
                        direction, entry, targets[:highest] + [stop_fill],
                        position_size, cost_model,
                        (
                            "PAPER_SYNTHETIC_SHORT" if synthetic_short
                            else (trading_rules or {}).get("instrument_type")
                        ),
                    ),
                    "highest_target_hit": highest,
                    "gross_r": self._trade_result(direction, entry, stop, targets, highest, exit_price=stop_fill),
                    "reason": "STOP_LOSS",
                }
            highest = new_highest
            if highest == 3:
                return {
                    "status": "CLOSED",
                    "entry_index": entry_index,
                    "exit_index": index,
                    "exit_candle_time": int(candle["time"]),
                    "target_hit_candle_times": [
                        int(frame.iloc[target_index]["time"])
                        if target_index is not None else None
                        for target_index in target_hit_indices
                    ],
                    "direction": direction,
                    "entry": entry,
                    "stop_loss": stop,
                    "take_profits": targets,
                    "risk_budget": risk.get("risk_amount"),
                    "position_size": position_size,
                    "costs": self._trade_costs(
                        direction, entry, targets, position_size, cost_model,
                        (
                            "PAPER_SYNTHETIC_SHORT" if synthetic_short
                            else (trading_rules or {}).get("instrument_type")
                        ),
                    ),
                    "highest_target_hit": highest,
                    "gross_r": self._trade_result(direction, entry, stop, targets, highest),
                    "reason": "TP3",
                }

        return {
            "status": "UNRESOLVED",
            "entry_index": entry_index,
            "exit_index": None,
            "direction": direction,
            "entry": entry,
            "stop_loss": stop,
            "take_profits": targets,
            "risk_budget": risk.get("risk_amount"),
            "position_size": position_size,
            "highest_target_hit": highest,
            "gross_r": None,
            "reason": "END_OF_TEST_WINDOW_BEFORE_EXIT",
        }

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
        cost_records = [
            item["costs"] for item in closed
            if isinstance(item.get("costs"), dict)
            and item["costs"].get("net_pnl_before_funding") is not None
        ]
        complete_cost_coverage = bool(closed) and len(cost_records) == len(closed)
        has_synthetic_short = any(
            item.get("net_pnl_status") == "SYNTHETIC_SHORT_BORROW_COST_EXCLUDED"
            for item in cost_records
        )
        # Preserve compatibility with older/per-test perpetual cost records
        # that carry net_pnl=None but predate the explicit status field.
        has_perpetual = any(
            item.get("net_pnl") is None
            and item.get("net_pnl_status") != "SYNTHETIC_SHORT_BORROW_COST_EXCLUDED"
            for item in cost_records
        )
        if not complete_cost_coverage:
            net_status = "INCOMPLETE_COST_COVERAGE" if closed else "NO_CLOSED_TRADES"
        elif has_perpetual:
            net_status = "FUNDING_NOT_INCLUDED"
        elif has_synthetic_short:
            net_status = "SYNTHETIC_SHORT_BORROW_COST_EXCLUDED"
        elif all(item.get("funding_included") for item in cost_records):
            net_status = "COMPLETE_WITH_HISTORICAL_FUNDING"
        else:
            net_status = "COMPLETE_FOR_SPOT_ASSUMPTIONS"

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
                if complete_cost_coverage and not has_perpetual and not has_synthetic_short else None
            ),
            "net_pnl_before_funding": (
                round(sum(item["net_pnl_before_funding"] for item in cost_records), 8)
                if complete_cost_coverage else None
            ),
            "statistical_evaluation": evaluate_trade_sample(measured, measured_timestamps),
            "funding_excluded_trades": sum(
                item.get("net_pnl") is None
                and item.get("net_pnl_status") != "SYNTHETIC_SHORT_BORROW_COST_EXCLUDED"
                for item in cost_records
            ),
            "synthetic_short_borrow_cost_excluded_trades": sum(
                item.get("net_pnl_status") == "SYNTHETIC_SHORT_BORROW_COST_EXCLUDED"
                for item in cost_records
            ),
        }

    @classmethod
    def _summarize_by_execution_class(cls, trades):
        """Separate executable spot longs from synthetic shorts and perpetual PAPER."""
        grouped = {}
        for trade in trades:
            if not isinstance(trade, dict):
                continue
            execution_class = trade.get("execution_class")
            if execution_class not in (
                "SPOT_EXECUTABLE", "SYNTHETIC_RESEARCH",
                "PERPETUAL_PAPER", "UNCLASSIFIED",
            ):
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
                if (
                    isinstance(trading_rules, dict)
                    and trading_rules.get("instrument_type") == "SPOT"
                    and direction == "SHORT"
                ):
                    trade["paper_execution_mode"] = "SYNTHETIC_SHORT_PAPER_ONLY"
                instrument_type = (
                    trading_rules.get("instrument_type")
                    if isinstance(trading_rules, dict) else None
                )
                if (
                    instrument_type == "SPOT" and direction == "SHORT"
                ):
                    trade["execution_class"] = "SYNTHETIC_RESEARCH"
                elif instrument_type == "SPOT":
                    trade["execution_class"] = "SPOT_EXECUTABLE"
                elif instrument_type == "USDT_PERPETUAL":
                    trade["execution_class"] = "PERPETUAL_PAPER"
                else:
                    trade["execution_class"] = "UNCLASSIFIED"
                trade.update({
                    "market": market,
                    "timeframe": timeframe,
                    "fold": fold_number,
                    "signal_candle_time": int(frame.iloc[cursor]["time"]),
                    "entry_candle_time": int(frame.iloc[entry_index]["time"]),
                    "quality_score": candidate.get("quality_score"),
                    "strategy": candidate.get("strategy"),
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
            folds.append({
                "fold": fold_number,
                "history_start_time": int(frame.iloc[0]["time"]),
                "test_start_time": int(frame.iloc[test_start]["time"]),
                "test_end_time": int(frame.iloc[test_end - 1]["time"]),
                "trades": fold_summary,
            })
            test_start += step

        summary = self._summarize(all_trades)
        return {
            "mode": "PAPER_BACKTEST_ONLY",
            "method": "EXPANDING_HISTORY_NEXT_OPEN_ENTRY",
            "market": market,
            "timeframe": timeframe,
            "data_source": data_source,
            "candles": len(frame),
            "warmup_candles": warmup,
            "test_window_candles": test_window,
            "step_candles": step,
            "data_start_time": int(frame.iloc[0]["time"]),
            "data_end_time": int(frame.iloc[-1]["time"]),
            "risk_percent": float(risk_percent),
            "entry_model": "NEXT_CANDLE_OPEN",
            "exit_model": "THREE_EQUAL_PARTIALS_STOP_OR_TP3",
            "same_candle_stop_target_policy": "AMBIGUOUS_EXCLUDED",
            "lookahead_policy": "SIGNAL_PROVIDER_RECEIVES_ONLY_CLOSED_PREFIX",
            "costs_included": bool(cost_model),
            "cost_model_source": cost_model.get("source") if isinstance(cost_model, dict) else None,
            "funding_policy": (
                "HISTORICAL_SETTLEMENTS_AND_1M_MARK_OPEN_PROXY; "
                "WITHHOLD_ON_INCOMPLETE_OR_INTRABAR_AMBIGUITY"
            ),
            "net_pnl": summary.get("net_pnl"),
            "net_pnl_before_funding": summary.get("net_pnl_before_funding"),
            "position_sizing": (
                "TOOBIT_CURRENT_EXCHANGE_RULES"
                if trading_rules is not None else "NOT_APPLIED"
            ),
            "exchange_rules_snapshot": trading_rules,
            "summary": summary,
            "summary_by_strategy": self._summarize_by_strategy(all_trades),
            "summary_by_execution_class": self._summarize_by_execution_class(all_trades),
            "folds": folds,
            "trades": all_trades,
        }
