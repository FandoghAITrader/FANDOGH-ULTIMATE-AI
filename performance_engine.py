
import json
import os
import math
import logging

from datetime import datetime, timezone
from collections import defaultdict


logger = logging.getLogger("FANDOGH_PERFORMANCE")


class PerformanceEngine:

    VALID_RESULTS = ("WIN", "LOSS", "BREAKEVEN")
    VALID_DIRECTIONS = ("LONG", "SHORT")

    def __init__(self, filename="performance.json"):
        self.filename = filename
        self.records = []
        self.load()

    @staticmethod
    def valid_number(value):
        if isinstance(value, bool):
            return False

        try:
            return math.isfinite(float(value))
        except (TypeError, ValueError, OverflowError):
            return False

    @staticmethod
    def now():
        return datetime.now(timezone.utc).isoformat()

    def load(self):
        if not os.path.exists(self.filename):
            self.records = []
            return

        try:
            with open(self.filename, "r", encoding="utf-8") as file:
                data = json.load(file)

            if not isinstance(data, list):
                raise ValueError("Invalid performance data")

            valid_records = []

            for record in data:
                if not isinstance(record, dict):
                    continue

                record_id = record.get("id")

                if (
                    isinstance(record_id, bool)
                    or not isinstance(record_id, int)
                    or record_id <= 0
                ):
                    continue

                if record.get("status") not in ("OPEN", "CLOSED"):
                    continue

                if record.get("direction") not in self.VALID_DIRECTIONS:
                    continue

                valid_records.append(record)

            self.records = valid_records

            logger.info("Loaded %s performance records", len(self.records))

        except (json.JSONDecodeError, OSError, ValueError):
            logger.exception("Performance data loading failed")
            self.records = []

    def save(self):
        directory = os.path.dirname(os.path.abspath(self.filename))
        os.makedirs(directory, exist_ok=True)

        temp_file = self.filename + ".tmp"

        try:
            with open(temp_file, "w", encoding="utf-8") as file:
                json.dump(
                    self.records,
                    file,
                    ensure_ascii=False,
                    indent=2,
                    allow_nan=False
                )
                file.flush()
                os.fsync(file.fileno())

            os.replace(temp_file, self.filename)

        except OSError:
            logger.exception("Performance data saving failed")

            if os.path.exists(temp_file):
                try:
                    os.remove(temp_file)
                except OSError:
                    pass

            raise

    def next_id(self):
        existing_ids = [
            record["id"]
            for record in self.records
            if isinstance(record.get("id"), int)
            and not isinstance(record.get("id"), bool)
        ]

        return max(existing_ids, default=0) + 1

    def register_signal(self, report):

        if not isinstance(report, dict):
            raise ValueError("Report must be a dictionary")

        risk = report.get("risk")

        if not isinstance(risk, dict):
            risk = report

        direction = str(
            report.get(
                "signal",
                report.get("direction", risk.get("direction", ""))
            )
        ).upper()

        if direction not in self.VALID_DIRECTIONS:
            raise ValueError("Invalid signal direction")

        entry = risk.get("entry", report.get("entry"))
        stop_loss = risk.get("stop_loss", report.get("stop_loss"))
        targets = risk.get(
            "take_profits",
            report.get("take_profits", [])
        )

        for name, value in (
            ("entry", entry),
            ("stop loss", stop_loss)
        ):
            if not self.valid_number(value) or float(value) <= 0:
                raise ValueError(f"Invalid {name}")

        entry = float(entry)
        stop_loss = float(stop_loss)

        if direction == "LONG" and stop_loss >= entry:
            raise ValueError("Invalid LONG stop loss")

        if direction == "SHORT" and stop_loss <= entry:
            raise ValueError("Invalid SHORT stop loss")

        if not isinstance(targets, (list, tuple)) or len(targets) != 3:
            raise ValueError("Exactly three targets required")

        if not all(
            self.valid_number(tp) and float(tp) > 0
            for tp in targets
        ):
            raise ValueError("Invalid target prices")

        targets = [float(tp) for tp in targets]

        if direction == "LONG":
            if not all(tp > entry for tp in targets):
                raise ValueError("Invalid LONG targets")

            if targets != sorted(targets):
                raise ValueError("LONG targets must be ascending")

        else:
            if not all(tp < entry for tp in targets):
                raise ValueError("Invalid SHORT targets")

            if targets != sorted(targets, reverse=True):
                raise ValueError("SHORT targets must be descending")

        market = str(report.get("market", "UNKNOWN"))
        strategy = str(report.get("strategy", "UNKNOWN"))

        confidence = report.get(
            "quality_score",
            report.get("confidence")
        )

        if confidence is not None and not self.valid_number(confidence):
            raise ValueError("Invalid confidence score")

        record = {
            "id": self.next_id(),
            "market": market,
            "direction": direction,
            "strategy": strategy,
            "confidence": confidence,
            "timeframe": report.get("timeframe"),
            "entry": entry,
            "stop_loss": stop_loss,
            "take_profits": targets,
            "status": "OPEN",
            "result": None,
            "exit_price": None,
            "created_at": self.now(),
            "closed_at": None,
            "mode": "PAPER_ONLY"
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

        if (
            isinstance(signal_id, bool)
            or not isinstance(signal_id, int)
            or signal_id <= 0
        ):
            raise ValueError("Invalid signal ID")

        result = str(result).upper()

        if result not in self.VALID_RESULTS:
            raise ValueError("Invalid result")

        if not self.valid_number(exit_price) or float(exit_price) <= 0:
            raise ValueError("Invalid exit price")

        for record in self.records:
            if record.get("id") == signal_id:

                if record.get("status") != "OPEN":
                    raise ValueError("Signal already closed")

                old_record = record.copy()

                record["status"] = "CLOSED"
                record["result"] = result
                record["exit_price"] = float(exit_price)
                record["closed_at"] = self.now()

                try:
                    self.save()
                except OSError:
                    record.clear()
                    record.update(old_record)
                    raise

                logger.info(
                    "Paper signal closed: ID=%s RESULT=%s",
                    signal_id,
                    result
                )

                return True

        raise ValueError("Signal not found")

    def calculate_stats(self, records):

        closed = [
            r for r in records
            if r.get("status") == "CLOSED"
        ]

        wins = sum(r.get("result") == "WIN" for r in closed)
        losses = sum(r.get("result") == "LOSS" for r in closed)
        breakeven = sum(r.get("result") == "BREAKEVEN" for r in closed)

        total = len(closed)
        decided = wins + losses

        return {
            "total_signals": len(records),
            "closed_signals": total,
            "open_signals": sum(
                r.get("status") == "OPEN" for r in records
            ),
            "wins": wins,
            "losses": losses,
            "breakeven": breakeven,
            "win_rate_percent": round(
                wins / decided * 100, 2
            ) if decided else 0,
            "breakeven_percent": round(
                breakeven / total * 100, 2
            ) if total else 0
        }

    def statistics(self):

        stats = self.calculate_stats(self.records)
        stats["markets"] = self.group_statistics("market")
        stats["strategies"] = self.group_statistics("strategy")

        return stats

    def group_statistics(self, field):

        groups = defaultdict(list)

        for record in self.records:
            name = str(record.get(field) or "UNKNOWN")
            groups[name].append(record)

        return {
            name: self.calculate_stats(records)
            for name, records in groups.items()
        }

    def open_signals(self):

        return [
            record.copy()
            for record in self.records
            if record.get("status") == "OPEN"
        ]

    def history(self, limit=50):

        if (
            isinstance(limit, bool)
            or not isinstance(limit, int)
            or limit < 1
        ):
            raise ValueError("Invalid history limit")

        return [
            record.copy()
            for record in self.records[-limit:]
        ]


if __name__ == "__main__":

    logging.basicConfig(level=logging.INFO)

    engine = PerformanceEngine()

    print("FANDOGH ULTIMATE AI")
    print("PERFORMANCE ENGINE")
    print(
        json.dumps(
            engine.statistics(),
            ensure_ascii=False,
            indent=2
        )
    )
