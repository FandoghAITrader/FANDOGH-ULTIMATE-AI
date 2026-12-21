
import json
import os
from datetime import datetime, timezone
from collections import defaultdict


class PerformanceEngine:

    VALID_RESULTS = ("WIN", "LOSS", "BREAKEVEN")

    def __init__(self, filename="performance.json"):
        self.filename = filename
        self.records = []
        self.load()

    def now(self):
        return datetime.now(timezone.utc).isoformat()

    def load(self):

        if not os.path.exists(self.filename):
            self.records = []
            return

        try:
            with open(self.filename, "r", encoding="utf-8") as file:
                data = json.load(file)

            self.records = data if isinstance(data, list) else []

        except (json.JSONDecodeError, OSError):
            self.records = []

    def save(self):

        temp_file = self.filename + ".tmp"

        with open(temp_file, "w", encoding="utf-8") as file:
            json.dump(
                self.records,
                file,
                ensure_ascii=False,
                indent=2
            )

        os.replace(temp_file, self.filename)

    def next_id(self):

        existing_ids = [
            r.get("id", 0)
            for r in self.records
            if isinstance(r.get("id"), int)
        ]

        return max(existing_ids, default=0) + 1

    def register_signal(self, report):

        if not isinstance(report, dict):
            raise ValueError("Report must be a dictionary")

        direction = str(report.get("signal", "")).upper()

        if direction not in ("LONG", "SHORT", "BUY", "SELL"):
            raise ValueError("Invalid signal direction")

        record = {
            "id": self.next_id(),
            "market": report.get("market", "UNKNOWN"),
            "direction": direction,
            "strategy": report.get("strategy", "UNKNOWN"),
            "confidence": report.get("confidence"),
            "timeframe": report.get("timeframe"),
            "entry": report.get("entry"),
            "stop_loss": report.get("stop_loss"),
            "take_profits": report.get("take_profits", []),
            "status": "OPEN",
            "result": None,
            "exit_price": None,
            "created_at": self.now(),
            "closed_at": None
        }

        self.records.append(record)
        self.save()

        return record["id"]

    def close_signal(self, signal_id, result, exit_price):

        result = str(result).upper()

        if result not in self.VALID_RESULTS:
            raise ValueError("Invalid result")

        for record in self.records:

            if record.get("id") == signal_id:

                if record.get("status") != "OPEN":
                    raise ValueError("Signal already closed")

                record["status"] = "CLOSED"
                record["result"] = result
                record["exit_price"] = float(exit_price)
                record["closed_at"] = self.now()

                self.save()
                return True

        raise ValueError("Signal not found")

    def calculate_stats(self, records):

        closed = [
            r for r in records
            if r.get("status") == "CLOSED"
        ]

        wins = sum(r.get("result") == "WIN" for r in closed)
        losses = sum(r.get("result") == "LOSS" for r in closed)
        breakeven = sum(
            r.get("result") == "BREAKEVEN"
            for r in closed
        )

        total = len(closed)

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
                wins / total * 100, 2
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
            record for record in self.records
            if record.get("status") == "OPEN"
        ]


if __name__ == "__main__":

    engine = PerformanceEngine()

    print("FANDOGH ULTIMATE AI")
    print("PERFORMANCE ENGINE")
    print(json.dumps(
        engine.statistics(),
        ensure_ascii=False,
        indent=2
    ))
