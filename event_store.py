
import json
import os
import copy
import hashlib
import logging
import tempfile
from datetime import datetime, timezone


logger = logging.getLogger("EVENT_STORE")


class EventStore:
    VERSION = 1

    def __init__(self, filename="event_store.json"):
        self.filename = filename
        self.events = []
        self.load()

    @staticmethod
    def now():
        return datetime.now(timezone.utc).isoformat()

    @staticmethod
    def make_id(payload):
        raw = json.dumps(
            payload,
            sort_keys=True,
            ensure_ascii=False,
            separators=(",", ":"),
            allow_nan=False,
        )
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()

    def load(self):
        if not os.path.exists(self.filename):
            self.events = []
            return

        try:
            with open(self.filename, "r", encoding="utf-8") as file:
                data = json.load(file)

            if not isinstance(data, dict):
                raise ValueError("Invalid store format")

            if data.get("version") != self.VERSION:
                raise ValueError("Unsupported store version")

            items = data.get("events")

            if not isinstance(items, list):
                raise ValueError("Invalid events collection")

            valid = []
            seen = set()

            for item in items:
                if not isinstance(item, dict):
                    continue

                event_id = item.get("id")
                payload = item.get("payload")
                status = item.get("status")

                if not isinstance(event_id, str) or not event_id:
                    continue

                if event_id in seen:
                    continue

                if not isinstance(payload, dict):
                    continue

                if status not in ("PENDING", "SENT"):
                    continue

                valid.append(copy.deepcopy(item))
                seen.add(event_id)

            self.events = valid

            logger.info("Loaded %s events", len(valid))

        except (OSError, ValueError, json.JSONDecodeError):
            logger.exception("Could not load event store")
            raise

    def save(self):
        directory = os.path.dirname(
            os.path.abspath(self.filename)
        )
        os.makedirs(directory, exist_ok=True)

        data = {
            "version": self.VERSION,
            "updated_at": self.now(),
            "events": self.events,
        }

        temporary_path = None

        try:
            with tempfile.NamedTemporaryFile(
                mode="w",
                encoding="utf-8",
                dir=directory,
                prefix=".event_store_",
                suffix=".tmp",
                delete=False,
            ) as file:
                temporary_path = file.name

                json.dump(
                    data,
                    file,
                    ensure_ascii=False,
                    indent=2,
                    allow_nan=False,
                )

                file.flush()
                os.fsync(file.fileno())

            os.replace(temporary_path, self.filename)
            temporary_path = None

        finally:
            if temporary_path and os.path.exists(temporary_path):
                os.remove(temporary_path)

    def add(self, payload):
        if not isinstance(payload, dict):
            raise ValueError("Payload must be a dictionary")

        event_id = self.make_id(payload)

        for event in self.events:
            if event.get("id") == event_id:
                return event_id, False

        item = {
            "id": event_id,
            "payload": copy.deepcopy(payload),
            "status": "PENDING",
            "created_at": self.now(),
            "sent_at": None,
        }

        self.events.append(item)

        try:
            self.save()
        except Exception:
            self.events.pop()
            raise

        return event_id, True

    def pending(self):
        return [
            copy.deepcopy(event)
            for event in self.events
            if event.get("status") == "PENDING"
        ]

    def mark_sent(self, event_id):
        if not isinstance(event_id, str) or not event_id:
            raise ValueError("Invalid event ID")

        for event in self.events:
            if event.get("id") != event_id:
                continue

            if event.get("status") == "SENT":
                return True

            previous = copy.deepcopy(event)

            event["status"] = "SENT"
            event["sent_at"] = self.now()

            try:
                self.save()
            except Exception:
                event.clear()
                event.update(previous)
                raise

            return True

        return False

    def all_events(self):
        return copy.deepcopy(self.events)

    def clear_sent(self):
        previous = copy.deepcopy(self.events)

        self.events = [
            event
            for event in self.events
            if event.get("status") != "SENT"
        ]

        try:
            self.save()
        except Exception:
            self.events = previous
            raise

    def count(self):
        return {
            "total": len(self.events),
            "pending": sum(
                event.get("status") == "PENDING"
                for event in self.events
            ),
            "sent": sum(
                event.get("status") == "SENT"
                for event in self.events
            ),
        }


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)

    store = EventStore()

    print(
        json.dumps(
            store.count(),
            ensure_ascii=False,
            indent=2,
        )
    )
