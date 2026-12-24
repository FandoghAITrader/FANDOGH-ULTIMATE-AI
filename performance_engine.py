    def load(self):
        """
        Load storage atomically.

        Any malformed record or duplicate notification ID
        invalidates the complete file.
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
            seen_notification_ids = set()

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

                    if notification_id in seen_notification_ids:
                        raise ValueError(
                            "Duplicate notification_id "
                            f"{notification_id!r} in performance storage"
                        )

                    seen_notification_ids.add(notification_id)

                    notification_status = event.get(
                        "notification_status"
                    )

                    if notification_status not in ("PENDING", "SENT"):
                        event["notification_status"] = "PENDING"

                    normalized_events.append(event)

                record["pending_events"] = normalized_events

                record["market_context"] = (
                    self.sanitize_market_context(
                        record.get("market_context", {})
                    )
                )

                seen_ids.add(rid)
                valid.append(record)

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
