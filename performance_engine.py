
import json
import os
import math
import logging

from datetime import datetime, timezone
from collections import defaultdict


logger = logging.getLogger("FANDOGH_PERFORMANCE")


class PerformanceEngine:

    VALID_RESULTS = (
        "WIN",
        "LOSS",
        "BREAKEVEN",
        "MIXED"
    )

    VALID_DIRECTIONS = ("LONG", "SHORT")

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
                if abs(number) < 100000000000:
                    number *= 1000

                return int(number)

        except (TypeError, ValueError, OverflowError):
            pass

        try:
            parsed = datetime.fromisoformat(
                str(value).replace("Z", "+00:00")
            )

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

                if record.get("status") not in (
                    "OPEN",
                    "CLOSED",
                    "REVIEW_REQUIRED"
                ):
                    continue

                if record.get("direction") not in self.VALID_DIRECTIONS:
                    continue

                valid_records.append(record)

            self.records = valid_records

            logger.info(
                "Loaded %s performance records",
                len(self.records)
            )

        except (json.JSONDecodeError, OSError, ValueError):
            logger.exception("Performance data loading failed")
            self.records = []

    def save(self):

        directory = os.path.dirname(
            os.path.abspath(self.filename)
        )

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
            if (
                isinstance(record.get("id"), int)
                and not isinstance(record.get("id"), bool)
            )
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
                report.get(
                    "direction",
                    risk.get("direction", "")
                )
            )
        ).upper()

        if direction not in self.VALID_DIRECTIONS:
            raise ValueError("Invalid signal direction")

        entry = risk.get("entry", report.get("entry"))

        stop_loss = risk.get(
            "stop_loss",
            report.get("stop_loss")
        )

        targets = risk.get(
            "take_profits",
            report.get("take_profits", [])
        )

        for name, value in (
            ("entry", entry),
            ("stop loss", stop_loss)
        ):

            if (
                not self.valid_number(value)
                or float(value) <= 0
            ):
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

        if (
            confidence is not None
            and not self.valid_number(confidence)
        ):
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
            "mode": "PAPER_ONLY",
            "highest_target_hit": 0,
            "last_evaluated_candle_time": None,
            "evaluation_status": "PENDING"
        }

        self.records.append(record)

        try:
            self.save()
        except OSError:
            self.records.pop()
            raise

        logger.info(
            "Paper signal registered: ID=%s",
            record["id"]
        )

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

        if (
            not self.valid_number(exit_price)
            or float(exit_price) <= 0
        ):
            raise ValueError("Invalid exit price")

        for record in self.records:

            if record.get("id") != signal_id:
                continue

            if record.get("status") not in (
                "OPEN",
                "REVIEW_REQUIRED"
            ):
                raise ValueError("Signal already closed")

            old_record = record.copy()

            record["status"] = "CLOSED"
            record["result"] = result
            record["exit_price"] = float(exit_price)
            record["closed_at"] = self.now()
            record["evaluation_status"] = "MANUALLY_CLOSED"

            try:
                self.save()

            except OSError:
                record.clear()
                record.update(old_record)
                raise

            return True

        raise ValueError("Signal not found")

    def evaluate_open_signals(
        self,
        market,
        candles,
        interval_ms=300000
    ):
        """
        Evaluate PAPER records using completed candles.

        If stop loss and a target are touched in the same candle,
        mark REVIEW_REQUIRED because OHLC data cannot establish
        which level was reached first.
        """

        if not isinstance(market, str) or not market.strip():
            raise ValueError("Invalid market")

        if (
            not self.valid_number(interval_ms)
            or int(interval_ms) <= 0
        ):
            raise ValueError("Invalid candle interval")

        if hasattr(candles, "to_dict"):
            candles = candles.to_dict("records")

        if not isinstance(candles, (list, tuple)):
            return []

        parsed_candles = []

        for candle in candles:

            if not isinstance(candle, dict):
                continue

            candle_time = self.timestamp_ms(
                candle.get(
                    "time",
                    candle.get("timestamp")
                )
            )

            high = candle.get("high")
            low = candle.get("low")

            if (
                candle_time is None
                or not self.valid_number(high)
                or not self.valid_number(low)
            ):
                continue

            high = float(high)
            low = float(low)

            if (
                high <= 0
                or low <= 0
                or high < low
            ):
                continue

            parsed_candles.append(
                (candle_time, high, low)
            )

        parsed_candles.sort(
            key=lambda item: item[0]
        )

        events = []
        changed = False

        for record in self.records:

            if (
                record.get("market") != market
                or record.get("status") != "OPEN"
            ):
                continue

            created_ms = self.timestamp_ms(
                record.get("created_at")
            )

            if created_ms is None:
                record["evaluation_status"] = "INVALID_CREATED_AT"
                changed = True
                continue

            last_seen = record.get(
                "last_evaluated_candle_time"
            )

            last_seen = (
                int(last_seen)
                if self.valid_number(last_seen)
                else -1
            )

            direction = record["direction"]
            stop = float(record["stop_loss"])

            targets = [
                float(value)
                for value in record["take_profits"]
            ]

            highest = int(
                record.get("highest_target_hit", 0) or 0
            )

            for candle_time, high, low in parsed_candles:

                if candle_time + int(interval_ms) <= created_ms:
                    continue

                if candle_time <= last_seen:
                    continue

                stop_hit = (
                    low <= stop
                    if direction == "LONG"
                    else high >= stop
                )

                hit_targets = [
                    index + 1
                    for index, target in enumerate(targets)
                    if (
                        high >= target
                        if direction == "LONG"
                        else low <= target
                    )
                ]

                if stop_hit and hit_targets:

                    record["status"] = "REVIEW_REQUIRED"
                    record["evaluation_status"] = (
                        "AMBIGUOUS_SAME_CANDLE"
                    )

                    record["ambiguous_candle_time"] = candle_time
                    record["last_evaluated_candle_time"] = candle_time

                    events.append({
                        "id": record["id"],
                        "market": market,
                        "event": "REVIEW_REQUIRED",
                        "reason": (
                            "Stop and target touched "
                            "in the same candle"
                        )
                    })

                    changed = True
                    break

                if stop_hit:

                    result = (
                        "MIXED"
                        if highest > 0
                        else "LOSS"
                    )

                    record["status"] = "CLOSED"
                    record["result"] = result
                    record["exit_price"] = stop
                    record["closed_at"] = self.now()

                    record["evaluation_status"] = (
                        "STOP_LOSS_TOUCHED"
                    )

                    record["last_evaluated_candle_time"] = candle_time

                    events.append({
                        "id": record["id"],
                        "market": market,
                        "event": result,
                        "level": "STOP_LOSS",
                        "highest_target_hit": highest
                    })

                    changed = True
                    break

                if hit_targets:

                    reached = max(hit_targets)

                    if reached > highest:

                        for target_number in range(
                            highest + 1,
                            reached + 1
                        ):
                            events.append({
                                "id": record["id"],
                                "market": market,
                                "event": "TARGET_HIT",
                                "level": f"TP{target_number}",
                                "target_number": target_number
                            })

                        highest = reached

                        record["highest_target_hit"] = highest
                        record["last_target_hit_at"] = candle_time

                        changed = True

                    record["last_evaluated_candle_time"] = candle_time

                    record["evaluation_status"] = (
                        f"TP{highest}_TOUCHED"
                    )

                    if highest >= 3:

                        record["status"] = "CLOSED"
                        record["result"] = "WIN"
                        record["exit_price"] = targets[2]
                        record["closed_at"] = self.now()

                        record["evaluation_status"] = "TP3_TOUCHED"

                        events.append({
                            "id": record["id"],
                            "market": market,
                            "event": "WIN",
                            "level": "TP3"
                        })

                        changed = True
                        break

                    changed = True

                else:

                    record["last_evaluated_candle_time"] = candle_time
                    changed = True

        if changed:
            self.save()

        return events

    def calculate_stats(self, records):

        closed = [
            record
            for record in records
            if record.get("status") == "CLOSED"
        ]

        wins = sum(
            record.get("result") == "WIN"
            for record in closed
        )

        losses = sum(
            record.get("result") == "LOSS"
            for record in closed
        )

        breakeven = sum(
            record.get("result") == "BREAKEVEN"
            for record in closed
        )

        mixed = sum(
            record.get("result") == "MIXED"
            for record in closed
        )

        review_required = sum(
            record.get("status") == "REVIEW_REQUIRED"
            for record in records
        )

        total = len(closed)
        decided = wins + losses + mixed

        return {
            "total_signals": len(records),
            "closed_signals": total,
            "open_signals": sum(
                record.get("status") == "OPEN"
                for record in records
            ),
            "wins": wins,
            "losses": losses,
            "breakeven": breakeven,
            "mixed": mixed,
            "review_required": review_required,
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

            name = str(
                record.get(field) or "UNKNOWN"
            )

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
    print("PAPER PERFORMANCE ENGINE")

    print(
        json.dumps(
            engine.statistics(),
            ensure_ascii=False,
            indent=2
        )
    )
