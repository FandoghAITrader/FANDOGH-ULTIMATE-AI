
import json
import os
import math
import copy
import logging
import tempfile
import threading
from functools import wraps
from contextlib import contextmanager
from datetime import datetime, timezone
from collections import defaultdict

from durable_io import fsync_directory

try:
    import fcntl
except ImportError:
    fcntl = None

try:
    import msvcrt
except ImportError:
    msvcrt = None


logger = logging.getLogger("FANDOGH_PERFORMANCE")

_PATH_LOCKS_GUARD = threading.Lock()
_PATH_LOCKS = {}


def _path_lock(filename):
    normalized = os.path.abspath(filename)

    with _PATH_LOCKS_GUARD:
        lock = _PATH_LOCKS.get(normalized)

        if lock is None:
            lock = threading.RLock()
            _PATH_LOCKS[normalized] = lock

        return lock


@contextmanager
def _process_file_lock(filename):
    lock_path = os.path.abspath(filename) + ".lock"
    os.makedirs(os.path.dirname(lock_path), exist_ok=True)

    with open(lock_path, "a+b") as lock_file:
        if fcntl is not None:
            fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)

        elif msvcrt is not None:
            lock_file.seek(0)

            if os.path.getsize(lock_path) == 0:
                lock_file.write(b"\0")
                lock_file.flush()

            lock_file.seek(0)
            msvcrt.locking(lock_file.fileno(), msvcrt.LK_LOCK, 1)

            try:
                yield
            finally:
                lock_file.seek(0)
                msvcrt.locking(lock_file.fileno(), msvcrt.LK_UNLCK, 1)

        else:
            raise RuntimeError(
                "No supported file-locking backend is available"
            )


def _synchronized(method):
    @wraps(method)
    def wrapper(self, *args, **kwargs):
        with self._lock:
            return method(self, *args, **kwargs)
    return wrapper


def _transactional(method):
    @wraps(method)
    def wrapper(self, *args, **kwargs):
        with self._lock:
            with _path_lock(self.filename):
                with _process_file_lock(self.filename):
                    self.load()

                    if self.load_error is not None:
                        raise RuntimeError(
                            "Cannot modify invalid performance storage: "
                            f"{self.load_error}"
                        )

                    return method(self, *args, **kwargs)
    return wrapper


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
        "timeframe", "main_timeframe", "entry_timeframe",
        "signal_candle_time", "four_hour_trend", "one_hour_trend",
        "valid_timeframes", "strategy_votes",
        "liquidity_status", "order_block_status",
        "multi_timeframe_status", "entry_timeframe_trend",
        "main_timeframe_trend", "price_position",
        "is_pullback", "data_source", "data_age_minutes",
        "contract_symbol", "instrument_type", "contract_multiplier",
        "mark_price", "mark_price_time", "mark_price_age_seconds",
        "mark_basis_bps",
        "best_bid", "best_ask", "best_bid_quantity", "best_ask_quantity",
        "book_mid_price", "spread_bps", "book_time", "book_age_seconds",
        "book_source",
        "depth_bid_quantity_5", "depth_ask_quantity_5", "depth_imbalance_5",
        "depth_bid_quantity_20", "depth_ask_quantity_20", "depth_imbalance_20",
        "depth_levels_received", "depth_time", "depth_age_seconds", "depth_source",
        "funding_rate", "funding_period", "funding_period_ms",
        "next_funding_time", "funding_rate_cap", "funding_rate_floor",
        "execution_cost_status", "entry_quote_status", "entry_quote_side",
        "entry_quote_price", "entry_quote_mid", "entry_quote_spread_bps",
        "entry_spread_cost_usdt", "entry_quote_adverse_cost_usdt",
        "entry_fee_rate", "entry_fee_rate_source", "entry_fee_estimate_usdt",
        "entry_fee_status", "entry_one_way_cost_usdt",
        "depth_impact_status", "depth_quantity_unit", "depth_impact_estimate_usdt",
        "funding_retrieved_at", "mark_price_source", "funding_source",
        "market_stress_status", "global_macro_status", "global_crisis_status",
        "market_stress_risk_multiplier", "global_macro_risk_multiplier",
        "global_crisis_risk_multiplier", "global_event_multiplier",
        "environment_risk_multiplier",
    }

    def __init__(self, filename="performance.json"):
        self._lock = threading.RLock()
        self.filename = filename
        self.records = []
        self.load_error = None
        self.last_registration_rejection = None
        self._startup_recovery_pending = True
        self._startup_recovered_notifications = False
        self.load()
        self._startup_recovery_pending = False
        if self._startup_recovered_notifications and self.load_error is None:
            self.save()

    @staticmethod
    def valid_number(value):
        if isinstance(value, bool) or value is None:
            return False
        try:
            return math.isfinite(float(value))
        except (TypeError, ValueError, OverflowError):
            return False

    @classmethod
    def valid_paper_position_size(cls, position):
        """Validate the minimum sizing metadata required for PAPER risk accounting."""
        if not isinstance(position, dict):
            return False

        numeric_fields = (
            "quantity",
            "underlying_quantity",
            "estimated_stop_loss",
            "risk_budget",
        )
        values = {}
        for field in numeric_fields:
            value = position.get(field)
            if not cls.valid_number(value) or float(value) <= 0:
                return False
            values[field] = float(value)

        if values["estimated_stop_loss"] > values["risk_budget"] + 1e-8:
            return False

        if position.get("quantity_unit") not in ("BASE_ASSET", "CONTRACTS"):
            return False
        if position.get("instrument_type") not in ("SPOT", "USDT_PERPETUAL"):
            return False

        return True

    @classmethod
    def valid_production_perpetual_metadata(cls, market, position, market_context):
        """Require immutable, internally consistent Toobit perpetual metadata for production PAPER entries."""
        expected_symbols = {
            "BTC/USD": "BTC-SWAP-USDT",
            "XAU/USD": "XAU-SWAP-USDT",
        }
        expected_symbol = expected_symbols.get(market)
        if expected_symbol is None or not isinstance(position, dict) or not isinstance(market_context, dict):
            return False

        source = str(market_context.get("data_source") or "").upper()
        context_symbol = str(market_context.get("contract_symbol") or "").upper()
        context_type = str(market_context.get("instrument_type") or "").upper()
        position_symbol = str(position.get("symbol") or "").upper()
        position_type = str(position.get("instrument_type") or "").upper()
        quantity_unit = str(position.get("quantity_unit") or "").upper()
        sizing_mode = str(position.get("sizing_mode") or "").upper()

        context_multiplier = market_context.get("contract_multiplier")
        position_multiplier = position.get("contract_multiplier")
        if not (
            source == "TOOBIT_PERPETUAL"
            and context_symbol == expected_symbol
            and context_type == "USDT_PERPETUAL"
            and position_symbol == expected_symbol
            and position_type == "USDT_PERPETUAL"
            and quantity_unit == "CONTRACTS"
            and sizing_mode == "PAPER_ONLY_EXCHANGE_RULES"
            and cls.valid_number(context_multiplier)
            and float(context_multiplier) > 0
            and cls.valid_number(position_multiplier)
            and float(position_multiplier) > 0
            and math.isclose(
                float(context_multiplier),
                float(position_multiplier),
                rel_tol=1e-9,
                abs_tol=1e-12,
            )
        ):
            return False
        return True

    @staticmethod
    def now():
        return datetime.now(timezone.utc).isoformat()

    @staticmethod
    def _reject_json_constant(value):
        raise ValueError(f"Invalid JSON numeric constant: {value}")

    @classmethod
    def _sanitize_market_context_value(cls, value, key, depth=0):
        """Keep market context JSON-safe while allowing bounded nested evidence."""
        if depth > 4:
            raise ValueError(f"Market context nesting too deep: {key}")

        if value is None or isinstance(value, (str, bool, int)):
            return value

        if isinstance(value, float):
            if not math.isfinite(value):
                raise ValueError(f"Non-finite market context value: {key}")
            return value

        if isinstance(value, (list, tuple)):
            if len(value) > 20:
                raise ValueError(f"Market context list too long: {key}")
            return [
                cls._sanitize_market_context_value(item, key, depth + 1)
                for item in value
            ]

        if isinstance(value, dict):
            if len(value) > 40:
                raise ValueError(f"Market context object too large: {key}")
            clean_object = {}
            for nested_key, nested_value in value.items():
                if (
                    not isinstance(nested_key, str)
                    or not nested_key
                    or len(nested_key) > 100
                ):
                    raise ValueError(
                        f"Invalid nested market context key: {key}"
                    )
                clean_object[nested_key] = cls._sanitize_market_context_value(
                    nested_value, key, depth + 1
                )
            return clean_object

        raise ValueError(f"Unsupported market context value: {key}")

    @classmethod
    def sanitize_market_context(cls, context):
        if context is None:
            return {}

        if not isinstance(context, dict):
            raise ValueError("Market context must be a dictionary")

        clean = {}
        for key, value in context.items():
            if key not in cls.MARKET_CONTEXT_FIELDS:
                continue
            clean[key] = cls._sanitize_market_context_value(value, key)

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
        price_fields = ("entry", "stop_loss", "take_profits")
        present = [field in record for field in price_fields]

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
            raise ValueError(f"Invalid entry for record ID {record_id}")

        if not cls.valid_number(stop) or float(stop) <= 0:
            raise ValueError(f"Invalid stop_loss for record ID {record_id}")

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

    @_synchronized
    def load(self):
        self.load_error = None

        existing_by_id = {
            record.get("id"): record
            for record in self.records
            if isinstance(record, dict)
            and isinstance(record.get("id"), int)
            and not isinstance(record.get("id"), bool)
        }

        if not os.path.exists(self.filename):
            self.records.clear()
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
            seen_notification_ids = set()

            for index, original_record in enumerate(data):
                if not isinstance(original_record, dict):
                    raise ValueError(
                        f"Invalid record at index {index}: expected an object"
                    )

                record = copy.deepcopy(original_record)
                rid = record.get("id")

                if self._startup_recovery_pending and record.get("notification_status") == "IN_FLIGHT":
                    record["notification_status"] = "DELIVERY_UNKNOWN"
                    self._startup_recovered_notifications = True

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
                    raise ValueError(f"Invalid status for record ID {rid}")

                if record.get("direction") not in self.VALID_DIRECTIONS:
                    raise ValueError(f"Invalid direction for record ID {rid}")

                market = record.get("market")
                if not isinstance(market, str) or not market.strip():
                    raise ValueError(f"Invalid market for record ID {rid}")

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
                            f"Invalid event {event_index} for record ID {rid}"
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

                    if notification_id in seen_notification_ids:
                        raise ValueError(
                            "Duplicate notification_id found: "
                            f"{notification_id}"
                        )

                    seen_notification_ids.add(notification_id)

                    notification_status = event.get("notification_status")
                    if self._startup_recovery_pending and notification_status == "IN_FLIGHT":
                        event["notification_status"] = "DELIVERY_UNKNOWN"
                        self._startup_recovered_notifications = True
                    elif notification_status not in ("PENDING", "IN_FLIGHT", "DELIVERY_UNKNOWN", "SENT"):
                        event["notification_status"] = "PENDING"

                    normalized_events.append(event)

                record["pending_events"] = normalized_events
                record["market_context"] = self.sanitize_market_context(
                    record.get("market_context", {})
                )

                seen_ids.add(rid)
                valid.append(record)

            reconciled = []

            for fresh_record in valid:
                record_id = fresh_record["id"]
                existing_record = existing_by_id.get(record_id)

                if existing_record is None:
                    reconciled.append(fresh_record)
                    continue

                existing_record.clear()
                existing_record.update(fresh_record)
                reconciled.append(existing_record)

            self.records[:] = reconciled

            logger.info(
                "Loaded %s performance records",
                len(self.records),
            )

        except Exception as exc:
            self.records.clear()
            self.load_error = f"{type(exc).__name__}: {exc}"
            logger.exception(
                "Performance data loading failed; storage is protected from overwrite"
            )

    @_synchronized
    def save(self):
        if self.load_error is not None:
            raise RuntimeError(
                "Performance storage is in a load-error state; "
                "refusing to overwrite the original file. "
                f"Reason: {self.load_error}"
            )

        directory = os.path.dirname(os.path.abspath(self.filename))
        temporary = None

        try:
            os.makedirs(directory, exist_ok=True)

            fd, temporary = tempfile.mkstemp(
                prefix=os.path.basename(self.filename) + ".",
                suffix=".tmp",
                dir=directory,
                text=True,
            )

            with os.fdopen(fd, "w", encoding="utf-8") as file:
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
            temporary = None
            fsync_directory(directory)

        except Exception:
            logger.exception("Performance data saving failed")

            if temporary is not None and os.path.exists(temporary):
                try:
                    os.remove(temporary)
                except OSError:
                    logger.exception(
                        "Could not remove temporary storage file"
                    )
            raise

    @_synchronized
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
        level = str(event.get("level", event.get("target_number", "")))
        return f"{signal_id}:{event_type}:{candle_time}:{level}"

    @_synchronized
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

        notification_id = self._event_notification_id(signal_id, event)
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

        logger.info("Performance event queued: %s", notification_id)
        return True

    @_transactional
    @_synchronized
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

    @_synchronized
    def pending_event_notifications(self):
        notifications = []

        for record in self.records_snapshot():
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

    @_transactional
    @_synchronized
    def claim_event_notification(self, notification_id):
        """Persist a delivery claim before network I/O."""
        if not isinstance(notification_id, str) or not notification_id.strip():
            raise ValueError("Invalid notification ID")
        for record in self.records:
            for event in record.get("pending_events", []):
                if not isinstance(event, dict) or event.get("notification_id") != notification_id:
                    continue
                if event.get("notification_status") != "PENDING":
                    return False
                snapshot = copy.deepcopy(self.records)
                try:
                    event["notification_status"] = "IN_FLIGHT"
                    event["attempted_at"] = self.now()
                    self.save()
                except Exception:
                    self.records = snapshot
                    raise
                return True
        return False

    @_transactional
    @_synchronized
    def mark_event_notification_unknown(self, notification_id):
        if not isinstance(notification_id, str) or not notification_id.strip():
            raise ValueError("Invalid notification ID")
        for record in self.records:
            for event in record.get("pending_events", []):
                if isinstance(event, dict) and event.get("notification_id") == notification_id:
                    if event.get("notification_status") == "SENT":
                        return False
                    snapshot = copy.deepcopy(self.records)
                    try:
                        event["notification_status"] = "DELIVERY_UNKNOWN"
                        event["unknown_at"] = self.now()
                        self.save()
                    except Exception:
                        self.records = snapshot
                        raise
                    return True
        return False

    @_transactional
    @_synchronized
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

    @_transactional
    @_synchronized
    def claim_signal_notification(self, signal_id):
        """Persist a delivery claim before Telegram I/O."""
        if isinstance(signal_id, bool) or not isinstance(signal_id, int) or signal_id <= 0:
            raise ValueError("Invalid signal ID")
        for record in self.records:
            if record.get("id") != signal_id:
                continue
            if record.get("notification_status") != "PENDING":
                return False
            snapshot = copy.deepcopy(self.records)
            try:
                record["notification_status"] = "IN_FLIGHT"
                record["telegram_attempted_at"] = self.now()
                self.save()
            except Exception:
                self.records = snapshot
                raise
            return True
        return False

    @_transactional
    @_synchronized
    def mark_signal_notification_unknown(self, signal_id):
        if isinstance(signal_id, bool) or not isinstance(signal_id, int) or signal_id <= 0:
            raise ValueError("Invalid signal ID")
        for record in self.records:
            if record.get("id") != signal_id:
                continue
            if record.get("notification_status") == "SENT":
                return False
            snapshot = copy.deepcopy(self.records)
            try:
                record["notification_status"] = "DELIVERY_UNKNOWN"
                record["telegram_unknown_at"] = self.now()
                self.save()
            except Exception:
                self.records = snapshot
                raise
            return True
        return False

    @_transactional
    @_synchronized
    def mark_signal_notification_sent(self, signal_id):
        if (
            isinstance(signal_id, bool)
            or not isinstance(signal_id, int)
            or signal_id <= 0
        ):
            raise ValueError("Invalid signal ID")

        for record in self.records:
            if record.get("id") != signal_id:
                continue

            if record.get("notification_status") == "SENT":
                return True

            snapshot = copy.deepcopy(self.records)
            try:
                record["notification_status"] = "SENT"
                record["telegram_sent_at"] = self.now()
                self.save()
            except Exception:
                self.records = snapshot
                raise

            logger.info(
                "Paper signal notification marked SENT: %s",
                signal_id,
            )
            return True

        return False

    @_synchronized
    def records_snapshot(self):
        with _path_lock(self.filename):
            with _process_file_lock(self.filename):
                self.load()

                if self.load_error is not None:
                    raise RuntimeError(
                        "Cannot read invalid performance storage: "
                        f"{self.load_error}"
                    )

                return copy.deepcopy(self.records)

    def _reject_registration(self, reason_code, reason, **details):
        """Keep a structured, read-only explanation for the latest rejected registration."""
        rejection = {
            "reason_code": str(reason_code),
            "reason": str(reason),
            "details": details,
        }
        self.last_registration_rejection = rejection
        logger.warning(
            "PAPER_REGISTRATION_REJECTED | code=%s | reason=%s | details=%s",
            rejection["reason_code"], rejection["reason"], rejection["details"],
        )
        return None

    @_transactional
    @_synchronized
    def register_signal(self, report):
        self.last_registration_rejection = None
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

        for name, value in (("entry", entry), ("stop loss", stop)):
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
                raise ValueError(
                    "SHORT targets must be descending and below entry"
                )

        market = str(report.get("market", "UNKNOWN")).strip()
        if not market:
            raise ValueError("Invalid market")

        # Production PAPER registrations are fail-closed: no signal may be
        # persisted unless the source, exact contract and sizing metadata all
        # agree. Legacy/generic engine callers remain available for unit tests
        # and historical imports, but cannot enter the production pipeline.
        aggregate_risk_cap = report.get("aggregate_risk_cap")
        production_registration = (
            report.get("enforce_market_uniqueness") is True
            or aggregate_risk_cap is not None
        )
        if production_registration:
            production_context = report.get("market_context")
            candidate_size = risk.get("position_size")
            if (
                not self.valid_paper_position_size(candidate_size)
                or not self.valid_production_perpetual_metadata(
                    market, candidate_size, production_context
                )
            ):
                return self._reject_registration(
                    "INVALID_PRODUCTION_PERPETUAL_METADATA",
                    "Missing or inconsistent verified Toobit USDT perpetual metadata",
                    market=market,
                )

        # Portfolio-aware paper signals reserve risk atomically while the
        # performance store is locked. Legacy/generic callers remain unchanged.
        if aggregate_risk_cap is not None:
            if (
                not self.valid_number(aggregate_risk_cap)
                or float(aggregate_risk_cap) <= 0
            ):
                raise ValueError("Invalid aggregate risk cap")

            candidate_size = risk.get("position_size")
            if not self.valid_paper_position_size(candidate_size):
                return self._reject_registration(
                    "INVALID_CANDIDATE_POSITION_SIZE",
                    "Missing or invalid PAPER position sizing",
                    market=market,
                )

            candidate_budget = candidate_size["risk_budget"]

            active_reserved = 0.0
            for existing in self.records:
                if (
                    not isinstance(existing, dict)
                    or existing.get("status") not in ("OPEN", "REVIEW_REQUIRED")
                ):
                    continue

                existing_size = existing.get("position_size")
                if not isinstance(existing_size, dict):
                    return self._reject_registration(
                        "ACTIVE_RECORD_POSITION_SIZE_MISSING",
                        "Aggregate-risk check failed closed because an active record has no position sizing",
                        record_id=existing.get("id"),
                        market=existing.get("market"),
                        status=existing.get("status"),
                    )

                existing_budget = existing_size.get("risk_budget")
                existing_loss = existing_size.get("estimated_stop_loss")
                if (
                    not self.valid_number(existing_budget)
                    or float(existing_budget) <= 0
                    or not self.valid_number(existing_loss)
                    or float(existing_loss) <= 0
                    or float(existing_loss) > float(existing_budget) + 1e-8
                ):
                    return self._reject_registration(
                        "ACTIVE_RECORD_RISK_METADATA_INVALID",
                        "Aggregate-risk check failed closed because an active record has invalid risk metadata",
                        record_id=existing.get("id"),
                        market=existing.get("market"),
                        status=existing.get("status"),
                    )

                active_reserved += float(existing_budget)

            if (
                active_reserved + float(candidate_budget)
                > float(aggregate_risk_cap) + 1e-8
            ):
                return self._reject_registration(
                    "AGGREGATE_RISK_CAP_REACHED",
                    "Aggregate PAPER risk cap would be exceeded",
                    active_reserved=active_reserved,
                    candidate_risk=float(candidate_budget),
                    aggregate_risk_cap=float(aggregate_risk_cap),
                )

        # Uniqueness is opt-in. The main paper-signal pipeline
        # explicitly enables it; generic engine users and tests
        # retain the ability to register multiple historical records.
        enforce_uniqueness = report.get(
            "enforce_market_uniqueness",
            False,
        )

        if not isinstance(enforce_uniqueness, bool):
            raise ValueError("Invalid enforce_market_uniqueness")

        # The production signal pipeline enables market uniqueness. Require
        # complete exchange-rule sizing even when an aggregate cap is omitted,
        # so every newly registered production PAPER trade is measurable.
        if (
            enforce_uniqueness
            and aggregate_risk_cap is None
            and not self.valid_paper_position_size(risk.get("position_size"))
        ):
            return self._reject_registration(
                "INVALID_CANDIDATE_POSITION_SIZE",
                "Production PAPER signal is missing valid position sizing",
                market=market,
            )

        signal_timeframe = str(report.get("timeframe") or "15m").strip().lower()
        enforce_daily_timeframe_uniqueness = report.get(
            "enforce_daily_timeframe_uniqueness", False
        )
        if not isinstance(enforce_daily_timeframe_uniqueness, bool):
            raise ValueError("Invalid enforce_daily_timeframe_uniqueness")

        if enforce_daily_timeframe_uniqueness:
            if signal_timeframe != "1h":
                raise ValueError("Daily signal limit only supports the 1h timeframe")
            today_utc = datetime.now(timezone.utc).date()
            for existing in self.records:
                existing_market = str(existing.get("market") or "").strip()
                existing_timeframe = str(
                    existing.get("timeframe") or ""
                ).strip().lower()
                if (
                    existing_market != market
                    or existing_timeframe != signal_timeframe
                ):
                    continue
                try:
                    created = datetime.fromisoformat(
                        str(existing.get("created_at")).replace("Z", "+00:00")
                    )
                    if created.tzinfo is None:
                        created = created.replace(tzinfo=timezone.utc)
                    created_date = created.astimezone(timezone.utc).date()
                except (TypeError, ValueError, OverflowError):
                    return self._reject_registration(
                        "DAILY_SLOT_BLOCKED_INVALID_RECORD_TIMESTAMP",
                        "Daily PAPER slot cannot be checked because an existing record timestamp is invalid",
                        market=market,
                        timeframe=signal_timeframe,
                        record_id=existing.get("id"),
                    )
                if created_date == today_utc:
                    return self._reject_registration(
                        "DAILY_MARKET_TIMEFRAME_LIMIT_REACHED",
                        "A PAPER signal already exists for this market and timeframe today",
                        market=market,
                        timeframe=signal_timeframe,
                        record_id=existing.get("id"),
                    )

        enforce_four_hour_slot_uniqueness = report.get(
            "enforce_four_hour_slot_uniqueness", False
        )
        if not isinstance(enforce_four_hour_slot_uniqueness, bool):
            raise ValueError("Invalid enforce_four_hour_slot_uniqueness")

        enforce_one_hour_slot_uniqueness = report.get(
            "enforce_one_hour_slot_uniqueness", False
        )
        if not isinstance(enforce_one_hour_slot_uniqueness, bool):
            raise ValueError("Invalid enforce_one_hour_slot_uniqueness")

        slot_policy = None
        if enforce_four_hour_slot_uniqueness:
            if signal_timeframe != "4h":
                raise ValueError("Four-hour slot limit only supports the 4h timeframe")
            slot_policy = ("4h", 4 * 60 * 60)
        if enforce_one_hour_slot_uniqueness:
            if signal_timeframe != "1h":
                raise ValueError("One-hour slot limit only supports the 1h timeframe")
            slot_policy = ("1h", 60 * 60)

        if slot_policy is not None:
            slot_timeframe, slot_seconds = slot_policy
            current_slot = int(
                datetime.now(timezone.utc).timestamp() // slot_seconds
            )
            for existing in self.records:
                if str(existing.get("timeframe") or "").strip().lower() != slot_timeframe:
                    continue
                try:
                    created = datetime.fromisoformat(
                        str(existing.get("created_at")).replace("Z", "+00:00")
                    )
                    if created.tzinfo is None:
                        created = created.replace(tzinfo=timezone.utc)
                    existing_slot = int(
                        created.astimezone(timezone.utc).timestamp() // slot_seconds
                    )
                except (TypeError, ValueError, OverflowError, OSError):
                    return self._reject_registration(
                        "GLOBAL_TIMEFRAME_SLOT_BLOCKED_INVALID_TIMESTAMP",
                        "Global PAPER timeframe slot cannot be checked because an existing record timestamp is invalid",
                        timeframe=slot_timeframe,
                        record_id=existing.get("id"),
                    )
                if existing_slot == current_slot:
                    return self._reject_registration(
                        "GLOBAL_TIMEFRAME_SLOT_ALREADY_USED",
                        "The global PAPER timeframe slot is already occupied",
                        timeframe=slot_timeframe,
                        record_id=existing.get("id"),
                        market=existing.get("market"),
                        status=existing.get("status"),
                    )

        if enforce_uniqueness:
            for existing in self.records:
                if (
                    str(existing.get("market", "")).strip() == market
                    and str(existing.get("timeframe") or "15m").strip().lower() == signal_timeframe
                    and existing.get("status") in (
                        "OPEN",
                        "REVIEW_REQUIRED",
                    )
                ):
                    return self._reject_registration(
                        "DUPLICATE_ACTIVE_MARKET_TIMEFRAME",
                        "An OPEN or REVIEW_REQUIRED PAPER record already exists for this market and timeframe",
                        market=market,
                        timeframe=signal_timeframe,
                        record_id=existing.get("id"),
                        status=existing.get("status"),
                    )

        confidence = report.get(
            "quality_score",
            report.get("confidence"),
        )
        if confidence is not None and not self.valid_number(confidence):
            raise ValueError("Invalid confidence score")

        notification_reasons = report.get("notification_reasons", [])
        if not isinstance(notification_reasons, (list, tuple)):
            raise ValueError("Invalid notification reasons")

        market_context = self.sanitize_market_context(
            report.get("market_context", {})
        )

        record = {
            "id": self.next_id(),
            "market": market,
            "direction": direction,
            "strategy": str(report.get("strategy", "UNKNOWN")),
            "confidence": (
                float(confidence) if confidence is not None else None
            ),
            "timeframe": report.get("timeframe"),
            "entry": entry,
            "stop_loss": stop,
            "take_profits": targets,
            "position_size": copy.deepcopy(
                risk.get("position_size")
            ) if isinstance(risk.get("position_size"), dict) else None,
            "risk_budget": (
                float(risk["position_size"]["risk_budget"])
                if (
                    isinstance(risk.get("position_size"), dict)
                    and self.valid_number(
                        risk["position_size"].get("risk_budget")
                    )
                    and float(risk["position_size"]["risk_budget"]) > 0
                )
                else None
            ),
            "aggregate_risk_cap": (
                float(aggregate_risk_cap)
                if aggregate_risk_cap is not None else None
            ),
            "reserved_risk_amount": (
                float(risk["position_size"]["risk_budget"])
                if aggregate_risk_cap is not None else None
            ),
            "cost_model": copy.deepcopy(
                report.get("cost_model")
            ) if isinstance(report.get("cost_model"), dict) else None,
            "status": "OPEN",
            "result": None,
            "exit_price": None,
            "created_at": self.now(),
            "lifecycle_policy_version": 2,
            "closed_at": None,
            "mode": "PAPER_ONLY",
            "highest_target_hit": 0,
            "last_evaluated_candle_time": None,
            "entry_candle_time": None,
            "exit_candle_time": None,
            "candle_interval_ms": None,
            "target_hit_candle_times": [None, None, None],
            "funding_timing_version": (
                1
                if isinstance(risk.get("position_size"), dict)
                and risk["position_size"].get("instrument_type") == "USDT_PERPETUAL"
                else None
            ),
            "funding_status": (
                "PENDING"
                if isinstance(risk.get("position_size"), dict)
                and risk["position_size"].get("instrument_type") == "USDT_PERPETUAL"
                else None
            ),
            "funding_included": (
                False
                if isinstance(risk.get("position_size"), dict)
                and risk["position_size"].get("instrument_type") == "USDT_PERPETUAL"
                else None
            ),
            "funding_pnl": None,
            "funding_payments": [],
            "funding_checked_at": None,
            "evaluation_status": "PENDING",
            "pending_events": [],
            "signal_candle_time": (
                str(report.get("signal_candle_time"))
                if report.get("signal_candle_time") is not None
                else None
            ),
            "market_context": market_context,
            "notification_status": report.get("notification_status"),
            "notification_reasons": copy.deepcopy(
                list(notification_reasons)
            ),
        }

        snapshot = copy.deepcopy(self.records)
        try:
            self.records.append(record)
            self.save()
        except Exception:
            self.records = snapshot
            raise

        logger.info("Paper signal registered: ID=%s", record["id"])
        return record["id"]

    @_transactional
    @_synchronized
    def close_signal(self, signal_id, result, exit_price):
        if (
            isinstance(signal_id, bool)
            or not isinstance(signal_id, int)
            or signal_id <= 0
        ):
            raise ValueError("Invalid signal ID")

        reported_result = str(result).upper()
        if reported_result not in self.VALID_RESULTS:
            raise ValueError("Invalid result")

        if (
            not self.valid_number(exit_price)
            or float(exit_price) <= 0
        ):
            raise ValueError("Invalid exit price")

        from paper_metrics import PaperMetrics

        for record in self.records:
            if record.get("id") != signal_id:
                continue

            if record.get("status") not in (
                "OPEN",
                "REVIEW_REQUIRED",
            ):
                raise ValueError("Signal already closed")

            # Instrument-source quarantine is not a normal lifecycle review.
            # Never allow a Spot/mismatched record to be manually closed into
            # the Futures PAPER performance history.
            if (
                record.get("status") == "REVIEW_REQUIRED"
                and str(record.get("evaluation_status") or "").upper()
                == "INSTRUMENT_SOURCE_MISMATCH"
            ):
                raise ValueError(
                    "Instrument-mismatched PAPER record is quarantined "
                    "and cannot be manually closed or counted as Futures performance"
                )

            snapshot = copy.deepcopy(self.records)

            try:
                candidate = copy.deepcopy(record)
                candidate.update({
                    "status": "CLOSED",
                    "exit_price": float(exit_price),
                    "evaluation_status": "MANUALLY_CLOSED",
                })

                measured_r = PaperMetrics.trade_r_multiple(candidate)
                if measured_r is None:
                    raise ValueError(
                        "Manual close cannot be measured safely"
                    )

                if measured_r > 0:
                    calculated_result = "WIN"
                elif measured_r < 0:
                    calculated_result = "LOSS"
                else:
                    calculated_result = "BREAKEVEN"

                record.update({
                    "status": "CLOSED",
                    "result": calculated_result,
                    "reported_result": reported_result,
                    "exit_price": float(exit_price),
                    "closed_at": self.now(),
                    "evaluation_status": "MANUALLY_CLOSED",
                    "funding_status": (
                        "MANUAL_CLOSE_CANDLE_TIME_UNAVAILABLE"
                        if record.get("funding_timing_version") == 1
                        else record.get("funding_status")
                    ),
                })
                self.save()

            except Exception:
                self.records = snapshot
                raise

            return True

        raise ValueError("Signal not found")


    @_transactional
    @_synchronized
    def update_funding_reconciliation(self, signal_id, result):
        """Persist a read-only historical funding result for a closed PAPER trade."""
        if (
            isinstance(signal_id, bool)
            or not isinstance(signal_id, int)
            or signal_id <= 0
        ):
            raise ValueError("Invalid signal ID")
        if not isinstance(result, dict):
            raise ValueError("Funding reconciliation result must be a dictionary")

        status = result.get("funding_status")
        included = result.get("funding_included")
        payments = result.get("funding_payments", [])
        funding_pnl = result.get("funding_pnl")
        if not isinstance(status, str) or not status.strip():
            raise ValueError("Invalid funding reconciliation status")
        if not isinstance(included, bool):
            raise ValueError("Invalid funding inclusion flag")
        if not isinstance(payments, list) or not all(
            isinstance(item, dict) for item in payments
        ):
            raise ValueError("Invalid funding payment details")
        if included and (
            not self.valid_number(funding_pnl)
        ):
            raise ValueError("Included funding must have a finite PnL")

        base_costs_available = result.get("funding_base_costs_available") is True
        costs = result.get("costs")
        net_after_funding = result.get("net_pnl_after_funding")
        if base_costs_available:
            if (
                not included
                or not isinstance(costs, dict)
                or costs.get("funding_included") is not True
                or any(
                    not self.valid_number(costs.get(field))
                    for field in (
                        "gross_pnl", "fees", "slippage_bps", "slippage_cost",
                        "net_pnl_before_funding", "funding_pnl", "net_pnl",
                    )
                )
                or not self.valid_number(net_after_funding)
                or not isinstance(costs.get("cost_model_source"), str)
                or not costs.get("cost_model_source", "").strip()
                or not isinstance(costs.get("funding_source"), str)
                or not costs.get("funding_source", "").strip()
                or costs.get("funding_source") != result.get("funding_source")
                or not math.isclose(
                    float(costs["net_pnl_before_funding"]),
                    float(costs["gross_pnl"])
                    - float(costs["fees"])
                    - float(costs["slippage_cost"]),
                    rel_tol=1e-9,
                    abs_tol=1e-7,
                )
                or not math.isclose(
                    float(costs["net_pnl"]),
                    float(net_after_funding),
                    rel_tol=1e-9,
                    abs_tol=1e-8,
                )
                or not math.isclose(
                    float(costs["funding_pnl"]),
                    float(funding_pnl),
                    rel_tol=1e-9,
                    abs_tol=1e-8,
                )
                or not math.isclose(
                    float(costs["net_pnl"]),
                    float(costs["net_pnl_before_funding"])
                    + float(costs["funding_pnl"]),
                    rel_tol=1e-9,
                    abs_tol=1e-8,
                )
            ):
                raise ValueError("Complete net costs must match reconciled funding")
        elif costs is not None or net_after_funding is not None:
            raise ValueError(
                "Net costs cannot be stored without complete base costs"
            )

        for record in self.records:
            if record.get("id") != signal_id:
                continue
            if record.get("status") != "CLOSED":
                raise ValueError("Funding can only be reconciled for closed trades")
            if record.get("funding_included") is True:
                return False

            snapshot = copy.deepcopy(self.records)
            try:
                record.update({
                    "funding_included": included,
                    "funding_pnl": float(funding_pnl) if included else None,
                    "funding_payments": copy.deepcopy(payments),
                    "funding_status": status,
                    "funding_source": result.get("funding_source"),
                    "funding_history_source": result.get("funding_history_source"),
                    "funding_mark_source": result.get("funding_mark_source"),
                    "funding_base_costs_available": bool(
                        result.get("funding_base_costs_available", False)
                    ),
                    "net_pnl_after_funding": (
                        float(result["net_pnl_after_funding"])
                        if self.valid_number(result.get("net_pnl_after_funding"))
                        else None
                    ),
                    "costs": copy.deepcopy(costs) if base_costs_available else None,
                    "funding_error": (
                        str(result.get("funding_error"))
                        if result.get("funding_error") is not None else None
                    ),
                    "funding_checked_at": self.now(),
                })
                self.save()
            except Exception:
                self.records = snapshot
                raise
            return True

        raise ValueError("Signal not found")

    @_transactional
    @_synchronized
    def evaluate_open_signals(
        self, market, candles, interval_ms=300000, timeframe=None,
        instrument_context=None, strict_initial_checkpoint=False,
    ):
        if not isinstance(market, str) or not market.strip():
            raise ValueError("Invalid market")

        if (
            not self.valid_number(interval_ms)
            or int(interval_ms) <= 0
        ):
            raise ValueError("Invalid candle interval")
        effective_interval_ms = int(interval_ms)
        if timeframe is not None and effective_interval_ms == 300_000:
            timeframe_intervals = {
                "1m": 60_000, "5m": 300_000, "15m": 900_000,
                "1h": 3_600_000, "4h": 14_400_000,
                "1d": 86_400_000,
            }
            effective_interval_ms = timeframe_intervals.get(
                str(timeframe).lower(), effective_interval_ms
            )

        if instrument_context is not None and not isinstance(instrument_context, dict):
            raise ValueError("Instrument context must be a dictionary")
        if not isinstance(strict_initial_checkpoint, bool):
            raise ValueError("strict_initial_checkpoint must be a boolean")

        expected_symbols = {
            "BTC/USD": "BTC-SWAP-USDT",
            "XAU/USD": "XAU-SWAP-USDT",
        }

        if hasattr(candles, "to_dict"):
            candles = candles.to_dict("records")

        if not isinstance(candles, (list, tuple)):
            return []

        parsed = []

        for candle in candles:
            if not isinstance(candle, dict):
                continue

            stamp = self.timestamp_ms(
                candle.get("time", candle.get("timestamp"))
            )
            high = candle.get("high")
            low = candle.get("low")

            if (
                stamp is None
                or not self.valid_number(high)
                or not self.valid_number(low)
            ):
                continue

            high = float(high)
            low = float(low)
            raw_open = candle.get("open")
            open_price = (
                float(raw_open)
                if self.valid_number(raw_open) and float(raw_open) > 0
                else None
            )

            if low <= 0 or high < low:
                continue
            if open_price is not None and not low <= open_price <= high:
                continue

            parsed.append((stamp, open_price, high, low))

        parsed.sort(key=lambda item: item[0])
        unique = {candle[0]: candle for candle in parsed}
        parsed = [unique[key] for key in sorted(unique)]

        snapshot = copy.deepcopy(self.records)
        events = []
        changed = False

        def capture_exit_quote(record, level, candle_time, theoretical_price, quantity, final=False):
            from execution_cost_engine import ExecutionCostEngine

            position = record.get("position_size")
            cost_model = record.get("cost_model")
            fee_rate = (
                cost_model.get("fee_rate")
                if isinstance(cost_model, dict) else None
            )
            observation = ExecutionCostEngine.estimate_exit_observation(
                market=market,
                direction=record.get("direction"),
                theoretical_exit_price=theoretical_price,
                exit_quantity=quantity,
                position_size=position,
                market_context=instrument_context or {},
                candle_time=candle_time,
                interval_ms=effective_interval_ms,
                fee_rate=fee_rate,
            )
            observation.update({
                "level": level,
                "candle_time": int(candle_time),
                "theoretical_exit_level_price": float(theoretical_price),
            })
            observations = record.setdefault("exit_quote_observations", [])
            if not isinstance(observations, list):
                observations = []
                record["exit_quote_observations"] = observations
            observation_key = (str(level), int(candle_time))
            already_recorded = any(
                isinstance(existing, dict)
                and (
                    str(existing.get("level")),
                    self.timestamp_ms(existing.get("candle_time")),
                ) == observation_key
                for existing in observations
            )
            if not already_recorded and len(observations) < 12:
                observations.append(observation)
            if final and record.get("final_exit_quote_observation") is None:
                record["final_exit_quote_observation"] = copy.deepcopy(observation)
            return observation

        def exit_quantities_for_record(record):
            """Return exact lot-valid TP legs, preserving legacy-only estimates."""
            position = record.get("position_size")
            if not isinstance(position, dict):
                return None
            lot_keys = (
                "contract_quantity_step",
                "underlying_step_size",
                "min_underlying_quantity",
            )
            has_lot_metadata = any(key in position for key in lot_keys)
            if has_lot_metadata:
                if not all(key in position for key in lot_keys):
                    return None
                from position_sizing import split_position_into_thirds
                return split_position_into_thirds(position)
            # New all-in-risk positions must never fall back to fractional exits.
            if "estimated_total_stop_risk_usdt" in position:
                return None
            total = position.get("underlying_quantity")
            if not self.valid_number(total) or float(total) <= 0:
                return None
            total = float(total)
            first = total / 3.0
            second = total / 3.0
            return [first, second, total - first - second]

        def close_at_stop(record, candle_time, stop_price, highest, candle_open):
            nonlocal changed
            direction = record.get("direction")
            exit_price = float(stop_price)
            if self.valid_number(candle_open):
                candle_open = float(candle_open)
                if direction == "LONG" and candle_open < exit_price:
                    exit_price = candle_open
                elif direction == "SHORT" and candle_open > exit_price:
                    exit_price = candle_open
            gap_filled = not math.isclose(
                exit_price, float(stop_price), rel_tol=1e-12, abs_tol=1e-12
            )
            result = "MIXED" if highest > 0 else "LOSS"
            record.update({
                "status": "CLOSED",
                "result": result,
                "exit_price": exit_price,
                "closed_at": self.now(),
                # Canonical lifecycle value is shared with ordinary stop exits
                # so PaperMetrics includes this conservative review resolution.
                "evaluation_status": "STOP_LOSS_TOUCHED",
                "stop_gap_filled": gap_filled,
                "trigger_stop_price": float(stop_price),
                "last_evaluated_candle_time": int(candle_time),
                "exit_candle_time": int(candle_time),
                "exit_fill_model": "STOP_FIRST_GAP_AWARE_OHLC",
                "review_resolved_at": self.now(),
                "review_resolution": "CONSERVATIVE_STOP_FIRST",
            })
            events.append({
                "id": record["id"],
                "market": market,
                "event": result,
                "level": "STOP_LOSS",
                "highest_target_hit": highest,
                "price": exit_price,
                "trigger_price": float(stop_price),
                "gap_fill": gap_filled,
                "candle_time": int(candle_time),
                "resolution": "CONSERVATIVE_STOP_FIRST",
            })
            exit_quantities = exit_quantities_for_record(record)
            remaining_quantity = (
                sum(exit_quantities[highest:])
                if exit_quantities is not None else None
            )
            if remaining_quantity is not None and remaining_quantity > 0:
                capture_exit_quote(
                    record, "STOP_LOSS", candle_time, exit_price,
                    remaining_quantity, final=True,
                )
            changed = True

        try:
            for record in self.records:
                review_status = str(record.get("evaluation_status") or "").upper()
                # A same-candle ambiguity can be conservatively resolved only
                # when that candle's open is known. Without it, a gap through
                # the stop cannot be ruled out. Entry-overlap candles are never
                # auto-resolved: their open predates the PAPER entry.
                resolvable_review = (
                    record.get("status") == "REVIEW_REQUIRED"
                    and review_status == "AMBIGUOUS_SAME_CANDLE"
                    and self.valid_number(record.get("ambiguous_candle_open"))
                )
                if (
                    record.get("market") != market
                    or (
                        record.get("status") != "OPEN"
                        and not resolvable_review
                    )
                    or (
                        timeframe is not None
                        and str(record.get("timeframe") or "15m").lower()
                        != str(timeframe).lower()
                    )
                ):
                    continue

                if resolvable_review:
                    review_time = self.timestamp_ms(
                        record.get("ambiguous_candle_time")
                    )
                    if review_time is None:
                        review_time = self.timestamp_ms(record.get("created_at"))
                    close_at_stop(
                        record,
                        review_time,
                        float(record["stop_loss"]),
                        int(record.get("highest_target_hit", 0) or 0),
                        candle_open=record.get("ambiguous_candle_open"),
                    )
                    continue

                if instrument_context is not None and market in expected_symbols:
                    expected_symbol = expected_symbols[market]
                    current_source = str(
                        instrument_context.get("data_source") or ""
                    ).upper()
                    current_symbol = str(
                        instrument_context.get("contract_symbol") or ""
                    ).upper()
                    current_type = str(
                        instrument_context.get("instrument_type") or ""
                    ).upper()
                    current_multiplier = instrument_context.get("contract_multiplier")
                    current_is_valid = (
                        current_source == "TOOBIT_PERPETUAL"
                        and current_symbol == expected_symbol
                        and current_type == "USDT_PERPETUAL"
                        and self.valid_number(current_multiplier)
                        and float(current_multiplier) > 0
                    )

                    position = record.get("position_size")
                    previous_context = record.get("market_context")
                    previous_source = (
                        str(previous_context.get("data_source") or "").upper()
                        if isinstance(previous_context, dict) else ""
                    )
                    previous_symbol = (
                        str(previous_context.get("contract_symbol") or "").upper()
                        if isinstance(previous_context, dict) else ""
                    )
                    previous_multiplier = (
                        position.get("contract_multiplier")
                        if isinstance(position, dict) else None
                    )
                    previous_type = (
                        str(position.get("instrument_type") or "").upper()
                        if isinstance(position, dict) else ""
                    )
                    previous_symbol_matches = (
                        previous_symbol == expected_symbol
                        or (
                            not previous_symbol
                            and previous_source == "TOOBIT_PERPETUAL"
                        )
                    )
                    multiplier_matches = (
                        self.valid_number(previous_multiplier)
                        and math.isclose(
                            float(previous_multiplier),
                            float(current_multiplier)
                            if self.valid_number(current_multiplier) else -1.0,
                            rel_tol=1e-9,
                            abs_tol=1e-12,
                        )
                    )
                    previous_is_valid = (
                        previous_type == "USDT_PERPETUAL"
                        and previous_source == "TOOBIT_PERPETUAL"
                        and previous_symbol_matches
                        and multiplier_matches
                    )

                    if not current_is_valid or not previous_is_valid:
                        reason = (
                            "Open PAPER position instrument metadata does not "
                            "match the current verified Toobit USDT perpetual "
                            "contract. Position moved to review; full risk "
                            "reservation is retained."
                        )
                        record.update({
                            "status": "REVIEW_REQUIRED",
                            "evaluation_status": "INSTRUMENT_SOURCE_MISMATCH",
                            "review_reason": reason,
                            "review_required_at": self.now(),
                        })
                        events.append({
                            "id": record["id"],
                            "market": market,
                            "event": "REVIEW_REQUIRED",
                            "reason": reason,
                        })
                        changed = True
                        continue

                created_ms = self.timestamp_ms(record.get("created_at"))
                if created_ms is None:
                    record["evaluation_status"] = "INVALID_CREATED_AT"
                    changed = True
                    continue

                last_seen_raw = record.get("last_evaluated_candle_time")
                # Persisted lifecycle timestamps may come from older state
                # snapshots using seconds or ISO-8601; normalize them exactly
                # like entry/exit timestamps before computing the next candle.
                last_seen_ms = self.timestamp_ms(last_seen_raw)
                last_seen = last_seen_ms if last_seen_ms is not None else -1

                direction = record["direction"]
                stop = float(record["stop_loss"])
                targets = [
                    float(value) for value in record["take_profits"]
                ]
                highest = int(record.get("highest_target_hit", 0) or 0)

                if highest < 0 or highest > 3:
                    record["status"] = "REVIEW_REQUIRED"
                    record["evaluation_status"] = "INVALID_TARGET_PROGRESS"
                    changed = True
                    continue

                gap_interval_ms = effective_interval_ms
                entry_checkpoint = self.timestamp_ms(
                    record.get("entry_candle_time")
                )
                entry_checkpoint_valid = (
                    entry_checkpoint is not None
                    and entry_checkpoint % gap_interval_ms == 0
                    and (
                        created_ms is None
                        or entry_checkpoint <= created_ms
                        < entry_checkpoint + gap_interval_ms
                    )
                )
                initial_checkpoint = (
                    entry_checkpoint if entry_checkpoint_valid
                    else (
                        (created_ms // gap_interval_ms) * gap_interval_ms
                        if strict_initial_checkpoint and created_ms is not None
                        else None
                    )
                )
                expected_next_candle_time = (
                    last_seen + gap_interval_ms
                    if last_seen >= 0 else initial_checkpoint
                )
                for candle_time, candle_open, high, low in parsed:
                    if candle_time <= last_seen:
                        continue
                    if (
                        strict_initial_checkpoint
                        and last_seen < 0
                        and expected_next_candle_time is not None
                        and candle_time < expected_next_candle_time
                    ):
                        # Ignore historical candles wholly before this
                        # position's entry checkpoint; pre-entry gaps cannot
                        # contaminate its lifecycle evidence.
                        continue
                    if (
                        expected_next_candle_time is not None
                        and candle_time > expected_next_candle_time
                    ):
                        missing_delta_ms = (
                            candle_time - expected_next_candle_time
                        )
                        missing_intervals = max(
                            1,
                            (missing_delta_ms + gap_interval_ms - 1)
                            // gap_interval_ms,
                        )
                        reason = (
                            "Verified Toobit perpetual candle history has a gap "
                            f"of {missing_intervals} missing interval(s) after "
                            f"{expected_next_candle_time}; no exit can be inferred "
                            "from candles after the gap."
                        )
                        record.update({
                            "status": "REVIEW_REQUIRED",
                            "evaluation_status": "DATA_GAP_UNVERIFIED",
                            "review_reason": reason,
                            "review_required_at": self.now(),
                            "first_missing_candle_time": expected_next_candle_time,
                            "first_candle_after_gap_time": candle_time,
                            "missing_candle_intervals": missing_intervals,
                        })
                        events.append({
                            "id": record["id"],
                            "market": market,
                            "event": "REVIEW_REQUIRED",
                            "reason": "DATA_GAP_UNVERIFIED",
                            "missing_candle_intervals": missing_intervals,
                            "first_missing_candle_time": expected_next_candle_time,
                        })
                        changed = True
                        break

                    # Advance the expected timestamp for each successfully
                    # traversed candle in this batch. Without this update, the
                    # second contiguous new candle would be mistaken for a gap.
                    expected_next_candle_time = candle_time + gap_interval_ms

                    candle_end_time = candle_time + effective_interval_ms
                    entry_overlap = candle_time < created_ms < candle_end_time
                    if candle_time < created_ms and not entry_overlap:
                        continue

                    if entry_overlap:
                        record["entry_candle_time"] = candle_time
                        record["candle_interval_ms"] = effective_interval_ms
                        overlap_stop_hit = (
                            low <= stop if direction == "LONG"
                            else high >= stop
                        )
                        overlap_targets_hit = any(
                            high >= target if direction == "LONG"
                            else low <= target
                            for target in targets
                        )
                        if overlap_stop_hit:
                            record.update({
                                "status": "REVIEW_REQUIRED",
                                "evaluation_status": "ENTRY_CANDLE_OVERLAP_UNVERIFIABLE",
                                "review_reason": (
                                    "The entry candle includes pre-entry price action and "
                                    "also crossed the stop. A conservative stop-first "
                                    "resolution will be applied on the next lifecycle pass."
                                ),
                                "review_required_at": self.now(),
                                "ambiguous_candle_time": candle_time,
                                "ambiguous_candle_open": None,
                                "last_evaluated_candle_time": candle_time,
                            })
                            events.append({
                                "id": record["id"],
                                "market": market,
                                "event": "REVIEW_REQUIRED",
                                "candle_time": candle_time,
                                "reason": "ENTRY_CANDLE_STOP_CROSSED_WITH_PRE_ENTRY_OVERLAP",
                            })
                            changed = True
                            break

                        # Never credit a target touched in a candle that partly
                        # predates entry. Consume the ambiguous candle and resume
                        # with the next fully post-entry candle.
                        record["last_evaluated_candle_time"] = candle_time
                        record["evaluation_status"] = (
                            "ENTRY_CANDLE_TARGET_IGNORED"
                            if overlap_targets_hit
                            else "ENTRY_CANDLE_OVERLAP_SKIPPED"
                        )
                        changed = True
                        continue

                    if record.get("entry_candle_time") is None:
                        record["entry_candle_time"] = candle_time
                        record["candle_interval_ms"] = effective_interval_ms
                        changed = True

                    stop_hit = (
                        low <= stop if direction == "LONG"
                        else high >= stop
                    )

                    hit_targets = [
                        index + 1
                        for index, target in enumerate(targets)
                        if (
                            high >= target if direction == "LONG"
                            else low <= target
                        )
                    ]

                    stop_gap_at_open = (
                        candle_open is not None
                        and (
                            candle_open <= stop if direction == "LONG"
                            else candle_open >= stop
                        )
                    )
                    if stop_gap_at_open:
                        stop_fill_price = float(candle_open)
                        result = "MIXED" if highest > 0 else "LOSS"
                        gap_filled = not math.isclose(
                            stop_fill_price, float(stop),
                            rel_tol=1e-12, abs_tol=1e-12,
                        )
                        record.update({
                            "status": "CLOSED",
                            "result": result,
                            "exit_price": stop_fill_price,
                            "closed_at": self.now(),
                            "evaluation_status": "STOP_LOSS_TOUCHED",
                            "stop_gap_filled": gap_filled,
                            "trigger_stop_price": float(stop),
                            "last_evaluated_candle_time": candle_time,
                            "exit_candle_time": candle_time,
                            "candle_interval_ms": effective_interval_ms,
                            "exit_fill_model": "STOP_FIRST_GAP_AWARE_OHLC",
                        })
                        events.append({
                            "id": record["id"],
                            "market": market,
                            "event": result,
                            "level": "STOP_LOSS",
                            "highest_target_hit": highest,
                            "price": stop_fill_price,
                            "trigger_price": float(stop),
                            "gap_fill": gap_filled,
                            "candle_time": candle_time,
                        })
                        exit_quantities = exit_quantities_for_record(record)
                        remaining_quantity = (
                            sum(exit_quantities[highest:])
                            if exit_quantities is not None else None
                        )
                        if remaining_quantity is not None and remaining_quantity > 0:
                            capture_exit_quote(
                                record, "STOP_LOSS", candle_time,
                                stop_fill_price, remaining_quantity, final=True,
                            )
                        changed = True
                        break

                    if stop_hit and hit_targets:
                        record.update({
                            "status": "REVIEW_REQUIRED",
                            "evaluation_status": "AMBIGUOUS_SAME_CANDLE",
                            "ambiguous_candle_time": candle_time,
                            "ambiguous_candle_open": candle_open,
                            "last_evaluated_candle_time": candle_time,
                            "review_reason": (
                                "Stop and target were both touched in one candle; "
                                "the next lifecycle pass resolves this conservatively "
                                "as stop-first."
                            ),
                            "review_required_at": self.now(),
                        })
                        events.append({
                            "id": record["id"],
                            "market": market,
                            "event": "REVIEW_REQUIRED",
                            "candle_time": candle_time,
                            "reason": (
                                "Stop and target touched in the same candle"
                            ),
                        })
                        changed = True
                        break

                    if stop_hit and candle_open is None:
                        reason = (
                            "Stop was touched but candle open is missing; "
                            "the PAPER stop-market fill cannot be verified "
                            "against a possible opening gap."
                        )
                        record.update({
                            "status": "REVIEW_REQUIRED",
                            "evaluation_status": "STOP_FILL_UNVERIFIABLE_OPEN_MISSING",
                            "review_reason": reason,
                            "review_required_at": self.now(),
                            "last_evaluated_candle_time": candle_time,
                            "ambiguous_candle_time": candle_time,
                        })
                        events.append({
                            "id": record["id"],
                            "market": market,
                            "event": "REVIEW_REQUIRED",
                            "candle_time": candle_time,
                            "reason": reason,
                        })
                        changed = True
                        break

                    if stop_hit:
                        result = "MIXED" if highest > 0 else "LOSS"
                        stop_fill = float(stop)
                        if self.valid_number(candle_open):
                            candle_open = float(candle_open)
                            if direction == "LONG" and candle_open < stop_fill:
                                stop_fill = candle_open
                            elif direction == "SHORT" and candle_open > stop_fill:
                                stop_fill = candle_open
                        gap_filled = not math.isclose(
                            stop_fill, float(stop), rel_tol=1e-12, abs_tol=1e-12
                        )
                        record.update({
                            "status": "CLOSED",
                            "result": result,
                            "exit_price": stop_fill,
                            "closed_at": self.now(),
                            "evaluation_status": "STOP_LOSS_TOUCHED",
                            "stop_gap_filled": gap_filled,
                            "trigger_stop_price": float(stop),
                            "last_evaluated_candle_time": candle_time,
                            "exit_candle_time": candle_time,
                            "candle_interval_ms": effective_interval_ms,
                            "exit_fill_model": "STOP_FIRST_GAP_AWARE_OHLC",
                        })
                        events.append({
                            "id": record["id"],
                            "market": market,
                            "event": result,
                            "level": "STOP_LOSS",
                            "highest_target_hit": highest,
                            "price": stop_fill,
                            "trigger_price": float(stop),
                            "gap_fill": gap_filled,
                            "candle_time": candle_time,
                        })
                        exit_quantities = exit_quantities_for_record(record)
                        remaining_quantity = (
                            sum(exit_quantities[highest:])
                            if exit_quantities is not None else None
                        )
                        if remaining_quantity is not None and remaining_quantity > 0:
                            capture_exit_quote(
                                record, "STOP_LOSS", candle_time, stop_fill,
                                remaining_quantity, final=True,
                            )
                        changed = True
                        break

                    if hit_targets:
                        reached = max(hit_targets)

                        if reached > highest:
                            target_times = record.get("target_hit_candle_times")
                            if not isinstance(target_times, list) or len(target_times) != 3:
                                target_times = [None, None, None]
                            for target_number in range(highest + 1, reached + 1):
                                if target_times[target_number - 1] is None:
                                    target_times[target_number - 1] = candle_time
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
                                exit_quantities = exit_quantities_for_record(record)
                                target_quantity = (
                                    exit_quantities[target_number - 1]
                                    if exit_quantities is not None else None
                                )
                                if target_quantity is not None and target_quantity > 0:
                                    capture_exit_quote(
                                        record, f"TP{target_number}", candle_time,
                                        target_price, target_quantity,
                                        final=(target_number == 3),
                                    )

                            highest = reached
                            record["highest_target_hit"] = highest
                            record["last_target_hit_at"] = candle_time
                            record["target_hit_candle_times"] = target_times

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
                                "exit_candle_time": candle_time,
                                "candle_interval_ms": effective_interval_ms,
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

            if events:
                records_by_id = {
                    record.get("id"): record for record in self.records
                }
                for event in events:
                    record = records_by_id.get(event.get("id"))
                    if record is not None:
                        self._queue_event(record, event)
                        changed = True

            if changed:
                self.save()

        except Exception:
            self.records = snapshot
            raise

        return copy.deepcopy(events)

    @_synchronized
    def calculate_stats(self, records):
        closed = [
            record for record in records
            if record.get("status") == "CLOSED"
        ]

        wins = sum(record.get("result") == "WIN" for record in closed)
        losses = sum(record.get("result") == "LOSS" for record in closed)
        breakeven = sum(
            record.get("result") == "BREAKEVEN" for record in closed
        )
        mixed = sum(record.get("result") == "MIXED" for record in closed)

        decided = wins + losses + mixed
        total = len(records)

        return {
            "total_signals": total,
            "closed_signals": len(closed),
            "open_signals": sum(
                record.get("status") == "OPEN" for record in records
            ),
            "wins": wins,
            "losses": losses,
            "breakeven": breakeven,
            "mixed": mixed,
            "review_required": sum(
                record.get("status") == "REVIEW_REQUIRED"
                for record in records
            ),
            "win_rate_percent": (
                round(wins / decided * 100, 2) if decided else 0
            ),
            "breakeven_percent": (
                round(breakeven / len(closed) * 100, 2)
                if closed else 0
            ),
        }

    @_synchronized
    def statistics(self):
        from paper_metrics import PaperMetrics

        stats = self.calculate_stats(self.records)
        stats["markets"] = self.group_statistics("market")
        stats["strategies"] = self.group_statistics("strategy")

        # Keep operational counts and measured PAPER trade performance
        # separate: unconfigured costs must never appear as net PnL.
        stats["paper_performance"] = PaperMetrics.summarize(
            self.records
        )
        stats["paper_performance_by_market"] = (
            PaperMetrics.summarize_by_market(self.records)
        )
        stats["paper_performance_by_strategy"] = (
            PaperMetrics.summarize_by_strategy(self.records)
        )
        stats["paper_performance_by_timeframe"] = (
            PaperMetrics.summarize_by_timeframe(self.records)
        )
        return stats

    @_synchronized
    def group_statistics(self, field):
        groups = defaultdict(list)

        for record in self.records:
            groups[str(record.get(field) or "UNKNOWN")].append(record)

        return {
            name: self.calculate_stats(items)
            for name, items in groups.items()
        }

    @_synchronized
    def open_signals(self):
        return [
            copy.deepcopy(record)
            for record in self.records
            if record.get("status") == "OPEN"
        ]

    @_synchronized
    def history(self, limit=50):
        if (
            isinstance(limit, bool)
            or not isinstance(limit, int)
            or limit < 1
        ):
            raise ValueError("Invalid history limit")

        return copy.deepcopy(self.records[-limit:])


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)

    engine = PerformanceEngine()

    print("FANDOGH ULTIMATE AI - PAPER PERFORMANCE ENGINE")
    print(
        json.dumps(
            engine.statistics(),
            ensure_ascii=False,
            indent=2,
        )
    )
