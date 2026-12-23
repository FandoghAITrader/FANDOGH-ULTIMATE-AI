import json
import os
import math
import logging
from datetime import datetime, timezone
from collections import defaultdict

logger = logging.getLogger("FANDOGH_PERFORMANCE")


class PerformanceEngine:
    VALID_RESULTS = ("WIN", "LOSS", "BREAKEVEN", "MIXED")
    VALID_DIRECTIONS = ("LONG", "SHORT")
    VALID_STATUSES = ("OPEN", "CLOSED", "REVIEW_REQUIRED")

    def __init__(self, filename="performance.json"):
        self.filename = filename
        self.records = []
        self.load()

    @staticmethod
    def valid_number(value):
        if isinstance(value, bool) or value is None:
            return False
        try:
            return math.isfinite(float(value))
        except (TypeError, ValueError, OverflowError):
            return False

    @staticmethod
    def now():
        return datetime.now(timezone.utc).isoformat()

    @staticmethod
    def timestamp_ms(value):
        if isinstance(value, bool) or value is None:
            return None
        try:
            number = float(value)
            if math.isfinite(number):
                if abs(number) < 100_000_000_000:
                    number *= 1000
                return int(number)
        except (TypeError, ValueError, OverflowError):
            pass
        try:
            parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=timezone.utc)
            return int(parsed.timestamp() * 1000)
        except (TypeError, ValueError, OverflowError):
            return None

    def load(self):
        if not os.path.exists(self.filename):
            self.records = []
            return
        try:
            with open(self.filename, "r", encoding="utf-8") as file:
                data = json.load(file)
            if not isinstance(data, list):
                raise ValueError("Invalid performance data: expected a list")
            valid = []
            seen_ids = set()
            for record in data:
                if not isinstance(record, dict):
                    continue
                rid = record.get("id")
                if isinstance(rid, bool) or not isinstance(rid, int) or rid <= 0 or rid in seen_ids:
                    continue
                if record.get("status") not in self.VALID_STATUSES:
                    continue
                if record.get("direction") not in self.VALID_DIRECTIONS:
                    continue
                if not isinstance(record.get("market"), str) or not record["market"].strip():
                    continue
                seen_ids.add(rid)
                valid.append(record)
            self.records = valid
            logger.info("Loaded %s performance records", len(self.records))
        except (json.JSONDecodeError, OSError, ValueError):
            logger.exception("Performance data loading failed")
            self.records = []

    def save(self):
        directory = os.path.dirname(os.path.abspath(self.filename))
        os.makedirs(directory, exist_ok=True)
        temporary = self.filename + ".tmp"
        try:
            with open(temporary, "w", encoding="utf-8") as file:
                json.dump(self.records, file, ensure_ascii=False, indent=2, allow_nan=False)
                file.flush()
                os.fsync(file.fileno())
            os.replace(temporary, self.filename)
        except OSError:
            logger.exception("Performance data saving failed")
            if os.path.exists(temporary):
                try:
                    os.remove(temporary)
                except OSError:
                    pass
            raise

    def next_id(self):
        ids = [
            r["id"] for r in self.records
            if isinstance(r.get("id"), int) and not isinstance(r.get("id"), bool)
        ]
        return max(ids, default=0) + 1

    def register_signal(self, report):
        if not isinstance(report, dict):
            raise ValueError("Report must be a dictionary")
        risk = report.get("risk")
        if not isinstance(risk, dict):
            risk = report
        direction = str(
            report.get("signal", report.get("direction", risk.get("direction", "")))
        ).upper()
        if direction not in self.VALID_DIRECTIONS:
            raise ValueError("Invalid signal direction")
        entry = risk.get("entry", report.get("entry"))
        stop = risk.get("stop_loss", report.get("stop_loss"))
        targets = risk.get("take_profits", report.get("take_profits", []))
        for name, value in (("entry", entry), ("stop loss", stop)):
            if not self.valid_number(value) or float(value) <= 0:
                raise ValueError(f"Invalid {name}")
        entry, stop = float(entry), float(stop)
        if direction == "LONG" and stop >= entry:
            raise ValueError("Invalid LONG stop loss")
        if direction == "SHORT" and stop <= entry:
            raise ValueError("Invalid SHORT stop loss")
        if not isinstance(targets, (list, tuple)) or len(targets) != 3:
            raise ValueError("Exactly three targets required")
        if not all(self.valid_number(x) and float(x) > 0 for x in targets):
            raise ValueError("Invalid target prices")
        targets = [float(x) for x in targets]
        if direction == "LONG":
            if not all(x > entry for x in targets) or targets != sorted(targets):
                raise ValueError("LONG targets must be ascending and above entry")
        else:
            if not all(x < entry for x in targets) or targets != sorted(targets, reverse=True):
                raise ValueError("SHORT targets must be descending and below entry")
        market = str(report.get("market", "UNKNOWN")).strip()
        if not market:
            raise ValueError("Invalid market")
        confidence = report.get("quality_score", report.get("confidence"))
        if confidence is not None and not self.valid_number(confidence):
            raise ValueError("Invalid confidence score")
        record = {
            "id": self.next_id(),
            "market": market,
            "direction": direction,
            "strategy": str(report.get("strategy", "UNKNOWN")),
            "confidence": float(confidence) if confidence is not None else None,
            "timeframe": report.get("timeframe"),
            "entry": entry,
            "stop_loss": stop,
            "take_profits": targets,
            "status": "OPEN",
            "result": None,
            "exit_price": None,
            "created_at": self.now(),
            "closed_at": None,
            "mode": "PAPER_ONLY",
            "highest_target_hit": 0,
            "last_evaluated_candle_time": None,
            "evaluation_status": "PENDING",
        }
        self.records.append(record)
        try:
            self.save()
        except OSError:
            self.records.pop()
            raise
        logger.info("Paper signal registered: ID=%s", record["id"])
        return record["id"]

    def close_signal(self, signal_id, result, exit_price):
        if isinstance(signal_id, bool) or not isinstance(signal_id, int) or signal_id <= 0:
            raise ValueError("Invalid signal ID")
        result = str(result).upper()
        if result not in self.VALID_RESULTS:
            raise ValueError("Invalid result")
        if not self.valid_number(exit_price) or float(exit_price) <= 0:
            raise ValueError("Invalid exit price")
        for record in self.records:
            if record.get("id") != signal_id:
                continue
            if record.get("status") not in ("OPEN", "REVIEW_REQUIRED"):
                raise ValueError("Signal already closed")
            previous = record.copy()
            record.update({
                "status": "CLOSED",
                "result": result,
                "exit_price": float(exit_price),
                "closed_at": self.now(),
                "evaluation_status": "MANUALLY_CLOSED",
            })
            try:
                self.save()
            except OSError:
                record.clear()
                record.update(previous)
                raise
            return True
        raise ValueError("Signal not found")

    def evaluate_open_signals(self, market, candles, interval_ms=300000):
        """Evaluate completed candles that START at or after signal creation time."""
        if not isinstance(market, str) or not market.strip():
            raise ValueError("Invalid market")
        if not self.valid_number(interval_ms) or int(interval_ms) <= 0:
            raise ValueError("Invalid candle interval")
        if hasattr(candles, "to_dict"):
            candles = candles.to_dict("records")
        if not isinstance(candles, (list, tuple)):
            return []

        parsed = []
        for candle in candles:
            if not isinstance(candle, dict):
                continue
            stamp = self.timestamp_ms(candle.get("time", candle.get("timestamp")))
            high, low = candle.get("high"), candle.get("low")
            if stamp is None or not self.valid_number(high) or not self.valid_number(low):
                continue
            high, low = float(high), float(low)
            if low <= 0 or high < low:
                continue
            parsed.append((stamp, high, low))

        parsed.sort(key=lambda x: x[0])
        unique = {}
        for candle in parsed:
            unique[candle[0]] = candle
        parsed = [unique[key] for key in sorted(unique)]

        events, changed = [], False
        for record in self.records:
            if record.get("market") != market or record.get("status") != "OPEN":
                continue

            created_ms = self.timestamp_ms(record.get("created_at"))
            if created_ms is None:
                record["evaluation_status"] = "INVALID_CREATED_AT"
                changed = True
                continue

            last_seen_raw = record.get("last_evaluated_candle_time")
            last_seen = int(last_seen_raw) if self.valid_number(last_seen_raw) else -1
            direction = record["direction"]
            stop = float(record["stop_loss"])
            targets = [float(x) for x in record["take_profits"]]
            highest = int(record.get("highest_target_hit", 0) or 0)

            if highest < 0 or highest > 3:
                record["status"] = "REVIEW_REQUIRED"
                record["evaluation_status"] = "INVALID_TARGET_PROGRESS"
                changed = True
                continue

            for candle_time, high, low in parsed:
                # A candle that began before signal creation contains pre-signal price action.
                # Ignore it completely, even if it closed after the signal was registered.
                if candle_time < created_ms or candle_time <= last_seen:
                    continue

                stop_hit = low <= stop if direction == "LONG" else high >= stop
                hit_targets = [
                    i + 1 for i, target in enumerate(targets)
                    if (high >= target if direction == "LONG" else low <= target)
                ]

                if stop_hit and hit_targets:
                    record.update({
                        "status": "REVIEW_REQUIRED",
                        "evaluation_status": "AMBIGUOUS_SAME_CANDLE",
                        "ambiguous_candle_time": candle_time,
                        "last_evaluated_candle_time": candle_time,
                    })
                    events.append({
                        "id": record["id"],
                        "market": market,
                        "event": "REVIEW_REQUIRED",
                        "candle_time": candle_time,
                        "reason": "Stop and target touched in the same candle",
                    })
                    changed = True
                    break

                if stop_hit:
                    result = "MIXED" if highest > 0 else "LOSS"
                    record.update({
                        "status": "CLOSED",
                        "result": result,
                        "exit_price": stop,
                        "closed_at": self.now(),
                        "evaluation_status": "STOP_LOSS_TOUCHED",
                        "last_evaluated_candle_time": candle_time,
                    })
                    events.append({
                        "id": record["id"],
                        "market": market,
                        "event": result,
                        "level": "STOP_LOSS",
                        "highest_target_hit": highest,
                        "price": stop,
                        "candle_time": candle_time,
                    })
                    changed = True
                    break

                if hit_targets:
                    reached = max(hit_targets)
                    if reached > highest:
                        for target_number in range(highest + 1, reached + 1):
                            target_price = targets[target_number - 1]
                            events.append({
                                "id": record["id"],
                                "market": market,
                                "event": "TARGET_HIT",
                                "level": f"TP{target_number}",
                                "target_number": target_number,
                                "price": target_price,
                                "candle_time": candle_time,
                            })
                        highest = reached
                        record["highest_target_hit"] = highest
                        record["last_target_hit_at"] = candle_time

                    record["last_evaluated_candle_time"] = candle_time
                    record["evaluation_status"] = f"TP{highest}_TOUCHED"
                    changed = True

                    if highest >= 3:
                        record.update({
                            "status": "CLOSED",
                            "result": "WIN",
                            "exit_price": targets[2],
                            "closed_at": self.now(),
                            "evaluation_status": "TP3_TOUCHED",
                        })
                        events.append({
                            "id": record["id"],
                            "market": market,
                            "event": "WIN",
                            "level": "TP3",
                            "price": targets[2],
                            "candle_time": candle_time,
                        })
                        break
                else:
                    record["last_evaluated_candle_time"] = candle_time
                    record["evaluation_status"] = "NO_LEVEL_TOUCHED"
                    changed = True

        if changed:
            self.save()
        return events

    def calculate_stats(self, records):
        closed = [r for r in records if r.get("status") == "CLOSED"]
        wins = sum(r.get("result") == "WIN" for r in closed)
        losses = sum(r.get("result") == "LOSS" for r in closed)
        breakeven = sum(r.get("result") == "BREAKEVEN" for r in closed)
        mixed = sum(r.get("result") == "MIXED" for r in closed)
        decided = wins + losses + mixed
        total = len(records)
        return {
            "total_signals": total,
            "closed_signals": len(closed),
            "open_signals": sum(r.get("status") == "OPEN" for r in records),
            "wins": wins,
            "losses": losses,
            "breakeven": breakeven,
            "mixed": mixed,
            "review_required": sum(r.get("status") == "REVIEW_REQUIRED" for r in records),
            "win_rate_percent": round(wins / decided * 100, 2) if decided else 0,
            "breakeven_percent": round(breakeven / total * 100, 2) if total else 0,
        }

    def statistics(self):
        stats = self.calculate_stats(self.records)
        stats["markets"] = self.group_statistics("market")
        stats["strategies"] = self.group_statistics("strategy")
        return stats

    def group_statistics(self, field):
        groups = defaultdict(list)
        for record in self.records:
            groups[str(record.get(field) or "UNKNOWN")].append(record)
        return {name: self.calculate_stats(items) for name, items in groups.items()}

    def open_signals(self):
        return [r.copy() for r in self.records if r.get("status") == "OPEN"]

    def history(self, limit=50):
        if isinstance(limit, bool) or not isinstance(limit, int) or limit < 1:
            raise ValueError("Invalid history limit")
        return [r.copy() for r in self.records[-limit:]]


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    engine = PerformanceEngine()
    print("FANDOGH ULTIMATE AI - PAPER PERFORMANCE ENGINE")
    print(json.dumps(engine.statistics(), ensure_ascii=False, indent=2))
