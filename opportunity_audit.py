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

    def record(self, market, direction, candle_time, status, reason, context=None, timeframe=None):
        if market not in ("BTC/USD", "XAU/USD"):
            raise ValueError("Unsupported audit market")
        if direction not in ("LONG", "SHORT"):
            raise ValueError("Unsupported audit direction")
        if not isinstance(status, str) or not status:
            raise ValueError("Audit status is required")

        candle_key = str(candle_time) if candle_time is not None else "UNKNOWN"
        timeframe_key = str(timeframe or "legacy").strip().lower()
        if not timeframe_key:
            raise ValueError("Invalid audit timeframe")
        key = f"{market}|{timeframe_key}|{direction}|{candle_key}"
        now = datetime.now(timezone.utc).isoformat()
        safe_context = self._safe(context or {})
        safe_reason = str(reason or "")[:500]
        event = {
            "time": now,
            "last_seen": now,
            "occurrences": 1,
            "status": status[:80],
            "reason": safe_reason,
            "context": safe_context,
        }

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
                    "opportunity_id": key,
                    "market": market,
                    "direction": direction,
                    "timeframe": timeframe_key,
                    "signal_candle_time": candle_key,
                    "created_at": now,
                    "events": [],
                }
                records.append(target)

            target["updated_at"] = now
            target["latest_status"] = status[:80]
            target["latest_reason"] = safe_reason
            target["latest_context"] = safe_context
            events = target.setdefault("events", [])

            # Collapse consecutive identical observations across workflow runs.
            # Lifecycle changes or changed context remain separate audit events.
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
