
import json
import os
from datetime import datetime, timezone


class PerformanceEngine:

    def __init__(self, filename="performance.json"):
        self.filename = filename
        self.records = []
        self.load()

    def load(self):

        if not os.path.exists(self.filename):
            self.records = []
            return

        try:
            with open(self.filename, "r", encoding="utf-8") as file:
                self.records = json.load(file)

            if not isinstance(self.records, list):
                self.records = []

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

    def register_signal(self, report):

        record = {
            "id": len(self.records) + 1,
            "market": report["market"],
            "direction": report["signal"],
            "entry": report.get("entry"),
            "stop_loss": report.get("stop_loss"),
            "take_profits": report.get("take_profits", []),
            "status": "OPEN",
            "result": None,
            "created_at": datetime.now(
                timezone.utc
            ).isoformat()
        }

        self.records.append(record)
        self.save()

        return record["id"]

    def close_signal(self, signal_id, result, exit_price):

        for record in self.records:

            if record["id"] == signal_id:

                if record["status"] != "OPEN":
                    raise ValueError("Signal already closed")

                if result not in ("WIN", "LOSS", "BREAKEVEN"):
                    raise ValueError("Invalid result")

                record["status"] = "CLOSED"
                record["result"] = result
                record["exit_price"] = float(exit_price)

                record["closed_at"] = datetime.now(
                    timezone.utc
                ).isoformat()

                self.save()
                return True

        raise ValueError("Signal not found")

    def statistics(self):

        closed = [
            r for r in self.records
            if r["status"] == "CLOSED"
        ]

        wins = sum(r["result"] == "WIN" for r in closed)
        losses = sum(r["result"] == "LOSS" for r in closed)
        breakeven = sum(
            r["result"] == "BREAKEVEN" for r in closed
        )

        total = len(closed)

        win_rate = (
            wins / total * 100
            if total else 0
        )

        return {
            "total_signals": len(self.records),
            "closed_signals": total,
            "open_signals": len(self.records) - total,
            "wins": wins,
            "losses": losses,
            "breakeven": breakeven,
            "win_rate_percent": round(win_rate, 2)
        }


if __name__ == "__main__":

    engine = PerformanceEngine()

    print("FANDOGH PERFORMANCE ENGINE")
    print(engine.statistics())
