import os
import math
import logging
import requests
from datetime import datetime, timezone

logger = logging.getLogger("FANDOGH_TELEGRAM")

MAX_MESSAGE_LENGTH = 4000
TIMEOUT = 20

PERSIAN_DIGITS = str.maketrans("0123456789", "۰۱۲۳۴۵۶۷۸۹")


class TelegramBot:

    def __init__(self):
        self.token = os.getenv("BOT_TOKEN")
        self.chat_id = os.getenv("CHAT_ID")

        if not self.token:
            raise ValueError("BOT_TOKEN is missing")

        if not self.chat_id:
            raise ValueError("CHAT_ID is missing")

        self.api_url = f"https://api.telegram.org/bot{self.token}"
        self.session = requests.Session()

    def _split_message(self, message):
        message = str(message)
        chunks = []

        while len(message) > MAX_MESSAGE_LENGTH:
            split_at = message.rfind("\n", 0, MAX_MESSAGE_LENGTH)

            if split_at < 1:
                split_at = MAX_MESSAGE_LENGTH

            chunks.append(message[:split_at])
            message = message[split_at:].lstrip()

        if message:
            chunks.append(message)

        return chunks

    def send_message(self, message):
        if not isinstance(message, str) or not message.strip():
            return False

        chunks = self._split_message(message)
        for chunk in chunks:
            url = f"{self.api_url}/sendMessage"

            payload = {
                "chat_id": self.chat_id,
                "text": chunk,
                "disable_web_page_preview": True
            }

            try:
                response = self.session.post(
                    url,
                    json=payload,
                    timeout=TIMEOUT
                )

                response.raise_for_status()
                result = response.json()

                if not isinstance(result, dict) or result.get("ok") is not True:
                    logger.error("Telegram API returned an invalid or rejected response")
                    return False

            except (requests.RequestException, ValueError) as error:
                # Do not log exception text or traceback: requests errors may
                # include the Telegram API URL, which contains BOT_TOKEN.
                logger.error(
                    "Telegram message delivery failed (%s)",
                    type(error).__name__,
                )
                return False

        return True

    @staticmethod
    def _format_number(value):
        try:
            number = float(value)

            if not math.isfinite(number):
                return "نامعتبر"

            return f"{number:,.4f}".translate(PERSIAN_DIGITS)

        except (TypeError, ValueError, OverflowError):
            return "نامشخص"

    @staticmethod
    def _format_market(market):
        markets = {
            "BTC/USD": "بیت‌کوین",
            "BTC/USDT": "بیت‌کوین",
            "XAU/USD": "طلای جهانی",
            "XAUUSD": "طلای جهانی",
            "GC=F": "طلای جهانی",
        }

        return markets.get(str(market).upper(), str(market))

    @staticmethod
    def _format_source(market, source=None):
        market_key = str(market).upper()
        source_key = str(source or "").upper()

        if market_key in ("BTC/USD", "BTC/USDT"):
            if "PERPETUAL" in source_key or "SWAP" in source_key:
                return "Toobit Perpetual (قرارداد دائمی)"

            if "SPOT" in source_key or "TOOBIT" in source_key:
                return "Toobit Spot (بازار نقدی)"

            return source or "منبع ثبت‌نشده"

        if market_key in ("XAU/USD", "XAUUSD", "GC=F"):
            if "PERPETUAL" in source_key or "SWAP" in source_key:
                return "Toobit Perpetual (قرارداد دائمی)"

            if "SPOT" in source_key:
                return "Spot (بازار نقدی)"

            return source or "منبع ثبت‌نشده"

        return source or "منبع ثبت‌نشده"

    @staticmethod
    def _format_score(score):
        try:
            value = float(score)

            if not math.isfinite(value):
                return "نامشخص"

            return f"{value:.1f} از ۱۰۰".replace(
                ".", "٫"
            ).translate(PERSIAN_DIGITS)

        except (TypeError, ValueError, OverflowError):
            return "نامشخص"

    def send_signal(self, signal):
        if not isinstance(signal, dict):
            return False
        direction = signal.get("signal")
        if direction not in ("LONG", "SHORT"):
            return False
        risk = signal.get("risk")
        if not isinstance(risk, dict):
            return False
        if (
            risk.get("mode") != "PAPER_ONLY"
            or risk.get("educational_only") is not True
            or risk.get("direction") != direction
        ):
            logger.error("Only validated PAPER_ONLY signals are allowed")
            return False

        targets = risk.get("take_profits")
        if not isinstance(targets, (list, tuple)) or len(targets) != 3:
            return False
        try:
            values = [float(risk.get("entry")), float(risk.get("stop_loss"))]
            values.extend(float(value) for value in targets)
            if not all(math.isfinite(value) and value > 0 for value in values):
                return False
        except (TypeError, ValueError, OverflowError):
            return False

        entry, stop_loss, *target_values = values
        if direction == "LONG":
            if not stop_loss < entry < target_values[0] < target_values[1] < target_values[2]:
                return False
        elif not stop_loss > entry > target_values[0] > target_values[1] > target_values[2] > 0:
            return False

        market = str(signal.get("market", "UNKNOWN")).upper()
        context = signal.get("market_context", {})
        if not isinstance(context, dict):
            context = {}
        source = str(context.get("data_source") or "").upper()
        contract_symbol = str(context.get("contract_symbol") or "").upper()
        if market in ("BTC/USD", "BTC/USDT"):
            symbol = "BTC-SWAP-USDT"
            if source != "TOOBIT_PERPETUAL" or contract_symbol != symbol:
                logger.error("Blocked BTC signal without verified Toobit perpetual metadata")
                return False
        elif market in ("XAU/USD", "XAUUSD"):
            symbol = "XAU-SWAP-USDT"
            if source != "TOOBIT_PERPETUAL" or contract_symbol != symbol:
                logger.error("Blocked XAU signal without verified Toobit perpetual metadata")
                return False
        else:
            symbol = market

        timeframe = str(signal.get("timeframe") or context.get("timeframe") or "").strip().upper()
        if timeframe not in ("1H", "4H", "15M"):
            return False

        quality_score = signal.get("quality_score")
        try:
            score_value = float(quality_score)
            score_text = (
                f"{score_value:.0f}/100".translate(PERSIAN_DIGITS)
                if math.isfinite(score_value) and 0 <= score_value <= 100
                else "ناموجود"
            )
        except (TypeError, ValueError, OverflowError):
            score_text = "ناموجود"

        mark_price = context.get("mark_price")
        try:
            mark_value = float(mark_price)
            mark_text = (
                self._format_number(mark_value)
                if math.isfinite(mark_value) and mark_value > 0 else "ناموجود"
            )
        except (TypeError, ValueError, OverflowError):
            mark_value = None
            mark_text = "ناموجود"

        basis = context.get("mark_basis_bps")
        try:
            basis_value = float(basis)
            basis_text = (
                f"{basis_value:+.2f} bps"
                if math.isfinite(basis_value) else "ناموجود"
            )
        except (TypeError, ValueError, OverflowError):
            basis_text = "ناموجود"

        funding = context.get("funding_rate")
        try:
            funding_value = float(funding)
            funding_text = (
                f"{funding_value * 100:+.4f}%"
                if math.isfinite(funding_value) else "ناموجود"
            )
        except (TypeError, ValueError, OverflowError):
            funding_text = "ناموجود"
        period = str(context.get("funding_period") or "").strip().upper()
        if funding_text != "ناموجود" and period:
            funding_text = f"{funding_text} / {period}"

        best_bid = context.get("best_bid")
        best_ask = context.get("best_ask")
        spread = context.get("spread_bps")
        try:
            bid_value = float(best_bid)
            ask_value = float(best_ask)
            spread_value = float(spread)
            book_text = (
                f"{self._format_number(bid_value)} / {self._format_number(ask_value)}"
                if math.isfinite(bid_value) and math.isfinite(ask_value)
                and bid_value > 0 and ask_value > bid_value
                else "ناموجود"
            )
            spread_text = (
                f"{spread_value:.2f} bps"
                if math.isfinite(spread_value) and spread_value > 0
                else "ناموجود"
            )
        except (TypeError, ValueError, OverflowError):
            book_text = "ناموجود"
            spread_text = "ناموجود"

        depth5 = context.get("depth_imbalance_5")
        depth20 = context.get("depth_imbalance_20")
        def format_imbalance(value):
            try:
                numeric = float(value)
                if math.isfinite(numeric) and -1.0 <= numeric <= 1.0:
                    return f"{numeric:+.3f}"
            except (TypeError, ValueError, OverflowError):
                pass
            return "ناموجود"
        depth5_text = format_imbalance(depth5)
        depth20_text = format_imbalance(depth20)
        entry_spread_cost = context.get("entry_spread_cost_usdt")
        entry_fee_cost = context.get("entry_fee_estimate_usdt")
        def format_cost(value):
            try:
                numeric = float(value)
                if math.isfinite(numeric) and numeric >= 0:
                    return f"{numeric:.4f} USDT"
            except (TypeError, ValueError, OverflowError):
                pass
            return "ناموجود"
        entry_spread_cost_text = format_cost(entry_spread_cost)
        entry_fee_cost_text = format_cost(entry_fee_cost)
        depth_impact_status = context.get("depth_impact_status")
        depth_impact_text = (
            "فعلاً محاسبه نمی‌شود؛ واحد حجم عمق تأیید نشده"
            if depth_impact_status == "WITHHELD_UNVERIFIED_DEPTH_QUANTITY_UNIT"
            else "ناموجود"
        )

        next_funding = context.get("next_funding_time")
        try:
            next_ms = int(float(next_funding))
            next_text = (
                datetime.fromtimestamp(next_ms / 1000, tz=timezone.utc)
                .strftime("%Y-%m-%d %H:%M UTC")
                if next_ms > 0 else "ناموجود"
            )
        except (TypeError, ValueError, OverflowError, OSError):
            next_text = "ناموجود"

        environment_lines = []
        # The unified opportunity score is diagnostic telemetry, not a win
        # probability and never a signal approval or risk instruction.
        assessment = context.get("opportunity_assessment")
        if (
            isinstance(assessment, dict)
            and assessment.get("mode") == "PAPER_ONLY"
            and assessment.get("read_only") is True
            and assessment.get("signal_impact") is False
            and assessment.get("live_orders") is False
        ):
            assessment_status = str(assessment.get("status") or "UNAVAILABLE").upper()
            coverage = assessment.get("coverage")
            try:
                coverage_value = float(coverage)
                coverage_text = (
                    f"{round(coverage_value * 3)}/3".translate(PERSIAN_DIGITS)
                    if math.isfinite(coverage_value) and 0 <= coverage_value <= 1
                    else "نامشخص"
                )
            except (TypeError, ValueError, OverflowError):
                coverage_text = "نامشخص"

            if assessment_status == "COMPLETE":
                score = assessment.get("score")
                try:
                    score_value = float(score)
                    assessment_score_text = (
                        f"{score_value:.1f}/100".translate(PERSIAN_DIGITS)
                        if math.isfinite(score_value) and 0 <= score_value <= 100
                        else "ناموجود"
                    )
                except (TypeError, ValueError, OverflowError):
                    assessment_score_text = "ناموجود"
                assessment_label = "کامل"
            elif assessment_status == "PARTIAL":
                # Never display a composite score for incomplete evidence.
                assessment_score_text = "محاسبه نشد"
                assessment_label = "ناقص"
            else:
                assessment_score_text = "محاسبه نشد"
                assessment_label = "ناموجود"

            environment_lines.append(
                "ارزیابی فرصت PAPER (تشخیصی؛ نه احتمال برد): "
                f"{assessment_label} | امتیاز: {assessment_score_text} | پوشش شواهد: {coverage_text}"
            )

        stress_status = context.get("market_stress_status")
        if stress_status:
            environment_lines.append(
                f"وضعیت تنش بازار: {str(stress_status).upper()}"
            )

        regime_transition = context.get("market_regime_transition")
        if regime_transition:
            transition_direction = str(
                context.get("market_regime_transition_direction") or "UNKNOWN"
            ).upper()
            transition_strength = str(
                context.get("market_regime_transition_strength") or "UNKNOWN"
            ).upper()
            environment_lines.append(
                "تغییر رژیم بازار: "
                f"{str(regime_transition).upper()} | "
                f"جهت: {transition_direction} | "
                f"قدرت شواهد: {transition_strength}"
            )

        transition_consensus = context.get(
            "regime_transition_consensus_status"
        )
        transition_alerts = context.get(
            "regime_transition_consensus_alerts", []
        )
        if transition_consensus:
            alert_text = ", ".join(
                str(alert).replace("_", " ")
                for alert in transition_alerts[:3]
                if isinstance(alert, str)
            ) or "بدون هشدار تأییدشده"
            environment_lines.append(
                "جمع‌بندی تغییر رژیم 4h/1h/15m: "
                f"{str(transition_consensus).upper()} | {alert_text}"
            )

        cross_status = context.get("cross_market_stress_status")
        if cross_status:
            cross_multiplier = context.get("cross_market_stress_multiplier")
            try:
                cross_multiplier_value = float(cross_multiplier)
                cross_risk_text = (
                    f"{cross_multiplier_value:.2f}x"
                    if math.isfinite(cross_multiplier_value)
                    and 0 <= cross_multiplier_value <= 1 else "نامشخص"
                )
            except (TypeError, ValueError, OverflowError):
                cross_risk_text = "نامشخص"
            environment_lines.append(
                "تنش هم‌زمان BTC/طلا: "
                f"{str(cross_status).upper()} | ضریب ریسک: {cross_risk_text}"
            )

            cross_metrics = context.get("cross_market_stress_metrics", {})
            if isinstance(cross_metrics, dict):
                btc_multiple = cross_metrics.get("btc_range_multiple")
                xau_multiple = cross_metrics.get("xau_range_multiple")
                try:
                    btc_value = float(btc_multiple)
                    xau_value = float(xau_multiple)
                    if (
                        math.isfinite(btc_value)
                        and math.isfinite(xau_value)
                        and btc_value >= 0
                        and xau_value >= 0
                    ):
                        environment_lines.append(
                            "شدت دامنه واقعی/شکاف نسبت به مبنا (BTC / طلا): "
                            f"{btc_value:.2f}x / {xau_value:.2f}x"
                        )
                except (TypeError, ValueError, OverflowError):
                    pass

        macro_status = context.get("global_macro_status")
        if macro_status:
            macro_status = str(macro_status).upper()
            macro_multiplier = context.get("global_macro_risk_multiplier")
            try:
                macro_multiplier_value = float(macro_multiplier)
                macro_risk_text = (
                    f"{macro_multiplier_value:.2f}x"
                    if math.isfinite(macro_multiplier_value)
                    and 0 <= macro_multiplier_value <= 1 else "نامشخص"
                )
            except (TypeError, ValueError, OverflowError):
                macro_risk_text = "نامشخص"
            environment_lines.append(
                f"رادار اقتصاد جهانی: {macro_status} | ضریب ریسک: {macro_risk_text}"
            )

            macro_events = context.get("global_macro_events", [])
            if not isinstance(macro_events, (list, tuple)):
                macro_events = []
            macro_headlines = []
            for event in macro_events[:2]:
                if isinstance(event, dict) and event.get("title"):
                    source_name = str(event.get("source") or "منبع رسمی")[:40]
                    title = " ".join(str(event.get("title")).split())[:140]
                    macro_headlines.append(f"{source_name}: {title}")
            environment_lines.append(
                "رویدادهای مهم: " + (
                    "\n".join(macro_headlines)
                    if macro_headlines else "رویداد مهم تازه‌ای شناسایی نشد"
                )
            )

        crisis_status = context.get("global_crisis_status")
        if crisis_status:
            crisis_status = str(crisis_status).upper()
            crisis_multiplier = context.get("global_crisis_risk_multiplier")
            try:
                crisis_multiplier_value = float(crisis_multiplier)
                crisis_risk_text = (
                    f"{crisis_multiplier_value:.2f}x"
                    if math.isfinite(crisis_multiplier_value)
                    and 0 <= crisis_multiplier_value <= 1 else "نامشخص"
                )
            except (TypeError, ValueError, OverflowError):
                crisis_risk_text = "نامشخص"
            environment_lines.append(
                f"رادار بحران‌های جهانی: {crisis_status} | ضریب ریسک: {crisis_risk_text}"
            )

            crisis_events = context.get("global_crisis_events", [])
            if not isinstance(crisis_events, (list, tuple)):
                crisis_events = []
            crisis_headlines = []
            for event in crisis_events[:2]:
                if not isinstance(event, dict):
                    continue
                headlines = event.get("headlines", [])
                if not isinstance(headlines, (list, tuple)) or not headlines:
                    continue
                headline = headlines[0]
                if isinstance(headline, dict) and headline.get("title"):
                    confidence = str(event.get("confidence") or "UNCONFIRMED")
                    category = str(event.get("category") or "GLOBAL_EVENT")
                    title = " ".join(str(headline.get("title")).split())[:120]
                    crisis_headlines.append(
                        f"{category}/{confidence}: {title}"
                    )
            environment_lines.append(
                "هشدارهای خبری: " + (
                    "\n".join(crisis_headlines)
                    if crisis_headlines else "هشدار تأییدشده‌ای وجود ندارد"
                )
            )

        if timeframe == "4H":
            # The user's primary four-hour alert is deliberately concise:
            # direction, quality, entry, stop and all three targets only.
            message = (
                f"💎 فندق | {symbol} | 4H | {direction}\n"
                f"کیفیت: {score_text}\n"
                f"ورود: {self._format_number(entry)}\n"
                f"حد ضرر: {self._format_number(stop_loss)}\n"
                f"TP1: {self._format_number(target_values[0])} | "
                f"TP2: {self._format_number(target_values[1])} | "
                f"TP3: {self._format_number(target_values[2])}\n"
                "حالت: PAPER"
            )
        else:
            message = (
                f"{symbol} | {timeframe} | {direction}\n"
                f"امتیاز کیفیت: {score_text}\n"
                f"ورود: {self._format_number(entry)}\n"
                f"حد ضرر: {self._format_number(stop_loss)}\n"
                f"TP1: {self._format_number(target_values[0])}\n"
                f"TP2: {self._format_number(target_values[1])}\n"
                f"TP3: {self._format_number(target_values[2])}\n"
                f"قیمت مارک: {mark_text}\n"
                f"فاصله آخرین قیمت تا مارک: {basis_text}\n"
                f"بهترین Bid / Ask: {book_text}\n"
                f"اسپرد دفتر سفارش: {spread_text}\n"
                f"عدم‌تعادل عمق (۵ / ۲۰ سطح): {depth5_text} / {depth20_text}\n"
                f"هزینه اسپرد ورود (تخمینی): {entry_spread_cost_text}\n"
                f"کارمزد ورود با نرخ تنظیم‌شده: {entry_fee_cost_text}\n"
                f"اثر عمق بازار: {depth_impact_text}\n"
                f"فاندینگ فعلی (تخمینی): {funding_text}\n"
                f"تسویه بعدی: {next_text}"
                + ("\n" + "\n".join(environment_lines) if environment_lines else "")
            )
        return self.send_message(message)

    def send_status(self, message):
        if not isinstance(message, str) or not message.strip():
            return False

        # Historical performance dumps are forbidden on the recurring live-status
        # channel. Monthly summaries use send_message from their dedicated workflow.
        forbidden_markers = (
            "📈 مجموع عملکرد ناخالص",
            "📉 میانگین عملکرد ناخالص",
            "🧾 جزئیات آخرین معاملات بسته‌شده",
            "📚 خلاصه عملکرد معاملات آزمایشی",
            "📋 گزارش جامع دوره‌ای",
        )
        if any(marker in message for marker in forbidden_markers):
            logger.error(
                "Blocked historical performance content from live Telegram status channel."
            )
            return False

        return self.send_message(
            "💎 فندق آلتیمیت AI پرو\n\n"
            f"{message}"
        )

    def close(self):
        self.session.close()
