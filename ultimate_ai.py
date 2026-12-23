
    def evaluate_market_performance(
        self,
        market,
        candles,
    ):
        try:
            events = self.performance.evaluate_open_signals(
                market=market,
                candles=candles,
                interval_ms=self.PAPER_INTERVAL_MS,
            )

            for event in events:
                if not isinstance(event, dict):
                    continue

                event_type = event.get("event")
                signal_id = event.get("id", "نامشخص")
                event_market = event.get("market", market)
                level = event.get("level", "")

                if event_type == "TARGET_HIT":
                    price = event.get("price")

                    try:
                        price_text = f"{float(price):,.4f}"
                    except (TypeError, ValueError):
                        price_text = "نامشخص"

                    message = (
                        "🎯 حد سود معامله آزمایشی ثبت شد\n\n"
                        f"📊 بازار: {event_market}\n"
                        f"🔢 شماره سیگنال: {signal_id}\n"
                        f"✅ هدف: {level}\n"
                        f"💰 قیمت هدف: {price_text}\n\n"
                        "📌 معامله همچنان تحت پایش است."
                    )

                elif event_type == "WIN":
                    message = (
                        "🏆 معامله آزمایشی با موفقیت به هدف نهایی رسید\n\n"
                        f"📊 بازار: {event_market}\n"
                        f"🔢 شماره سیگنال: {signal_id}\n"
                        f"✅ نتیجه: حد سود سوم (TP3)\n\n"
                        "💎 وضعیت معامله: بسته‌شده در حالت آزمایشی"
                    )

                elif event_type == "LOSS":
                    message = (
                        "🛑 حد ضرر معامله آزمایشی فعال شد\n\n"
                        f"📊 بازار: {event_market}\n"
                        f"🔢 شماره سیگنال: {signal_id}\n"
                        "📉 نتیجه: زیان آزمایشی\n"
                        "📌 معامله بسته شد."
                    )

                elif event_type == "MIXED":
                    highest = event.get(
                        "highest_target_hit",
                        0
                    )

                    message = (
                        "⚠️ معامله آزمایشی پس از برخورد به حد سود "
                        "با حد ضرر بسته شد\n\n"
                        f"📊 بازار: {event_market}\n"
                        f"🔢 شماره سیگنال: {signal_id}\n"
                        f"🎯 بالاترین هدف ثبت‌شده: TP{highest}\n"
                        "📌 نتیجه: مختلط؛ نه برد کامل و نه زیان کامل."
                    )

                elif event_type == "REVIEW_REQUIRED":
                    message = (
                        "⚠️ بررسی دستی معامله آزمایشی لازم است\n\n"
                        f"📊 بازار: {event_market}\n"
                        f"🔢 شماره سیگنال: {signal_id}\n"
                        "📌 حد سود و حد ضرر در یک کندل لمس شده‌اند.\n"
                        "سامانه ترتیب برخورد را حدس نمی‌زند."
                    )

                else:
                    logger.warning(
                        "%s unknown performance event: %s",
                        market,
                        event,
                    )
                    continue

                try:
                    self.telegram.send_status(message)

                    logger.info(
                        "%s Telegram performance event sent: %s",
                        market,
                        event_type,
                    )

                except Exception:
                    logger.exception(
                        "%s Telegram performance notification failed",
                        market,
                    )

        except Exception:
            logger.exception(
                "%s paper performance evaluation failed",
                market,
            )
