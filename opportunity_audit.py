import json
import math
import os
import tempfile
import threading
from datetime import datetime, timezone


class OpportunityAudit:
    """Bounded persistent audit trail for live directional setups."""

    def __init__(self, filename="opportunities.json", max_records=2000):
        self.filename = filename
        self.max_records = int(max_records)
        if self.max_records < 1:
            raise ValueError("max_records must be positive")
        self._lock = threading.RLock()
        if not os.path.exists(self.filename):
            self._write([])

    @staticmethod
    def _safe(value):
        if value is None or isinstance(value, (str, bool, int)):
            return value
        if isinstance(value, float):
            return value if math.isfinite(value) else None
        if isinstance(value, dict):
            return {str(k): OpportunityAudit._safe(v) for k, v in value.items()}
        if isinstance(value, (list, tuple)):
            return [OpportunityAudit._safe(v) for v in value[:30]]
        return str(value)[:300]

    def _write(self, records):
        directory = os.path.dirname(os.path.abspath(self.filename))
        os.makedirs(directory, exist_ok=True)
        fd, temporary = tempfile.mkstemp(prefix=".opportunities-", dir=directory)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(records, handle, ensure_ascii=False, allow_nan=False)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temporary, self.filename)
        finally:
            if os.path.exists(temporary):
                os.unlink(temporary)

    @staticmethod
    def _timestamp_ms(value):
        if isinstance(value, bool) or value is None:
            raise ValueError("invalid candle timestamp")
        if isinstance(value, (int, float)):
            number = float(value)
            if not math.isfinite(number) or number <= 0:
                raise ValueError("invalid candle timestamp")
            return int(number if number >= 100_000_000_000 else number * 1000)
        if isinstance(value, str):
            try:
                number = float(value)
                if math.isfinite(number) and number > 0:
                    return int(number if number >= 100_000_000_000 else number * 1000)
            except ValueError:
                pass
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
            if parsed.tzinfo is None:
                raise ValueError("timestamp must include timezone")
            return int(parsed.timestamp() * 1000)
        raise ValueError("invalid candle timestamp")

    def record(self, market, direction, candle_time, status, reason, context=None,
               timeframe=None, replay_plan=None):
        if market not in ("BTC/USD", "XAU/USD"):
            raise ValueError("Unsupported audit market")
        if direction not in ("LONG", "SHORT"):
            raise ValueError("Unsupported audit direction")
        if not isinstance(status, str) or not status:
            raise ValueError("Audit status is required")

        # Canonicalize equivalent seconds, milliseconds, and timezone-aware
        # ISO timestamps so one exchange candle cannot create duplicate audit IDs.
        candle_key = str(self._timestamp_ms(candle_time)) if candle_time is not None else "UNKNOWN"
        timeframe_key = str(timeframe or "legacy").strip().lower()
        if not timeframe_key:
            raise ValueError("Invalid audit timeframe")
        key = f"{market}|{timeframe_key}|{direction}|{candle_key}"
        now = datetime.now(timezone.utc).isoformat()
        safe_context = self._safe(context or {})
        safe_reason = str(reason or "")[:500]
        event = {
            "time": now, "last_seen": now, "occurrences": 1,
            "status": status[:80], "reason": safe_reason,
            "context": safe_context,
        }
        safe_plan = self._safe(replay_plan) if isinstance(replay_plan, dict) else None

        with self._lock:
            try:
                with open(self.filename, "r", encoding="utf-8") as handle:
                    records = json.load(handle)
                if not isinstance(records, list):
                    raise ValueError("Opportunity audit must be a JSON list")
            except FileNotFoundError:
                records = []

            target = next(
                (item for item in records
                 if isinstance(item, dict) and item.get("opportunity_id") == key),
                None,
            )
            if target is None:
                target = {
                    "opportunity_id": key, "market": market,
                    "direction": direction, "timeframe": timeframe_key,
                    "signal_candle_time": candle_key,
                    "created_at": now, "events": [],
                }
                records.append(target)

            target["updated_at"] = now
            target["latest_status"] = status[:80]
            target["latest_reason"] = safe_reason
            target["latest_context"] = safe_context
            if safe_plan and not isinstance(target.get("replay_plan"), dict):
                target["replay_plan"] = safe_plan
                target["replay_candles"] = []
                target["replay_status"] = "COLLECTING_FORWARD_CANDLES"

            events = target.setdefault("events", [])
            previous = events[-1] if events and isinstance(events[-1], dict) else None
            if (
                previous is not None
                and previous.get("status") == event["status"]
                and previous.get("reason") == safe_reason
                and previous.get("context", {}) == safe_context
            ):
                previous["last_seen"] = now
                previous["occurrences"] = int(previous.get("occurrences", 1)) + 1
            else:
                events.append(event)
            target["events"] = events[-20:]
            self._write(records[-self.max_records:])

    def has_timeframe_slot_status(self, timeframe, slot_key, status):
        """Check whether a status was recorded in the given UTC timeframe slot."""
        timeframe_key = str(timeframe or "").strip().lower()
        width_seconds = {"1h": 3600, "4h": 4 * 3600}.get(timeframe_key)
        if width_seconds is None or isinstance(slot_key, bool):
            return False
        try:
            target_slot = int(slot_key)
        except (TypeError, ValueError, OverflowError):
            return False

        with self._lock:
            try:
                with open(self.filename, "r", encoding="utf-8") as handle:
                    records = json.load(handle)
            except FileNotFoundError:
                records = []
            except (OSError, ValueError):
                # An unreadable audit must never cause duplicate Telegram alerts.
                return True

        if not isinstance(records, list):
            return True
        for item in records:
            if not isinstance(item, dict):
                continue
            if str(item.get("timeframe") or "").strip().lower() != timeframe_key:
                continue
            if item.get("latest_status") != status:
                continue
            latest_context = item.get("latest_context")
            if isinstance(latest_context, dict) and "slot_key" in latest_context:
                stored_slot = latest_context.get("slot_key")
                if isinstance(stored_slot, bool):
                    return True
                try:
                    stored_slot = int(stored_slot)
                except (TypeError, ValueError, OverflowError):
                    return True
                if stored_slot == target_slot:
                    return True
                continue
            try:
                timestamp_ms = self._timestamp_ms(item.get("signal_candle_time"))
            except (TypeError, ValueError, OverflowError):
                continue
            if int((timestamp_ms / 1000) // width_seconds) == target_slot:
                return True
        return False

    def capture_forward_candles(self, market, timeframe, candles, data_source,
                                instrument_type, max_candles=96,
                                completed_before_ms=None):
        """Append only validated, completed Toobit perpetual candles after each plan."""
        if market not in ("BTC/USD", "XAU/USD"):
            return {"captured": 0, "completed": 0, "pending": 0}
        timeframe_key = str(timeframe or "").strip().lower()
        if timeframe_key not in ("1h", "4h"):
            return {"captured": 0, "completed": 0, "pending": 0}
        if data_source != "TOOBIT_PERPETUAL" or instrument_type != "USDT_PERPETUAL":
            return {"captured": 0, "completed": 0, "pending": 0}
        if not isinstance(candles, (list, tuple)):
            return {"captured": 0, "completed": 0, "pending": 0}

        interval_ms = {"1h": 3_600_000, "4h": 14_400_000}[timeframe_key]
        if completed_before_ms is None:
            completed_before_ms = int(datetime.now(timezone.utc).timestamp() * 1000)
        else:
            try:
                completed_before_ms = self._timestamp_ms(completed_before_ms)
            except (TypeError, ValueError, OverflowError):
                return {"captured": 0, "completed": 0, "pending": 0}

        normalized = []
        for row in candles:
            if not isinstance(row, dict):
                continue
            try:
                ts = self._timestamp_ms(row.get("time", row.get("timestamp")))
                # Exchange candle timestamps mark the open. Never replay a
                # candle until its full timeframe has elapsed.
                if ts + interval_ms > completed_before_ms:
                    continue
                values = {
                    key: float(row.get(key))
                    for key in ("open", "high", "low", "close")
                }
                if not all(math.isfinite(value) and value > 0 for value in values.values()):
                    continue
                if (
                    values["low"] > min(values["open"], values["close"])
                    or values["high"] < max(values["open"], values["close"])
                    or values["low"] > values["high"]
                ):
                    continue
                normalized.append({"timestamp": ts, **values})
            except (TypeError, ValueError, OverflowError):
                continue

        normalized.sort(key=lambda item: item["timestamp"])
        captured = completed = pending = 0

        with self._lock:
            try:
                with open(self.filename, "r", encoding="utf-8") as handle:
                    records = json.load(handle)
                if not isinstance(records, list):
                    raise ValueError("Opportunity audit must be a JSON list")
            except FileNotFoundError:
                records = []

            changed = False
            for target in records:
                if not isinstance(target, dict):
                    continue
                plan = target.get("replay_plan")
                if (
                    target.get("market") != market
                    or target.get("timeframe") != timeframe_key
                    or not isinstance(plan, dict)
                    or target.get("replay_result") is not None
                ):
                    continue
                expected_symbol = {
                    "BTC/USD": "BTC-SWAP-USDT",
                    "XAU/USD": "XAU-SWAP-USDT",
                }[market]
                if (
                    plan.get("data_source") != "TOOBIT_PERPETUAL"
                    or plan.get("instrument_type") != "USDT_PERPETUAL"
                    or plan.get("contract_symbol") != expected_symbol
                ):
                    continue
                try:
                    decision_ms = self._timestamp_ms(plan.get("decision_time"))
                except (TypeError, ValueError, OverflowError):
                    target["replay_status"] = "INVALID_DECISION_TIMESTAMP"
                    changed = True
                    continue

                existing = target.setdefault("replay_candles", [])
                known = {
                    int(item.get("timestamp"))
                    for item in existing
                    if isinstance(item, dict) and item.get("timestamp") is not None
                }
                # decision_time is the OPEN timestamp of the signal candle.
                # The setup is only known after that candle closes, so reject
                # any forward candle that starts before the decision candle's
                # close. This prevents partial-overlap candles from leaking
                # pre-decision price action into the counterfactual replay.
                decision_candle_close_ms = decision_ms + interval_ms
                for candle in normalized:
                    ts = candle["timestamp"]
                    if ts < decision_candle_close_ms or ts in known:
                        continue
                    existing.append(candle)
                    known.add(ts)
                    captured += 1
                existing.sort(key=lambda item: int(item["timestamp"]))
                target["replay_candles"] = existing[:max_candles]
                if not target["replay_candles"]:
                    pending += 1
                    continue

                try:
                    from rejected_opportunity_replay import replay_rejected_opportunity
                    result = replay_rejected_opportunity(
                        plan, target["replay_candles"], max_candles=max_candles
                    )
                    outcome = result.get("outcome")
                    is_terminal = outcome not in ("UNRESOLVED", "NO_FORWARD_DATA")
                    window_complete = len(target["replay_candles"]) >= max_candles
                    if is_terminal or window_complete:
                        target["replay_result"] = result
                        target["replay_status"] = "COMPLETED"
                        completed += 1
                    else:
                        target["replay_progress"] = {
                            "candles_examined": result.get("candles_examined", 0),
                            "outcome": outcome,
                            "last_candle_time": result.get("last_candle_time"),
                        }
                        target["replay_status"] = "COLLECTING_FORWARD_CANDLES"
                        pending += 1
                except (TypeError, ValueError, KeyError):
                    target["replay_status"] = "REPLAY_VALIDATION_ERROR"
                    target["replay_error"] = "Stored plan or candle path failed validation"
                changed = True

            if changed:
                self._write(records[-self.max_records:])

        return {"captured": captured, "completed": completed, "pending": pending}

    def replay_summary(self):
        """Return aggregate diagnostics for finalized counterfactual replays."""
        try:
            with self._lock:
                with open(self.filename, "r", encoding="utf-8") as handle:
                    records = json.load(handle)
        except FileNotFoundError:
            records = []
        results = [
            item["replay_result"]
            for item in records
            if isinstance(item, dict) and isinstance(item.get("replay_result"), dict)
        ]
        from rejected_opportunity_replay import summarize_replays
        return summarize_replays(results)
