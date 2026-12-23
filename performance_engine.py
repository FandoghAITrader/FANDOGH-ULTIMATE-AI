
    def evaluate_open_signals(
        self,
        market,
        candles,
        interval_ms=300000
    ):
        """
        Evaluate completed candles for PAPER signals.
        Ambiguous stop/target candles require manual review.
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
                candle.get("time", candle.get("timestamp"))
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

            if high <= 0 or low <= 0 or high < low:
                continue

            parsed_candles.append((candle_time, high, low))

        parsed_candles.sort(key=lambda item: item[0])

        events = []
        changed = False

        for record in self.records:
            if (
                record.get("market") != market
                or record.get("status") != "OPEN"
            ):
                continue

            created_ms = self.timestamp_ms(record.get("created_at"))

            if created_ms is None:
                record["evaluation_status"] = "INVALID_CREATED_AT"
                changed = True
                continue

            last_seen = record.get("last_evaluated_candle_time")
            last_seen = (
                int(last_seen)
                if self.valid_number(last_seen)
                else -1
            )

            direction = record["direction"]
            stop = float(record["stop_loss"])
            targets = [float(value) for value in record["take_profits"]]

            highest = int(record.get("highest_target_hit", 0) or 0)

            for candle_time, high, low in parsed_candles:

                # Only completed candles after signal creation.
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

                # OHLC data cannot establish intrabar order.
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
                        "reason": "Stop and target touched in the same candle"
                    })

                    changed = True
                    break

                if stop_hit:
                    result = "MIXED" if highest > 0 else "LOSS"

                    record["status"] = "CLOSED"
                    record["result"] = result
                    record["exit_price"] = stop
                    record["closed_at"] = self.now()
                    record["evaluation_status"] = "STOP_LOSS_TOUCHED"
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
                        for level in range(highest + 1, reached + 1):
                            if level == 3:
                                events.append({
                                    "id": record["id"],
                                    "market": market,
                                    "event": "WIN",
                                    "level": "TP3"
                                })
                            else:
                                events.append({
                                    "id": record["id"],
                                    "market": market,
                                    "event": "TARGET_HIT",
                                    "level": f"TP{level}",
                                    "price": targets[level - 1]
                                })

                        highest = reached
                        record["highest_target_hit"] = highest
                        record["last_target_hit_at"] = candle_time

                    record["last_evaluated_candle_time"] = candle_time
                    record["evaluation_status"] = f"TP{highest}_TOUCHED"
                    changed = True

                    if highest >= 3:
                        record["status"] = "CLOSED"
                        record["result"] = "WIN"
                        record["exit_price"] = targets[2]
                        record["closed_at"] = self.now()
                        record["evaluation_status"] = "TP3_TOUCHED"
                        break

                else:
                    record["last_evaluated_candle_time"] = candle_time
                    changed = True

        if changed:
            self.save()

        return events
