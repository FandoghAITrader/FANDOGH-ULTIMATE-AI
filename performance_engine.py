    def register_signal(
        self,
        report,
        notification_status="PENDING",
        notification_reasons=None,
        signal_candle_time=None,
    ):
        if not isinstance(report, dict):
            raise ValueError("Report must be a dictionary")

        if notification_status not in ("PENDING", "SENT"):
            raise ValueError("Invalid notification status")

        if notification_reasons is None:
            notification_reasons = []

        if not isinstance(notification_reasons, (list, tuple)):
            raise ValueError("Notification reasons must be a list")

        if not all(isinstance(item, str) for item in notification_reasons):
            raise ValueError("Invalid notification reason")

        normalized_candle_time = (
            str(signal_candle_time)
            if signal_candle_time is not None
            else None
        )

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
                raise ValueError(
                    "SHORT targets must be descending and below entry"
                )

        market = str(report.get("market", "UNKNOWN")).strip()
        if not market:
            raise ValueError("Invalid market")

        confidence = report.get(
            "quality_score",
            report.get("confidence"),
        )

        if confidence is not None and not self.valid_number(confidence):
            raise ValueError("Invalid confidence score")

        record = {
            "id": self.next_id(),
            "market": market,
            "direction": direction,
            "strategy": str(report.get("strategy", "UNKNOWN")),
            "confidence": (
                float(confidence)
                if confidence is not None
                else None
            ),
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
            "pending_events": [],
            "signal_candle_time": normalized_candle_time,
            "notification_status": notification_status,
            "notification_reasons": list(notification_reasons),
        }

        self.records.append(record)

        try:
            self.save()
        except OSError:
            self.records.pop()
            raise

        logger.info("Paper signal registered: ID=%s", record["id"])
        return record["id"]
