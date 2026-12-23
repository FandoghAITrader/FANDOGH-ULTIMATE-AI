
import logging
import math
import re
from datetime import datetime, timezone

import pandas as pd

from market_data import fetch_market_data
from indicators import TechnicalIndicators
from strategy_engine import StrategyEngine
from signal_engine import SignalEngine
from signal_validator import SignalValidator
from market_intelligence import MarketIntelligence
from liquidity_engine import LiquidityEngine
from order_block_engine import OrderBlockEngine
from multi_timeframe import MultiTimeframeAnalyzer
from risk_engine import RiskEngine
from performance_engine import PerformanceEngine
from decision_engine import DecisionEngine
from telegram_bot import TelegramBot


logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("FANDOGH_ULTIMATE_AI")


class UltimateAI:

    MAX_DATA_AGE_MINUTES = 20
    PAPER_INTERVAL_MS = 300000

    REQUIRED_OHLCV = [
        "open", "high", "low", "close", "volume"
    ]

    def __init__(self):

        self.telegram = TelegramBot()

        self.strategy_engine = StrategyEngine()
        self.signal_engine = SignalEngine()
        self.validator = SignalValidator()

        self.market_intelligence = MarketIntelligence()
        self.liquidity_engine = LiquidityEngine()
        self.order_block_engine = OrderBlockEngine()
        self.multi_timeframe = MultiTimeframeAnalyzer()

        self.risk_engine = RiskEngine()
        self.decision_engine = DecisionEngine()
        self.performance = PerformanceEngine()

        self.markets = ["BTC/USD", "XAU/USD"]
        self.paper_balance = 1000.0

    @staticmethod
    def localize_report(message):
        """
        Persian localization for Telegram reports.

        Complete phrases are translated before exact tokens.
        Technical abbreviations and market symbols are preserved.
        """

        if not isinstance(message, str):
            return str(message)

        phrases = {
            "FANDOGH ULTIMATE AI PRO": "فندق آلتیمیت AI پرو",

            "PAPER PERFORMANCE UPDATE": "به‌روزرسانی عملکرد آزمایشی",
            "TREND ANALYSIS": "تحلیل روند",
            "MOMENTUM ANALYSIS": "تحلیل مومنتوم",
            "VOLATILITY & VOLUME": "نوسان و حجم",
            "STRATEGY ENGINE": "موتور استراتژی",
            "STRATEGY DETAILS": "جزئیات استراتژی",
            "MARKET STRUCTURE INTELLIGENCE": "هوش ساختار بازار",
            "LIQUIDITY ENGINE": "موتور نقدینگی",
            "ORDER BLOCK ENGINE": "موتور اوردربلاک",
            "MULTI-TIMEFRAME ANALYSIS": "تحلیل چندتایم‌فریمی",
            "AI DECISION ENGINE": "موتور تصمیم‌گیری هوشمند",
            "PAPER PERFORMANCE": "عملکرد معاملات آزمایشی",
            "PAPER SIGNAL LEVELS": "سطوح سیگنال آزمایشی",
            "VALIDATION ERRORS": "خطاهای اعتبارسنجی",

            "Structure observations:": "مشاهدات ساختار بازار:",
            "Liquidity observations:": "مشاهدات نقدینگی:",
            "Order block observations:": "مشاهدات اوردربلاک:",
            "Decision reasons:": "دلایل تصمیم‌گیری:",
            "Score breakdown:": "جزئیات امتیاز:",

            "No significant volume expansion": "افزایش معناداری در حجم مشاهده نشد",
            "No clear liquidity event detected": "رویداد مشخصی در نقدینگی شناسایی نشد",
            "No valid unmitigated order block detected": "اوردربلاک معتبر و دست‌نخورده‌ای شناسایی نشد",
            "Potential bullish order block detected": "اوردربلاک صعودی احتمالی شناسایی شد",
            "Inside previous range": "قیمت داخل محدوده قبلی قرار دارد",

            "EMA20 above EMA50": "EMA20 بالاتر از EMA50",
            "EMA20 below EMA50": "EMA20 پایین‌تر از EMA50",
            "EMA50 above EMA200": "EMA50 بالاتر از EMA200",
            "EMA50 below EMA200": "EMA50 پایین‌تر از EMA200",
            "Price above VWAP": "قیمت بالاتر از VWAP",
            "Price below VWAP": "قیمت پایین‌تر از VWAP",
            "RSI momentum": "مومنتوم RSI",
            "MACD histogram": "هیستوگرام MACD",
            "Stochastic": "استوکاستیک",

            "Market data unavailable.": "اطلاعات بازار در دسترس نیست.",
            "Market data collection failed.": "دریافت اطلاعات بازار ناموفق بود.",
            "Invalid market data response.": "پاسخ اطلاعات بازار نامعتبر است.",
            "Analysis failed. Check GitHub Actions logs.": "تحلیل ناموفق بود؛ گزارش اجرای گیت‌هاب را بررسی کنید.",
            "Analysis withheld.": "تحلیل به دلیل خطای اعتبارسنجی متوقف شد.",
            "No paper signal was registered.": "هیچ سیگنال آزمایشی ثبت نشد.",
            "NO CONFIRMED DIRECTION": "جهت تأییدشده‌ای وجود ندارد",
            "Waiting for stronger agreement.": "در انتظار هم‌سویی و تأیید قوی‌تر.",
            "Analysis cycle completed.": "چرخه تحلیل تکمیل شد.",
            "Educational analysis started.": "تحلیل آموزشی آغاز شد.",

            "PAPER ONLY": "فقط شبیه‌سازی؛ بدون معامله واقعی",
            "No real order.": "هیچ سفارش واقعی ثبت نشده است.",
            "No real order was placed.": "هیچ سفارش واقعی ثبت نشده است.",
            "No real orders. No live trading.": "هیچ سفارش واقعی ثبت نمی‌شود؛ معامله زنده غیرفعال است.",
            "Confirmation score is not a probability.": "امتیاز تأیید، احتمال موفقیت نیست.",
            "Indicators are not guarantees.": "اندیکاتورها تضمین‌کننده نتیجه نیستند.",

            "Independent timeframe data unavailable.": "اطلاعات مستقل تایم‌فریم‌ها در دسترس نیست.",
            "Analysis component validation failed.": "اعتبارسنجی اجزای تحلیل ناموفق بود.",
            "Signal confirmation blocked.": "تأیید سیگنال مسدود شد.",
            "An open paper record already exists.": "یک معامله آزمایشی باز برای این بازار وجود دارد.",
            "Duplicate market record prevented.": "از ثبت رکورد تکراری برای این بازار جلوگیری شد.",
            "Risk calculation or registration failed.": "محاسبه ریسک یا ثبت سیگنال ناموفق بود.",
            "No paper signal recorded.": "سیگنال آزمایشی ثبت نشد.",

            "Gold volume may represent tick volume,": "حجم طلای نمایش‌داده‌شده ممکن است حجم تیک باشد،",
            "not centralized exchange trading volume.": "و لزوماً حجم معاملات یک صرافی متمرکز نیست.",

            "No candidate zones available.": "محدوده کاندیدایی موجود نیست.",
            "No valid candidate zones available.": "محدوده کاندیدایی معتبری موجود نیست.",

            "Analysis unavailable": "تحلیل در دسترس نیست",
            "Decision engine unavailable": "موتور تصمیم‌گیری در دسترس نیست",
            "Unknown validation error": "خطای اعتبارسنجی نامشخص",

            "Insufficient candle history": "تعداد کندل‌های تاریخی کافی نیست",
            "Invalid candle collection type": "نوع داده کندل نامعتبر است",
            "Empty candle collection": "مجموعه کندل‌ها خالی است",
            "Invalid candle numbers": "مقادیر عددی کندل نامعتبر هستند",
            "Missing OHLCV columns:": "ستون‌های OHLCV موجود نیستند:",
            "Candle data contains missing values": "داده کندل‌ها دارای مقادیر خالی است",
            "Invalid close prices": "قیمت بسته‌شدن نامعتبر است",
            "Invalid open prices": "قیمت بازشدن نامعتبر است",
            "Invalid low prices": "کمترین قیمت نامعتبر است",
            "Invalid high/low relationship": "رابطه سقف و کف کندل نامعتبر است",
            "Invalid candle high": "بیشترین قیمت کندل نامعتبر است",
            "Invalid candle low": "کمترین قیمت کندل نامعتبر است",
            "Invalid volume": "حجم نامعتبر است",
            "Invalid market data age": "سن داده بازار نامعتبر است",
            "Negative market data age": "سن داده بازار منفی است",
            "Market data is too old": "اطلاعات بازار قدیمی است",

            "votes are tied or favor the opposite direction": "آرای استراتژی‌ها برابرند یا از جهت مخالف حمایت می‌کنند",
            "direction and vote dominance confirmed": "جهت و برتری آرای استراتژی‌ها تأیید شده است",
            "RSI and MACD momentum do not confirm the proposed direction": "مومنتوم RSI و MACD جهت پیشنهادی را تأیید نمی‌کنند",

            "Invalid analysis result": "نتیجه تحلیل نامعتبر است",
            "Analysis returned ERROR": "تحلیل با خطا مواجه شد",
            "Invalid decision result": "نتیجه تصمیم‌گیری نامعتبر است",
            "Invalid MTF result": "نتیجه تحلیل چندتایم‌فریمی نامعتبر است",
            "MTF returned ERROR": "تحلیل چندتایم‌فریمی با خطا مواجه شد",
            "Invalid price or ATR": "قیمت یا ATR نامعتبر است",
            "Invalid paper risk result": "نتیجه محاسبه ریسک آزمایشی نامعتبر است",
            "Incomplete paper risk result": "اطلاعات محاسبه ریسک آزمایشی ناقص است",
            "Exactly three targets required": "وجود دقیقاً سه هدف قیمتی الزامی است",
        }

        # Translate complete phrases first.
        for english in sorted(phrases, key=len, reverse=True):
            message = message.replace(english, phrases[english])

        # Translate complete tokens only.
        # This prevents corruption of identifiers such as PARTIALLY_ALIGNED.
        tokens = {
            "TREND_FOLLOWING": "دنبال‌کننده روند",
            "MOMENTUM": "مومنتوم",
            "MEAN_REVERSION": "بازگشت به میانگین",
            "BREAKOUT": "شکست محدوده",
            "VOLUME_CONFIRMATION": "تأیید حجم",

            "EDUCATIONAL_ANALYSIS_ONLY": "فقط تحلیل آموزشی",
            "PARTIALLY_ALIGNED": "هم‌سویی ناقص",
            "INCOMPLETELY_ALIGNED": "هم‌سویی ناقص",
            "FULLY_ALIGNED": "هم‌سویی کامل",
            "BULLISH_ALIGNED": "هم‌سویی صعودی",
            "BEARISH_ALIGNED": "هم‌سویی نزولی",

            "UNAVAILABLE": "ناموجود",
            "UNKNOWN": "نامشخص",
            "ERROR": "خطا",
            "OK": "موفق",
            "PARTIAL": "ناقص",
            "PASSED": "موفق",
            "FAILED": "ناموفق",
            "BLOCKED": "مسدود",

            "INDICATORS_AVAILABLE": "اندیکاتورها در دسترس‌اند",
            "WAIT": "انتظار",
            "LONG": "خرید",
            "SHORT": "فروش",
            "NONE": "هیچ‌کدام",

            "BULLISH": "صعودی",
            "BEARISH": "نزولی",
            "RANGING": "رنج",
            "MIXED": "ترکیبی",
            "NEUTRAL": "خنثی",

            "WEAK": "ضعیف",
            "MODERATE": "متوسط",
            "STRONG": "قوی",

            "TRUE": "بله",
            "FALSE": "خیر",

            "N/A": "نامشخص",
        }

        for english in sorted(tokens, key=len, reverse=True):

            pattern = (
                r"(?<![A-Za-z0-9_])"
                + re.escape(english)
                + r"(?![A-Za-z0-9_])"
            )

            message = re.sub(
                pattern,
                tokens[english],
                message,
                flags=re.IGNORECASE
            )

        # Translate report labels.
        labels = {
            "Market:": "بازار:",
            "Price:": "قیمت:",
            "Market direction:": "جهت بازار:",
            "Trend strength:": "قدرت روند:",
            "Strategy result:": "نتیجه استراتژی:",
            "Analysis status:": "وضعیت تحلیل:",
            "Signal engine direction:": "جهت موتور سیگنال:",

            "Long score:": "امتیاز خرید:",
            "Short score:": "امتیاز فروش:",
            "Long votes:": "تعداد آرای خرید:",
            "Short votes:": "تعداد آرای فروش:",

            "Status:": "وضعیت:",
            "Market trend:": "روند بازار:",
            "Structure:": "ساختار:",
            "Structure event:": "رویداد ساختاری:",
            "Swing high:": "سقف نوسانی:",
            "Swing low:": "کف نوسانی:",
            "Liquidity sweep:": "جمع‌آوری نقدینگی:",
            "Equal highs:": "سقف‌های برابر:",
            "Equal lows:": "کف‌های برابر:",
            "Fair Value Gap:": "گپ ارزش منصفانه:",
            "FVG size:": "اندازه FVG:",

            "Buy-side levels:": "سطوح نقدینگی سمت خرید:",
            "Sell-side levels:": "سطوح نقدینگی سمت فروش:",
            "Buy-side sweep:": "جمع‌آوری نقدینگی سمت خرید:",
            "Sell-side sweep:": "جمع‌آوری نقدینگی سمت فروش:",
            "Volume expansion:": "افزایش حجم:",

            "Bullish order blocks:": "اوردربلاک‌های صعودی:",
            "Bearish order blocks:": "اوردربلاک‌های نزولی:",
            "Nearest demand:": "نزدیک‌ترین محدوده تقاضا:",
            "Nearest supply:": "نزدیک‌ترین محدوده عرضه:",

            "Overall trend:": "روند کلی:",
            "Alignment:": "هم‌سویی:",
            "Bullish timeframes:": "تایم‌فریم‌های صعودی:",
            "Bearish timeframes:": "تایم‌فریم‌های نزولی:",
            "Neutral timeframes:": "تایم‌فریم‌های خنثی:",
            "Valid timeframes:": "تایم‌فریم‌های معتبر:",

            "Decision:": "تصمیم:",
            "Analytical direction:": "جهت تحلیلی:",
            "Confirmed paper direction:": "جهت تأییدشده آزمایشی:",
            "Score difference:": "اختلاف امتیاز:",
            "Confirmation score:": "امتیاز تأیید:",
            "Missing decision indicators:": "اندیکاتورهای موردنیاز ناموجود:",

            "Recorded signals:": "تعداد سیگنال‌های ثبت‌شده:",
            "Open records:": "معاملات باز:",
            "Closed records:": "معاملات بسته:",
            "Input validation:": "اعتبارسنجی ورودی:",
            "Decision readiness:": "آمادگی تصمیم‌گیری:",
            "Data age:": "سن داده:",

            "Direction:": "جهت:",
            "Entry:": "نقطه ورود:",
            "Stop Loss:": "حد ضرر:",
            "Risk Amount (paper):": "مقدار ریسک آزمایشی:",
            "Risk Percentage:": "درصد ریسک:",
            "Paper signal recorded:": "سیگنال آزمایشی ثبت شد:",
            "Signal ID:": "شناسه سیگنال:",
            "Event:": "رویداد:",
            "Level:": "سطح:",
            "Reason:": "دلیل:",
            "Low:": "کف:",
            "High:": "سقف:",
            "Score:": "امتیاز:",

            "EMA20:": "EMA20:",
            "EMA50:": "EMA50:",
            "EMA100:": "EMA100:",
            "EMA200:": "EMA200:",
            "ADX14:": "ADX14:",
            "+DI:": "+DI:",
            "-DI:": "-DI:",
            "RSI14:": "RSI14:",
            "MACD Histogram:": "هیستوگرام MACD:",
            "Stochastic K:": "استوکاستیک K:",
            "Stochastic D:": "استوکاستیک D:",
            "CCI20:": "CCI20:",
            "ROC10:": "ROC10:",
            "ATR14:": "ATR14:",
            "VWAP:": "VWAP:",
            "OBV:": "OBV:",
            "BB Upper:": "باند بالایی بولینگر:",
            "BB Middle:": "باند میانی بولینگر:",
            "BB Lower:": "باند پایینی بولینگر:",

            "TP1:": "هدف اول:",
            "TP2:": "هدف دوم:",
            "TP3:": "هدف سوم:",
            "UTC:": "زمان UTC:",
        }

        for english in sorted(labels, key=len, reverse=True):
            message = message.replace(english, labels[english])

        # Translate common words in dynamic reason strings.
        reason_words = {
            "Bullish": "صعودی",
            "Bearish": "نزولی",
            "Neutral": "خنثی",
            "Ranging": "رنج",
            "Strong": "قوی",
            "Weak": "ضعیف",
            "Above": "بالاتر از",
            "Below": "پایین‌تر از",
            "Detected": "شناسایی شد",
            "Unavailable": "ناموجود",
        }

        for english in sorted(reason_words, key=len, reverse=True):

            message = re.sub(
                r"(?<![A-Za-z])"
                + re.escape(english)
                + r"(?![A-Za-z])",
                reason_words[english],
                message,
                flags=re.IGNORECASE
            )

        return message

    @staticmethod
    def valid_number(value):

        if isinstance(value, bool) or value is None:
            return False

        try:
            return math.isfinite(float(value))
        except (TypeError, ValueError, OverflowError):
            return False

    @staticmethod
    def format_number(value, decimals=4):

        try:
            number = float(value)

            if not math.isfinite(number):
                return "ناموجود"

            return f"{number:,.{decimals}f}"

        except (TypeError, ValueError, OverflowError):
            return "ناموجود"

    @staticmethod
    def get_reasons(data):

        if not isinstance(data, dict):
            return []

        reasons = data.get("reasons", [])

        if not isinstance(reasons, list):
            return []

        return [str(item) for item in reasons[:10]]

    @staticmethod
    def safe_analyze(engine, candles, name):

        try:
            result = engine.analyze(candles)

            if not isinstance(result, dict):
                raise ValueError("Invalid analysis result")

            if result.get("status") == "ERROR":
                raise ValueError("Analysis returned ERROR")

            return result

        except Exception:

            logger.exception("%s analysis failed", name)

            return {
                "status": "ERROR",
                "reasons": ["Analysis unavailable"]
            }

    def normalize_candles(self, candles):

        if isinstance(candles, pd.DataFrame):
            frame = candles.copy()

        elif isinstance(candles, (list, tuple)):

            if not candles:
                raise ValueError("Empty candle collection")

            if isinstance(candles[0], dict):
                frame = pd.DataFrame(candles)
            else:
                frame = pd.DataFrame(
                    candles,
                    columns=[
                        "timestamp", "open", "high",
                        "low", "close", "volume"
                    ]
                )

        else:
            raise ValueError("Invalid candle collection type")

        frame.columns = [
            str(column).strip().lower()
            for column in frame.columns
        ]

        missing = [
            column for column in self.REQUIRED_OHLCV
            if column not in frame.columns
        ]

        if missing:
            raise ValueError(
                "Missing OHLCV columns: " + ", ".join(missing)
            )

        if len(frame) < 250:
            raise ValueError("Insufficient candle history")

        for column in self.REQUIRED_OHLCV:
            frame[column] = pd.to_numeric(
                frame[column], errors="coerce"
            )

        if frame[self.REQUIRED_OHLCV].isnull().any().any():
            raise ValueError("Candle data contains missing values")

        if not all(
            math.isfinite(float(value))
            for value in frame[
                self.REQUIRED_OHLCV
            ].to_numpy().flatten()
        ):
            raise ValueError("Invalid candle numbers")

        if (frame["close"] <= 0).any():
            raise ValueError("Invalid close prices")

        if (frame["open"] <= 0).any():
            raise ValueError("Invalid open prices")

        if (frame["low"] <= 0).any():
            raise ValueError("Invalid low prices")

        if (frame["high"] < frame["low"]).any():
            raise ValueError("Invalid high/low relationship")

        if (
            (frame["high"] < frame["open"]).any()
            or (frame["high"] < frame["close"]).any()
        ):
            raise ValueError("Invalid candle high")

        if (
            (frame["low"] > frame["open"]).any()
            or (frame["low"] > frame["close"]).any()
        ):
            raise ValueError("Invalid candle low")

        if (frame["volume"] < 0).any():
            raise ValueError("Invalid volume")

        return frame.reset_index(drop=True)

    def format_blocks(self, blocks):

        if not isinstance(blocks, list) or not blocks:
            return ["محدوده کاندیدایی موجود نیست."]

        lines = []

        for index, block in enumerate(blocks[-3:], 1):

            if not isinstance(block, dict):
                continue

            lines.append(
                f"{index}. کف: "
                f"{self.format_number(block.get('low'))} | "
                f"سقف: "
                f"{self.format_number(block.get('high'))}"
            )

        return lines or ["محدوده کاندیدایی معتبری موجود نیست."]

    @staticmethod
    def get_market_direction(structure, mtf):

        trend = str(
            structure.get("trend", "UNKNOWN")
        ).upper()

        alignment = str(
            mtf.get("alignment", "UNKNOWN")
        ).upper()

        if trend == "BEARISH" and "BEARISH" in alignment:
            return "BEARISH"

        if trend == "BULLISH" and "BULLISH" in alignment:
            return "BULLISH"

        if trend == "RANGING":
            return "RANGING"

        return "MIXED"

    @staticmethod
    def get_trend_strength(adx):

        try:
            adx = float(adx)

            if not math.isfinite(adx):
                return "UNAVAILABLE"

        except (TypeError, ValueError, OverflowError):
            return "UNAVAILABLE"

        if adx < 15:
            return "WEAK"

        if adx < 25:
            return "MODERATE"

        return "STRONG"

    def get_existing_open_signal(self, market):

        records = self.performance.open_signals()

        for record in records:

            if (
                isinstance(record, dict)
                and record.get("market") == market
            ):
                return record

        return None

    def evaluate_market_performance(self, market, candles):

        try:

            events = self.performance.evaluate_open_signals(
                market=market,
                candles=candles,
                interval_ms=self.PAPER_INTERVAL_MS
            )

            if not isinstance(events, list):
                return

            for event in events:

                if not isinstance(event, dict):
                    continue

                event_name = str(
                    event.get("event", "UNKNOWN")
                )

                signal_id = event.get("id", "N/A")
                level = event.get("level", "N/A")
                reason = event.get("reason", "")

                message = [
                    "💎 فندق آلتیمیت AI پرو",
                    "",
                    "📚 به‌روزرسانی عملکرد آزمایشی",
                    f"بازار: {market}",
                    f"شناسه سیگنال: {signal_id}",
                    f"رویداد: {event_name}",
                    f"سطح: {level}",
                ]

                if reason:
                    message.append(f"دلیل: {reason}")

                message.extend([
                    "",
                    "فقط شبیه‌سازی؛ هیچ سفارش واقعی ثبت نمی‌شود."
                ])

                self.telegram.send_message(
                    self.localize_report("\n".join(message))
                )

        except Exception:

            logger.exception(
                "%s paper performance evaluation failed",
                market
            )

    def analyze_market(
        self,
        market,
        candles,
        age_minutes,
        timeframe_data=None
    ):

        candles = self.normalize_candles(candles)

        if not self.valid_number(age_minutes):
            raise ValueError("Invalid market data age")

        age_minutes = float(age_minutes)

        if age_minutes < 0:
            raise ValueError("Negative market data age")

        if age_minutes > self.MAX_DATA_AGE_MINUTES:
            raise ValueError("Market data is too old")

        values = TechnicalIndicators.calculate(candles)

        if not isinstance(values, dict):
            raise ValueError("Invalid indicator calculation")

        strategy = self.strategy_engine.analyze(
            values, candles
        )

        if not isinstance(strategy, dict):
            raise ValueError("Invalid strategy result")

        valid_data, validation_errors = (
            self.validator.validate_with_reasons(
                market, values, strategy
            )
        )

        if not valid_data:

            error_lines = [
                f"• {error}"
                for error in validation_errors[:10]
            ]

            if not error_lines:
                error_lines = [
                    "خطای اعتبارسنجی نامشخص"
                ]

            return self.localize_report("\n".join([
                "💎 فندق آلتیمیت AI پرو",
                "",
                f"📊 بازار: {market}",
                "❌ اعتبارسنجی ورودی: ناموفق",
                "",
                "🔍 خطاهای اعتبارسنجی:",
                *error_lines,
                "",
                "تحلیل به دلیل خطای اعتبارسنجی متوقف شد.",
                "هیچ سیگنال آزمایشی ثبت نشد.",
                "",
                "صرفاً تحلیل آموزشی و آزمایشی"
            ]))

        analysis = self.signal_engine.analyze(
            values, strategy
        )

        if not isinstance(analysis, dict):
            raise ValueError("Invalid signal engine result")

        structure = self.safe_analyze(
            self.market_intelligence,
            candles,
            "Market Intelligence"
        )

        liquidity = self.safe_analyze(
            self.liquidity_engine,
            candles,
            "Liquidity Engine"
        )

        order_blocks = self.safe_analyze(
            self.order_block_engine,
            candles,
            "Order Block Engine"
        )

        if not isinstance(timeframe_data, dict):
            timeframe_data = {}

        try:

            mtf = self.multi_timeframe.analyze(
                timeframe_data
            )

            if not isinstance(mtf, dict):
                raise ValueError("Invalid MTF result")

            if mtf.get("status") == "ERROR":
                raise ValueError("MTF returned ERROR")

        except Exception:

            logger.exception("MTF analysis failed")

            mtf = {
                "status": "ERROR",
                "alignment": "UNAVAILABLE",
                "overall_trend": "UNAVAILABLE",
                "timeframes": {},
                "bullish_timeframes": 0,
                "bearish_timeframes": 0,
                "neutral_timeframes": 0,
                "valid_timeframes": 0
            }

        valid_timeframes = mtf.get("valid_timeframes", 0)

        if (
            isinstance(valid_timeframes, bool)
            or not isinstance(valid_timeframes, int)
        ):
            valid_timeframes = 0

        analysis_components_ok = (
            structure.get("status") == "OK"
            and liquidity.get("status") == "OK"
            and order_blocks.get("status") == "OK"
            and mtf.get("status") in ("OK", "PARTIAL")
            and valid_timeframes >= 1
        )

        decision_indicators = {
            "price": values.get("price"),
            "adx": values.get("adx"),
            "ema20": values.get("ema20"),
            "ema50": values.get("ema50"),
            "ema100": values.get("ema100"),
            "ema200": values.get("ema200"),
            "rsi": values.get("rsi"),
            "macd_histogram": values.get(
                "macd_histogram",
                values.get("macd_hist")
            ),
            "atr": values.get("atr"),
            "plus_di": values.get(
                "plus_di", values.get("plusDI")
            ),
            "minus_di": values.get(
                "minus_di", values.get("minusDI")
            )
        }

        required_fields = (
            "price", "adx", "ema20", "ema50",
            "ema200", "rsi", "macd_histogram",
            "atr", "plus_di", "minus_di"
        )

        missing_fields = [
            key for key in required_fields
            if not self.valid_number(
                decision_indicators.get(key)
            )
        ]

        if missing_fields:
            logger.warning(
                "%s missing decision indicators: %s",
                market, ", ".join(missing_fields)
            )

        decision_structure = dict(structure)

        decision_structure["market_trend"] = structure.get(
            "trend", "UNKNOWN"
        )

        try:

            decision = self.decision_engine.analyze(
                indicators=decision_indicators,
                strategy=strategy,
                market_structure=decision_structure,
                liquidity=liquidity,
                order_blocks=order_blocks,
                multi_timeframe=mtf
            )

            if not isinstance(decision, dict):
                raise ValueError("Invalid decision result")

        except Exception:

            logger.exception("Decision engine failed")

            decision = {
                "decision": "WAIT",
                "direction": "NONE",
                "analytical_direction": "NONE",
                "long_score": 0,
                "short_score": 0,
                "score_difference": 0,
                "confidence": 0,
                "reasons": ["Decision engine unavailable"],
                "status": "ERROR"
            }

        decision_direction = str(
            decision.get("direction", "NONE")
        ).upper()

        analytical_direction = str(
            decision.get("analytical_direction", "NONE")
        ).upper()

        if analytical_direction not in ("LONG", "SHORT"):
            analytical_direction = "NONE"

        signal_direction = str(
            analysis.get("signal", "WAIT")
        ).upper()

        final_direction = "NONE"

        if (
            decision_direction in ("LONG", "SHORT")
            and signal_direction == decision_direction
            and not missing_fields
            and analysis_components_ok
            and decision.get("status") != "ERROR"
        ):
            final_direction = decision_direction

        else:
            logger.info(
                "%s remains WAIT: decision=%s signal=%s components_ok=%s",
                market,
                decision_direction,
                signal_direction,
                analysis_components_ok
            )

        trend_strength = self.get_trend_strength(
            values.get("adx")
        )

        market_direction = self.get_market_direction(
            structure, mtf
        )

        def metric(key, decimals=4):
            return self.format_number(
                values.get(key), decimals
            )

        report = [
            "💎 فندق آلتیمیت AI پرو",
            "",
            f"📊 بازار: {market}",
            f"💰 قیمت: {metric('price')}",
            "",
            "📈 تحلیل روند",
            f"EMA20: {metric('ema20')}",
            f"EMA50: {metric('ema50')}",
            f"EMA100: {metric('ema100')}",
            f"EMA200: {metric('ema200')}",
            f"ADX14: {metric('adx', 2)}",
            f"+DI: {metric('plus_di', 2)}",
            f"-DI: {metric('minus_di', 2)}",
            f"جهت بازار: {market_direction}",
            f"قدرت روند: {trend_strength}",
            "",
            "⚡ تحلیل مومنتوم",
            f"RSI14: {metric('rsi', 2)}",
            f"هیستوگرام MACD: {metric('macd_hist', 5)}",
            f"استوکاستیک K: {metric('stoch_k', 2)}",
            f"استوکاستیک D: {metric('stoch_d', 2)}",
            f"CCI20: {metric('cci', 2)}",
            f"ROC10: {metric('roc', 2)}%",
            "",
            "📊 نوسان و حجم",
            f"ATR14: {metric('atr')}",
            f"VWAP: {metric('vwap')}",
            f"OBV: {metric('obv', 2)}",
            f"باند بالایی بولینگر: {metric('bb_upper')}",
            f"باند میانی بولینگر: {metric('bb_middle')}",
            f"باند پایینی بولینگر: {metric('bb_lower')}",
            "",
            "🧠 موتور استراتژی",
            f"نتیجه استراتژی: {strategy.get('signal', 'WAIT')}",
            f"وضعیت تحلیل: {analysis.get('status', 'Unavailable')}",
            f"جهت موتور سیگنال: {signal_direction}",
            f"امتیاز خرید: {strategy.get('long_score', 0)}",
            f"امتیاز فروش: {strategy.get('short_score', 0)}",
            f"تعداد آرای خرید: {strategy.get('long_votes', 0)}",
            f"تعداد آرای فروش: {strategy.get('short_votes', 0)}",
            "",
            "🔍 جزئیات استراتژی"
        ]

        strategies = strategy.get("strategies", [])

        if isinstance(strategies, list):

            for item in strategies:

                if not isinstance(item, dict):
                    continue

                report.append(
                    f"{item.get('name', 'Strategy')}: "
                    f"{item.get('direction', 'N/A')} "
                    f"(امتیاز: {item.get('score', 0)})"
                )

                for reason in self.get_reasons(item):
                    report.append(f"  • {reason}")

        structure_event = structure.get(
            "structure_event",
            structure.get("event", "NONE")
        )

        report.extend([
            "",
            "🏛 هوش ساختار بازار",
            f"وضعیت: {structure.get('status', 'Unavailable')}",
            f"روند بازار: {structure.get('trend', 'UNKNOWN')}",
            f"ساختار: {structure.get('structure', 'UNKNOWN')}",
            f"رویداد ساختاری: {structure_event}",
            f"سقف نوسانی: {self.format_number(structure.get('swing_high'))}",
            f"کف نوسانی: {self.format_number(structure.get('swing_low'))}",
            f"جمع‌آوری نقدینگی: {structure.get('liquidity_sweep', 'NONE')}",
            f"سقف‌های برابر: {structure.get('equal_highs', False)}",
            f"کف‌های برابر: {structure.get('equal_lows', False)}",
            f"Fair Value Gap: {structure.get('fvg', 'NONE')}",
            f"اندازه FVG: {self.format_number(structure.get('fvg_size'))}",
            "",
            "مشاهدات ساختار بازار:"
        ])

        report.extend(
            f"• {reason}"
            for reason in self.get_reasons(structure)
        )

        buy_levels = liquidity.get(
            "buy_side_liquidity", []
        )

        sell_levels = liquidity.get(
            "sell_side_liquidity", []
        )

        if not isinstance(buy_levels, (list, tuple)):
            buy_levels = []

        if not isinstance(sell_levels, (list, tuple)):
            sell_levels = []

        report.extend([
            "",
            "💧 موتور نقدینگی",
            f"وضعیت: {liquidity.get('status', 'Unavailable')}",
            f"سطوح نقدینگی سمت خرید: {buy_levels}",
            f"سطوح نقدینگی سمت فروش: {sell_levels}",
            f"سقف‌های برابر: {liquidity.get('equal_highs', False)}",
            f"کف‌های برابر: {liquidity.get('equal_lows', False)}",
            f"جمع‌آوری نقدینگی سمت خرید: {liquidity.get('buy_side_sweep', False)}",
            f"جمع‌آوری نقدینگی سمت فروش: {liquidity.get('sell_side_sweep', False)}",
            f"جمع‌آوری نقدینگی: {liquidity.get('liquidity_sweep', 'NONE')}",
            f"افزایش حجم: {liquidity.get('volume_expansion', False)}",
            "",
            "مشاهدات نقدینگی:"
        ])

        report.extend(
            f"• {reason}"
            for reason in self.get_reasons(liquidity)
        )

        report.extend([
            "",
            "📦 موتور اوردربلاک",
            f"وضعیت: {order_blocks.get('status', 'Unavailable')}",
            "اوردربلاک‌های صعودی:"
        ])

        report.extend(
            self.format_blocks(
                order_blocks.get("bullish_order_blocks", [])
            )
        )

        report.append("اوردربلاک‌های نزولی:")

        report.extend(
            self.format_blocks(
                order_blocks.get("bearish_order_blocks", [])
            )
        )

        demand = order_blocks.get("nearest_demand")
        supply = order_blocks.get("nearest_supply")

        report.extend([
            "",
            "نزدیک‌ترین محدوده تقاضا: " + (
                f"{self.format_number(demand.get('low'))} - "
                f"{self.format_number(demand.get('high'))}"
                if isinstance(demand, dict)
                else "ناموجود"
            ),
            "نزدیک‌ترین محدوده عرضه: " + (
                f"{self.format_number(supply.get('low'))} - "
                f"{self.format_number(supply.get('high'))}"
                if isinstance(supply, dict)
                else "ناموجود"
            ),
            "",
            "مشاهدات اوردربلاک:"
        ])

        report.extend(
            f"• {reason}"
            for reason in self.get_reasons(order_blocks)
        )

        report.extend([
            "",
            "🕒 تحلیل چندتایم‌فریمی",
            f"روند کلی: {mtf.get('overall_trend', 'UNAVAILABLE')}",
            f"هم‌سویی: {mtf.get('alignment', 'UNAVAILABLE')}",
            f"تایم‌فریم‌های صعودی: {mtf.get('bullish_timeframes', 0)}",
            f"تایم‌فریم‌های نزولی: {mtf.get('bearish_timeframes', 0)}",
            f"تایم‌فریم‌های خنثی: {mtf.get('neutral_timeframes', 0)}",
            f"تایم‌فریم‌های معتبر: {mtf.get('valid_timeframes', 0)}"
        ])

        timeframe_results = mtf.get("timeframes", {})

        if isinstance(timeframe_results, dict):

            for timeframe, result in timeframe_results.items():

                if isinstance(result, dict):
                    report.append(
                        f"{timeframe}: "
                        f"{result.get('trend', 'UNKNOWN')}"
                    )

        if not timeframe_data:
            report.append(
                "⚠️ اطلاعات مستقل تایم‌فریم‌ها در دسترس نیست."
            )

        report.extend([
            "",
            "🤖 موتور تصمیم‌گیری هوشمند",
            f"تصمیم: {decision.get('decision', 'WAIT')}",
            f"جهت تحلیلی: {analytical_direction}",
            f"جهت تأییدشده آزمایشی: {final_direction}",
            f"امتیاز خرید: {decision.get('long_score', 0)}",
            f"امتیاز فروش: {decision.get('short_score', 0)}",
            f"اختلاف امتیاز: {decision.get('score_difference', 0)}",
            f"امتیاز تأیید: {decision.get('confidence', 0)}",
            "",
            "دلایل تصمیم‌گیری:"
        ])

        report.extend(
            f"• {reason}"
            for reason in self.get_reasons(decision)
        )

        if missing_fields:
            report.extend([
                "",
                "اندیکاتورهای موردنیاز ناموجود: "
                + ", ".join(missing_fields)
            ])

        if not analysis_components_ok:
            report.extend([
                "",
                "⚠️ اعتبارسنجی اجزای تحلیل ناموفق بود.",
                "تأیید سیگنال مسدود شد."
            ])

        if final_direction in ("LONG", "SHORT"):

            try:

                price = values.get("price")
                atr = values.get("atr")

                if (
                    not self.valid_number(price)
                    or not self.valid_number(atr)
                    or float(price) <= 0
                    or float(atr) <= 0
                ):
                    raise ValueError("Invalid price or ATR")

                existing = self.get_existing_open_signal(market)

                if existing:

                    report.extend([
                        "",
                        "⏸ سیگنال آزمایشی ثبت نشد",
                        "یک معامله آزمایشی باز برای این بازار وجود دارد.",
                        f"شناسه رکورد قبلی: {existing.get('id')}",
                        f"جهت رکورد قبلی: {existing.get('direction')}",
                        "از ثبت رکورد تکراری جلوگیری شد."
                    ])

                else:

                    risk = self.risk_engine.calculate(
                        direction=final_direction,
                        entry=price,
                        atr=atr,
                        account_balance=self.paper_balance
                    )

                    if not isinstance(risk, dict):
                        raise ValueError("Invalid paper risk result")

                    required_keys = (
                        "entry",
                        "stop_loss",
                        "take_profits",
                        "risk_amount",
                        "risk_percent"
                    )

                    if any(key not in risk for key in required_keys):
                        raise ValueError("Incomplete paper risk result")

                    take_profits = risk["take_profits"]

                    if (
                        not isinstance(take_profits, (list, tuple))
                        or len(take_profits) != 3
                    ):
                        raise ValueError("Exactly three targets required")

                    record = {
                        "market": market,
                        "signal": final_direction,
                        "strategy": "AI_DECISION_ENGINE",
                        "entry": risk["entry"],
                        "stop_loss": risk["stop_loss"],
                        "take_profits": take_profits,
                        "risk": risk,
                        "quality_score": decision.get("confidence", 0),
                        "timeframe": "5m"
                    }

                    signal_id = self.performance.register_signal(record)

                    report.extend([
                        "",
                        "🎯 سطوح سیگنال آزمایشی",
                        f"جهت: {final_direction}",
                        f"نقطه ورود: {self.format_number(risk['entry'])}",
                        f"حد ضرر: {self.format_number(risk['stop_loss'])}",
                        f"هدف اول: {self.format_number(take_profits[0])}",
                        f"هدف دوم: {self.format_number(take_profits[1])}",
                        f"هدف سوم: {self.format_number(take_profits[2])}",
                        f"مقدار ریسک آزمایشی: {risk['risk_amount']}",
                        f"درصد ریسک: {risk['risk_percent']}%",
                        f"سیگنال آزمایشی ثبت شد: #{signal_id}",
                        "هیچ سفارش واقعی ثبت نشده است."
                    ])

            except Exception:

                logger.exception("Paper signal creation failed")

                report.extend([
                    "",
                    "⚠️ سیگنال آزمایشی ثبت نشد.",
                    "محاسبه ریسک یا ثبت سیگنال ناموفق بود."
                ])

        else:

            report.extend([
                "",
                "⏸ جهت تأییدشده‌ای وجود ندارد",
                "در انتظار هم‌سویی و تأیید قوی‌تر.",
                "هیچ سیگنال آزمایشی ثبت نشد."
            ])

        try:

            stats = self.performance.statistics()

            total_signals = stats.get("total_signals", 0)
            open_signals = stats.get("open_signals", 0)
            closed_signals = stats.get("closed_signals", 0)

        except Exception:

            logger.exception("Performance statistics failed")

            total_signals = "ناموجود"
            open_signals = "ناموجود"
            closed_signals = "ناموجود"

        report.extend([
            "",
            "📚 عملکرد معاملات آزمایشی",
            f"تعداد سیگنال‌های ثبت‌شده: {total_signals}",
            f"معاملات باز: {open_signals}",
            f"معاملات بسته: {closed_signals}",
            "",
            "اعتبارسنجی ورودی: موفق",
            f"آمادگی تصمیم‌گیری: {'مسدود' if missing_fields or not analysis_components_ok else 'اندیکاتورها در دسترس‌اند'}",
            f"سن داده: {self.format_number(age_minutes, 1)} دقیقه",
            f"زمان UTC: {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M')}",
            "",
            "صرفاً تحلیل آموزشی و آزمایشی",
            "هیچ سفارش واقعی ثبت نمی‌شود؛ معامله زنده غیرفعال است.",
            "امتیاز تأیید، احتمال موفقیت نیست.",
            "اندیکاتورها تضمین‌کننده نتیجه نیستند."
        ])

        if market == "XAU/USD":
            report.extend([
                "",
                "حجم طلای نمایش‌داده‌شده ممکن است حجم تیک باشد،",
                "و لزوماً حجم معاملات یک صرافی متمرکز نیست."
            ])

        return self.localize_report("\n".join(report))

    def run(self):

        try:
            self.telegram.send_status(
                "💎 فندق آلتیمیت AI پرو\n"
                "تحلیل آموزشی آغاز شد.\n"
                "فقط شبیه‌سازی؛ بدون معامله واقعی."
            )
        except Exception:
            logger.exception("Telegram start status failed")

        try:
            markets = fetch_market_data()
        except Exception:
            logger.exception("Market data collection failed")
            self.telegram.send_message(
                "دریافت اطلاعات بازار ناموفق بود."
            )
            return

        if not isinstance(markets, dict):
            self.telegram.send_message(
                "پاسخ اطلاعات بازار نامعتبر است."
            )
            return

        for market in self.markets:

            item = markets.get(market)

            if (
                not isinstance(item, dict)
                or item.get("status") != "OK"
            ):
                self.telegram.send_message(
                    f"{market}\nاطلاعات بازار در دسترس نیست."
                )
                continue

            try:

                candles = item.get("candles")

                self.evaluate_market_performance(
                    market=market,
                    candles=candles
                )

                report = self.analyze_market(
                    market=market,
                    candles=candles,
                    age_minutes=item.get("age_minutes"),
                    timeframe_data=item.get("timeframes", {})
                )

                self.telegram.send_message(report)

            except Exception:

                logger.exception(
                    "%s analysis failed", market
                )

                self.telegram.send_message(
                    f"{market}\n"
                    "تحلیل ناموفق بود؛ گزارش اجرای گیت‌هاب را بررسی کنید."
                )

        try:
            self.telegram.send_status(
                "💎 فندق آلتیمیت AI پرو\n"
                "چرخه تحلیل تکمیل شد.\n"
                "فقط شبیه‌سازی؛ بدون معامله واقعی."
            )
        except Exception:
            logger.exception(
                "Telegram completion status failed"
            )


if __name__ == "__main__":
    UltimateAI().run()
