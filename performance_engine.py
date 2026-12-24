import json
import os
import math
import copy
import logging
from datetime import datetime, timezone
from collections import defaultdict

logger = logging.getLogger("FANDOGH_PERFORMANCE")


class PerformanceEngine:
    VALID_RESULTS = ("WIN", "LOSS", "BREAKEVEN", "MIXED")
    VALID_DIRECTIONS = ("LONG", "SHORT")
    VALID_STATUSES = ("OPEN", "CLOSED", "REVIEW_REQUIRED")

    MARKET_CONTEXT_FIELDS = {
        "price", "ema20", "ema50", "ema100", "ema200",
        "rsi", "adx", "macd_histogram", "atr",
        "plus_di", "minus_di", "long_score", "short_score",
        "long_votes", "short_votes", "quality_score",
        "trend", "market_trend", "structure_trend",
        "timeframe", "signal_candle_time",
        "valid_timeframes", "strategy_votes",
        "liquidity_status", "order_block_status",
        "multi_timeframe_status", "entry_timeframe_trend",
        "main_timeframe_trend", "price_position",
        "is_pullback", "data_source", "data_age_minutes",
    }

    def __init__(self, filename="performance.json"):
        self.filename = filename
        self.records = []
        self.load_error = None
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
    def _reject_json_constant(value):
        raise ValueError(f"Invalid JSON numeric constant: {value}")

    @classmethod
    def sanitize_market_context(cls, context):
        """
        Keep only explicitly approved, JSON-safe market facts.
        This is a snapshot, not a probability or performance claim.
        """
        if context is None:
            return {}

        if not isinstance(context, dict):
            raise ValueError("Market context must be a dictionary")

        clean = {}

        for key, value in context.items():
            if key not in cls.MARKET_CONTEXT_FIELDS:
                continue

            if value is None or isinstance(value, (str, bool)):
                clean[key] = value
                continue

            if isinstance(value, int):
                clean[key] = value
                continue

            if isinstance(value, float):
                if not math.isfinite(value):
                    raise ValueError(
                        f"Non-finite market context value: {key}"
                    )
                clean[key] = value
                continue

            if isinstance(value, (list, tuple)):
                safe_items = []

                for item in value[:20]:
                    if item is None or isinstance(
                        item, (str, bool, int)
                    ):
                        safe_items.append(item)
                    elif isinstance(item, float):
                        if not math.isfinite(item):
                            raise ValueError(
                                f"Non-finite list value: {key}"
                            )
                        safe_items.append(item)
                    else:
                        raise ValueError(
                            f"Unsupported list value: {key}"
                        )

                clean[key] = safe_items
                continue

            raise ValueError(
                f"Unsupported market context value: {key}"
            )

        return clean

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
            parsed = datetime.fromisoformat(
                str(value).replace("Z", "+00:00")
            )
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=timezone.utc)
            return int(parsed.timestamp() * 1000)
        except (TypeError, ValueError, OverflowError):
            return None

    @classmethod
    def _validate_loaded_record_prices(cls, record, record_id):
        """
        Validate stored entry, stop-loss and target prices.

        Legacy records without any price fields remain supported.
        Partially populated price data is rejected.
        """
        price_fields = ("entry", "stop_loss", "take_profits")
        present = [field in record for field in price_fields]

        # Preserve compatibility with legacy records.
        if not any(present):
            return

        if not all(present):
            raise ValueError(
                f"Incomplete price fields for record ID {record_id}"
            )

        entry = record["entry"]
        stop = record["stop_loss"]
        targets = record["take_profits"]
        direction = record["direction"]

        if not cls.valid_number(entry) or float(entry) <= 0:
            raise ValueError(
                f"Invalid entry for record ID {record_id}"
            )

        if not cls.valid_number(stop) or float(stop) <= 0:
            raise ValueError(
                f"Invalid stop_loss for record ID {record_id}"
            )

        entry = float(entry)
        stop = float(stop)

        if not isinstance(targets, list) or len(targets) != 3:
            raise ValueError(
                f"Invalid take_profits for record ID {record_id}"
            )

        if not all(
            cls.valid_number(value) and float(value) > 0
            for value in targets
        ):
            raise ValueError(
                f"Invalid target price for record ID {record_id}"
            )

        targets = [float(value) for value in targets]

        if direction == "LONG":
            valid_stop = stop < entry
            valid_targets = (
                all(value > entry for value in targets)
                and targets == sorted(targets)
            )
        else:
            valid_stop = stop > entry
            valid_targets = (
                all(value < entry for value in targets)
                and targets == sorted(targets, reverse=True)
            )

        if not valid_stop:
            raise ValueError(
                f"Invalid {direction} stop_loss for record ID {record_id}"
            )

        if not valid_targets:
            raise ValueError(
                f"Invalid {direction} target order for record ID {record_id}"
            )

        if "highest_target_hit" in record:
            highest = record["highest_target_hit"]
            if (
                isinstance(highest, bool)
                or not isinstance(highest, int)
                or highest < 0
                or highest > 3
            ):
                raise ValueError(
                    f"Invalid highest_target_hit for record ID {record_id}"
                )

        if "confidence" in record:
            confidence = record["confidence"]
            if confidence is not None and not cls.valid_number(confidence):
                raise ValueError(
                    f"Invalid confidence for record ID {record_id}"
                )

    def load(self):
        """
        Load storage atomically.

        Any malformed record invalidates the complete file.
        The original file is never modified by this method.
        """
        self.load_error = None

        if not os.path.exists(self.filename):
            self.records = []
            return

        try:
            with open(self.filename, "r", encoding="utf-8") as file:
                data = json.load(
                    file,
                    parse_constant=self._reject_json_constant,
                )

            if not isinstance(data, list):
                raise ValueError(
                    "Invalid performance data: expected a list"
                )

            valid = []
            seen_ids = set()

            for index, original_record in enumerate(data):
                if not isinstance(original_record, dict):
                    raise ValueError(
                        f"Invalid record at index {index}: "
                        "expected an object"
                    )

                record = copy.deepcopy(original_record)
                rid = record.get("id")

                if (
                    isinstance(rid, bool)
                    or not isinstance(rid, int)
                    or rid <= 0
                    or rid in seen_ids
                ):
                    raise ValueError(
                        f"Invalid or duplicate record ID at index {index}"
                    )

                if record.get("status") not in self.VALID_STATUSES:
                    raise ValueError(
                        f"Invalid status for record ID {rid}"
                    )

                if record.get("direction") not in self.VALID_DIRECTIONS:
                    raise ValueError(
                        f"Invalid direction for record ID {rid}"
                    )

                market = record.get("market")
                if not isinstance(market, str) or not market.strip():
                    raise ValueError(
                        f"Invalid market for record ID {rid}"
                    )

                # Validate stored price fields before accepting the record.
                self._validate_loaded_record_prices(record, rid)

                pending = record.get("pending_events", [])
                if not isinstance(pending, list):
                    raise ValueError(
                        f"Invalid pending_events for record ID {rid}"
                    )

                normalized_events = []

                for event_index, original_event in enumerate(pending):
                    if not isinstance(original_event, dict):
                        raise ValueError(
                            f"Invalid event {event_index} "
                            f"for record ID {rid}"
                        )

                    event = copy.deepcopy(original_event)
                    notification_id = event.get("notification_id")

                    if (
                        not isinstance(notification_id, str)
                        or not notification_id.strip()
                    ):
                        raise ValueError(
                            f"Invalid notification_id in record ID {rid}"
                        )

                    notification_status = event.get(
                        "notification_status"
                    )

                    if notification_status not in ("PENDING", "SENT"):
                        event["notification_status"] = "PENDING"

                    normalized_events.append(event)

                record["pending_events"] = normalized_events

                # Older records may not contain market_context.
                record["market_context"] = (
                    self.sanitize_market_context(
                        record.get("market_context", {})
                    )
                )

                seen_ids.add(rid)
                valid.append(record)

            # Assign only after every record has passed validation.
            self.records = valid

            logger.info(
                "Loaded %s performance records",
                len(self.records),
            )

        except Exception as exc:
            self.records = []
            self.load_error = (
                f"{type(exc).__name__}: {exc}"
            )
            logger.exception(
                "Performance data loading failed; "
                "storage is protected from overwrite"
            )

    def save(self):
        """
        Atomically save records.

        Refuse to overwrite storage if the initial load failed.
        """
        if self.load_error is not None:
            raise RuntimeError(
                "Performance storage is in a load-error state; "
                "refusing to overwrite the original file. "
                f"Reason: {self.load_error}"
            )

        directory = os.path.dirname(
            os.path.abspath(self.filename)
        )
        temporary = self.filename + ".tmp"

        try:
            os.makedirs(directory, exist_ok=True)

            with open(temporary, "w", encoding="utf-8") as file:
                json.dump(
                    self.records,
                    file,
                    ensure_ascii=False,
                    indent=2,
                    allow_nan=False,
                )
                file.flush()
                os.fsync(file.fileno())

            os.replace(temporary, self.filename)

        except Exception:
            logger.exception("Performance data saving failed")

            if os.path.exists(temporary):
                try:
                    os.remove(temporary)
                except OSError:
                    logger.exception(
                        "Could not remove temporary storage file"
                    )

            raise

    def next_id(self):
        ids = [
            record["id"]
            for record in self.records
            if isinstance(record.get("id"), int)
            and not isinstance(record.get("id"), bool)
        ]
        return max(ids, default=0) + 1

    @staticmethod
    def _event_notification_id(signal_id, event):
        event_type = str(event.get("event", "UNKNOWN"))
        candle_time = str(event.get("candle_time", ""))
        level = str(
            event.get("level", event.get("target_number", ""))
        )
        return f"{signal_id}:{event_type}:{candle_time}:{level}"

    def _queue_event(self, record, event):
        if not isinstance(record, dict) or not isinstance(event, dict):
            return False

        signal_id = record.get("id")
        if (
            isinstance(signal_id, bool)
            or not isinstance(signal_id, int)
            or signal_id <= 0
        ):
            return False

        notification_id = self._event_notification_id(
            signal_id, event
        )

        pending = record.setdefault("pending_events", [])
        if not isinstance(pending, list):
            raise ValueError("Invalid pending_events storage")

        for existing in pending:
            if (
                isinstance(existing, dict)
                and existing.get("notification_id") == notification_id
            ):
                return False

        notification = copy.deepcopy(event)
        notification["signal_id"] = signal_id
        notification["market"] = record.get("market", "UNKNOWN")
        notification["notification_id"] = notification_id
        notification["notification_status"] = "PENDING"
        notification["created_at"] = self.now()
        notification["sent_at"] = None

        pending.append(notification)

        logger.info(
            "Performance event queued: %s",
            notification_id,
        )
        return True

    def queue_event_notification(self, signal_id, event):
        if (
            isinstance(signal_id, bool)
            or not isinstance(signal_id, int)
            or signal_id <= 0
        ):
            raise ValueError("Invalid signal ID")

        for record in self.records:
            if record.get("id") == signal_id:
                snapshot = copy.deepcopy(self.records)

                try:
                    queued = self._queue_event(record, event)
                    if queued:
                        self.save()
                    return queued
                except Exception:
                    self.records = snapshot
                    raise

        raise ValueError("Signal not found")

    def pending_event_notifications(self):
        notifications = []

        for record in self.records:
            pending = record.get("pending_events", [])
            if not isinstance(pending, list):
                continue

            for event in pending:
                if (
                    isinstance(event, dict)
                    and event.get("notification_status") == "PENDING"
                ):
                    notifications.append(copy.deepcopy(event))

        notifications.sort(
            key=lambda item: (
                str(item.get("created_at", "")),
                str(item.get("notification_id", "")),
            )
        )
        return notifications

    def mark_event_notification_sent(self, notification_id):
        if (
            not isinstance(notification_id, str)
            or not notification_id.strip()
        ):
            raise ValueError("Invalid notification ID")

        for record in self.records:
            pending = record.get("pending_events", [])
            if not isinstance(pending, list):
                continue

            for event in pending:
                if (
                    not isinstance(event, dict)
                    or event.get("notification_id") != notification_id
                ):
                    continue

                if event.get("notification_status") == "SENT":
                    return True

                snapshot = copy.deepcopy(self.records)

                try:
                    event["notification_status"] = "SENT"
                    event["sent_at"] = self.now()
                    self.save()
                except Exception:
                    self.records = snapshot
                    raise

                logger.info(
                    "Performance notification marked SENT: %s",
                    notification_id,
                )
                return True

        return False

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
                    risk.get("direction", ""),
                ),
            )
        ).upper()

        if direction not in self.VALID_DIRECTIONS:
            raise ValueError("Invalid signal direction")

        entry = risk.get("entry", report.get("entry"))
        stop = risk.get("stop_loss", report.get("stop_loss"))
        targets = risk.get(
            "take_profits",
            report.get("take_profits", []),
        )

        for name, value in (
            ("entry", entry),
            ("stop loss", stop),
        ):
            if not self.valid_number(value) or float(value) <= 0:
                raise ValueError(f"Invalid {name}")

        entry = float(entry)
        stop = float(stop)

        if direction == "LONG" and stop >= entry:
            raise ValueError("Invalid LONG stop loss")

        if direction == "SHORT" and stop <= entry:
            raise ValueError("Invalid SHORT stop loss")

        if not isinstance(targets, (list, tuple)) or len(targets) != 3:
            raise ValueError("Exactly three targets required")

        if not all(
            self.valid_number(value) and float(value) > 0
            for value in targets
        ):
            raise ValueError("Invalid target prices")

        targets = [float(value) for value in targets]

        if direction == "LONG":
            if (
                not all(value > entry for value in targets)
                or targets != sorted(targets)
            ):
                raise ValueError(
                    "LONG targets must be ascending and above entry"
                )
        else:
            if (
                not all(value < entry for value in targets)
                or targets != sorted(targets, reverse=True)
            ):
