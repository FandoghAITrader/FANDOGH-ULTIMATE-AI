
import logging
import math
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


logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
)

logger = logging.getLogger("FANDOGH_ULTIMATE_AI")


class UltimateAI:
    """
    BTC/XAU 15-minute paper signal engine.

    Main decision timeframe: 15m
    Entry confirmation timeframe: 5m
    Higher context: 1h and 4h

    PAPER ONLY.
    No live orders are placed.
    """

    MARKETS = ("BTC/USD", "XAU/USD")

    MAIN_TIMEFRAME = "15m"
    ENTRY_TIMEFRAME = "5m"

    MAX_DATA_AGE_MINUTES = 20.0

    # Performance evaluation now follows 15m candles.
    PAPER_INTERVAL_MS = 900_000

    MIN_SIGNAL_SCORE = 70.0
    SIGNAL_COOLDOWN_MINUTES = 60

    MIN_VALID_TIMEFRAMES = 3
    MIN_STRUCTURE_VOTES = 2

    PAPER_BALANCE = 1000.0

    REQUIRED_OHLCV = (
        "open",
        "high",
        "low",
        "close",
        "volume",
    )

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

        self.decision_engine = DecisionEngine(
            minimum_strategy_votes=self.MIN_STRUCTURE_VOTES,
            minimum_timeframe_votes=self.MIN_VALID_TIMEFRAMES,
        )

        self.performance = PerformanceEngine(
            filename="performance.json"
        )

    @staticmethod
    def valid_number(value):

        if isinstance(value, bool) or value is None:
            return False

        try:
            return math.isfinite(float(value))

        except (
            TypeError,
            ValueError,
            OverflowError,
        ):
            return False

    @classmethod
    def normalize_candles(cls, candles):

        if isinstance(candles, pd.DataFrame):
            frame = candles.copy()

        elif isinstance(candles, (list, tuple)):
            frame = pd.DataFrame(candles)

        else:
            raise ValueError(
                "Invalid candle collection type"
            )

        frame.columns = [
            str(col).strip().lower()
            for col in frame.columns
        ]

        missing = [
            col
            for col in cls.REQUIRED_OHLCV
            if col not in frame.columns
        ]

        if missing:
            raise ValueError(
                "Missing OHLCV columns: "
                + ", ".join(missing)
            )

        if len(frame) < 250:
            raise ValueError(
                "Insufficient 15m candle history"
            )

        for col in cls.REQUIRED_OHLCV:

            frame[col] = pd.to_numeric(
                frame[col],
                errors="coerce",
            )

        if frame[
            list(cls.REQUIRED_OHLCV)
        ].isna().any().any():

            raise ValueError(
                "Candle data contains missing values"
            )

        numeric = frame[
            list(cls.REQUIRED_OHLCV)
        ].to_numpy(dtype=float)

        if not all(
            math.isfinite(float(x))
            for x in numeric.flatten()
        ):
            raise ValueError(
                "Invalid candle numbers"
            )

        if (
            frame[
                ["open", "high", "low", "close"]
            ] <= 0
        ).any().any():

            raise ValueError(
                "Invalid OHLC prices"
            )

        if (frame["volume"] < 0).any():
            raise ValueError(
                "Invalid negative volume"
            )

        if (
            (frame["high"] < frame["low"]).any()
            or (
                frame["high"]
                < frame[["open", "close"]].max(axis=1)
            ).any()
            or (
                frame["low"]
                > frame[["open", "close"]].min(axis=1)
            ).any()
        ):
            raise ValueError(
                "Invalid OHLC relationship"
            )

        if "time" in frame.columns:

            frame["time"] = pd.to_numeric(
                frame["time"],
                errors="coerce",
            )

            if frame["time"].isna().any():
                raise ValueError(
                    "Invalid candle timestamps"
                )

            frame = (
                frame.sort_values("time")
                .drop_duplicates("time")
            )

        return frame.reset_index(drop=True)

    @staticmethod
    def safe_analyze(engine, candles, name):

        try:

            result = engine.analyze(candles)

            if not isinstance(result, dict):
                raise ValueError(
                    "Invalid analysis result"
                )

            if result.get("status") in (
                "ERROR",
                "UNAVAILABLE",
            ):
                raise ValueError(
                    "Analysis component unavailable"
                )

            return result

        except Exception:

            logger.exception(
                "%s analysis failed",
                name,
            )

            return {
                "status": "ERROR",
                "reasons": [f"{name} failed"],
            }

    @staticmethod
    def parse_datetime(value):

        if not value:
            return None

        try:

            parsed = datetime.fromisoformat(
                str(value).replace("Z", "+00:00")
            )

            if parsed.tzinfo is None:
                parsed = parsed.replace(
                    tzinfo=timezone.utc
                )

            return parsed.astimezone(
                timezone.utc
            )

        except (
            TypeError,
            ValueError,
            OverflowError,
        ):
            return None

    def existing_active_signal(self, market):

        for record in self.performance.records:

            if (
                isinstance(record, dict)
                and record.get("market") == market
                and record.get("status") in (
                    "OPEN",
                    "REVIEW_REQUIRED",
                )
            ):
                return record

        return None

    def is_in_cooldown(self, market, candle_time):

        now = datetime.now(timezone.utc)

        cooldown_seconds = (
            self.SIGNAL_COOLDOWN_MINUTES * 60
        )

        candle_key = (
            str(candle_time)
            if candle_time is not None
            else None
        )

        for record in reversed(
            self.performance.records
        ):

            if (
                not isinstance(record, dict)
                or record.get("market") != market
            ):
                continue

            if (
                candle_key
                and str(
                    record.get("signal_candle_time")
                ) == candle_key
            ):
                return True

            created = self.parse_datetime(
                record.get("created_at")
            )

            if created is None:
                continue

            age = (
                now - created
            ).total_seconds()

            if -60 <= age < cooldown_seconds:
                return True

            if age >= cooldown_seconds:
                break

        return False

    def build_signal_reasons(
        self,
        direction,
        structure,
        mtf,
        score,
    ):

        aligned_key = (
            "bullish_timeframes"
            if direction == "LONG"
            else "bearish_timeframes"
        )

        aligned = mtf.get(aligned_key, 0)
        valid = mtf.get("valid_timeframes", 0)

        trend_text = (
            "صعودی"
            if direction == "LONG"
            else "نزولی"
        )

        return [
            f"روند ساختار بازار {trend_text} و هم‌جهت با سیگنال است.",
            "تحلیل اصلی بر اساس کندل بسته‌شده ۱۵ دقیقه انجام شده است.",
            "تایم‌فریم ۵ دقیقه جهت ورود را تأیید کرده است.",
            "روندهای ۱ و ۴ ساعته در فیلتر چندتایم‌فریمی بررسی شده‌اند.",
            "میانگین‌های متحرک، مومنتوم و شاخص‌های جهت‌دار بررسی شده‌اند.",
            f"تأیید تایم‌فریم‌ها: {aligned} از {valid} تایم‌فریم معتبر.",
            f"امتیاز کیفیت فنی: {score:.1f} از ۱۰۰؛ این امتیاز احتمال موفقیت نیست.",
        ]

    def analyze_market(self, market, item):
        """
        Analyze the closed 15m candle.
        Require explicit 5m and 15m directional confirmation.
        Return a validated signal or None.
        """

        candles = self.normalize_candles(
            item.get("candles")
        )

        age = item.get("age_minutes")

        if not self.valid_number(age):
            raise ValueError(
                "Invalid market data age"
            )

        age = float(age)

        if (
            age < 0
            or age > self.MAX_DATA_AGE_MINUTES
        ):
            raise ValueError(
                "Market data is stale or has invalid age"
            )

        # Main indicators and strategy are calculated
        # exclusively from the closed 15m candles.
        values = TechnicalIndicators.calculate(
            candles
        )

        strategy = self.strategy_engine.analyze(
            values,
            candles,
        )

        valid, errors = (
            self.validator.validate_with_reasons(
                market,
                values,
                strategy,
            )
        )

        if not valid:

            logger.warning(
                "%s rejected by input validation: %s",
                market,
                errors[:8],
            )

            return None

        strategy_analysis = (
            self.signal_engine.analyze(
                values,
                strategy,
            )
        )

        if not isinstance(
            strategy_analysis,
            dict,
        ):

            logger.warning(
                "%s signal engine returned invalid output",
                market,
            )

            return None

        direction = strategy_analysis.get(
            "signal"
        )

        if direction not in (
            "LONG",
            "SHORT",
        ):

            logger.info(
                "%s has no directional 15m setup",
                market,
            )

            return None

        structure = self.safe_analyze(
            self.market_intelligence,
            candles,
            "Market Intelligence",
        )

        liquidity = self.safe_analyze(
            self.liquidity_engine,
            candles,
            "Liquidity Engine",
        )

        order_blocks = self.safe_analyze(
            self.order_block_engine,
            candles,
            "Order Block Engine",
        )

        timeframe_data = item.get(
            "timeframes"
        )

        if not isinstance(
            timeframe_data,
            dict,
        ):
            timeframe_data = {}

        mtf = self.multi_timeframe.analyze(
            timeframe_data
        )

        valid_tf = mtf.get(
            "valid_timeframes",
            0,
        )

        if (
            isinstance(valid_tf, bool)
            or not isinstance(valid_tf, int)
        ):
            valid_tf = 0

        components_ok = (
            structure.get("status") == "OK"
            and liquidity.get("status") == "OK"
            and order_blocks.get("status") == "OK"
            and mtf.get("status") in (
                "OK",
                "PARTIAL",
            )
            and valid_tf >= self.MIN_VALID_TIMEFRAMES
        )

        if not components_ok:

            logger.info(
                "%s withheld: analysis components are not ready",
                market,
            )

            return None

        # Explicit confirmation of both the main 15m
        # timeframe and the 5m entry timeframe.
        timeframe_results = mtf.get(
            "timeframes",
            {},
        )

        if not isinstance(
            timeframe_results,
            dict,
        ):

            logger.info(
                "%s withheld: invalid timeframe results",
                market,
            )

            return None

        expected_trend = (
            "BULLISH"
            if direction == "LONG"
            else "BEARISH"
        )

        for required_tf in (
            "15m",
            "5m",
        ):

            tf_result = timeframe_results.get(
                required_tf
            )

            if not isinstance(
                tf_result,
                dict,
            ):

                logger.info(
                    "%s withheld: %s confirmation missing",
                    market,
                    required_tf,
                )

                return None

            tf_trend = str(
                tf_result.get("trend", "")
            ).upper()

            if tf_trend != expected_trend:

                logger.info(
                    "%s withheld: %s trend does not confirm %s",
                    market,
                    required_tf,
                    direction,
                )

                return None

        expected_structure = (
            "BULLISH"
            if direction == "LONG"
            else "BEARISH"
        )

        if (
            str(
                structure.get("trend", "")
            ).upper() != expected_structure
        ):

            logger.info(
                "%s withheld: market structure does not confirm %s",
                market,
                direction,
            )

            return None

        decision_indicators = {
            "price": values.get("price"),
            "adx": values.get("adx"),
            "ema20": values.get("ema20"),
            "ema50": values.get("ema50"),
            "ema100": values.get("ema100"),
            "ema200": values.get("ema200"),
            "rsi": values.get("rsi"),
            "macd_histogram": values.get("macd_hist"),
            "atr": values.get("atr"),
            "plus_di": values.get("plus_di"),
            "minus_di": values.get("minus_di"),
        }

        if any(
            not self.valid_number(value)
            for value in decision_indicators.values()
        ):

            logger.info(
                "%s withheld: required decision indicator missing",
                market,
            )

            return None

        decision_structure = dict(
            structure
        )

        decision_structure["market_trend"] = (
            structure.get("trend", "UNKNOWN")
        )

        decision = self.decision_engine.analyze(
            indicators=decision_indicators,
            strategy=strategy,
            market_structure=decision_structure,
            liquidity=liquidity,
            order_blocks=order_blocks,
            multi_timeframe=mtf,
        )

        if not isinstance(
            decision,
            dict,
        ):

            logger.warning(
                "%s decision engine returned invalid output",
                market,
            )

            return None

        final_direction = decision.get(
            "direction"
        )

        score = decision.get(
            "confidence"
        )

        if (
            final_direction not in (
                "LONG",
                "SHORT",
            )
            or final_direction != direction
            or decision.get("status") != "PAPER_SIGNAL_CANDIDATE"
            or not self.valid_number(score)
            or float(score) < self.MIN_SIGNAL_SCORE
        ):

            logger.info(
                "%s no signal: decision=%s status=%s score=%s reasons=%s",
                market,
                final_direction,
                decision.get("status"),
                score,
                decision.get("reasons", [])[:5],
            )

            return None

        candle_time = (
            candles["time"].iloc[-1]
            if "time" in candles.columns
            else None
        )

        if self.existing_active_signal(market):

            logger.info(
                "%s signal withheld: unresolved paper record exists",
                market,
            )

            return None

        if self.is_in_cooldown(
            market,
            candle_time,
        ):

            logger.info(
                "%s signal withheld: duplicate/cooldown protection",
                market,
            )

            return None

        price = values.get("price")
        atr = values.get("atr")

        if (
            not self.valid_number(price)
            or not self.valid_number(atr)
        ):

            logger.warning(
                "%s has invalid entry or ATR",
                market,
            )

            return None

        risk = self.risk_engine.calculate(
            direction=final_direction,
            entry=price,
            atr=atr,
            account_balance=self.PAPER_BALANCE,
        )

        if (
            not isinstance(risk, dict)
            or risk.get("direction") != final_direction
        ):

            logger.warning(
                "%s risk engine returned invalid direction",
                market,
            )

            return None

        take_profits = risk.get(
            "take_profits",
            [],
        )

        if (
            not isinstance(take_profits, (list, tuple))
            or len(take_profits) != 3
        ):

            logger.warning(
                "%s risk engine did not return exactly three targets",
                market,
            )

            return None

        return {
            "market": market,
            "signal": final_direction,
            "strategy": "AI_DECISION_ENGINE",
            "risk": risk,
            "quality_score": float(score),
            "reasons": self.build_signal_reasons(
                final_direction,
                structure,
                mtf,
                float(score),
            ),
            "timeframe": self.MAIN_TIMEFRAME,
            "signal_candle_time": candle_time,
        }

    def register_and_send(self, payload):
        """Persist the paper record before Telegram delivery."""

        record_data = {
            "market": payload["market"],
            "signal": payload["signal"],
            "strategy": payload["strategy"],
            "risk": payload["risk"],
            "quality_score": payload["quality_score"],
            "timeframe": payload["timeframe"],
        }

        signal_id = self.performance.register_signal(
            record_data
        )

        record = next(
            (
                r
                for r in self.performance.records
                if r.get("id") == signal_id
            ),
            None,
        )

        if record is None:
            raise RuntimeError(
                "Registered paper signal could not be located"
            )

        record["signal_candle_time"] = (
            str(payload["signal_candle_time"])
            if payload.get("signal_candle_time") is not None
            else None
        )

        record["notification_status"] = "PENDING"

        record["notification_reasons"] = list(
            payload.get("reasons", [])
        )

        self.performance.save()

        logger.info(
            "Paper signal #%s registered for %s",
            signal_id,
            payload["market"],
        )

        self.deliver_pending_notifications()

    def deliver_pending_notifications(self):
        """Retry queued Telegram notifications."""

        for record in list(
            self.performance.records
        ):

            if (
                not isinstance(record, dict)
                or record.get("notification_status") != "PENDING"
            ):
                continue

            risk = {
                "direction": record.get("direction"),
                "entry": record.get("entry"),
                "stop_loss": record.get("stop_loss"),
                "take_profits": record.get("take_profits"),
            }

            message = {
                "market": record.get("market"),
                "signal": record.get("direction"),
                "risk": risk,
                "quality_score": record.get("confidence"),
                "reasons": record.get(
                    "notification_reasons",
                    [],
                ),
            }

            try:

                delivered = self.telegram.send_signal(
                    message
                )

            except Exception:

                logger.exception(
                    "Telegram delivery raised an exception for signal #%s",
                    record.get("id"),
                )

                delivered = False

            if delivered:

                record["notification_status"] = "SENT"

                record["telegram_sent_at"] = (
                    datetime.now(
                        timezone.utc
                    ).isoformat()
                )

                self.performance.save()

                logger.info(
                    "Telegram signal #%s delivered",
                    record.get("id"),
                )

            else:

                logger.warning(
                    "Telegram signal #%s remains pending for retry",
                    record.get("id"),
                )

    def evaluate_market_performance(
        self,
        market,
        candles,
    ):

        try:

            events = (
                self.performance.evaluate_open_signals(
                    market=market,
                    candles=candles,
                    interval_ms=self.PAPER_INTERVAL_MS,
                )
            )

            for event in events:

                logger.info(
                    "Paper performance event for %s: %s",
                    market,
                    event,
                )

        except Exception:

            logger.exception(
                "%s paper performance evaluation failed",
                market,
            )

    def run(self):

        try:

            # Retry queued signals before new analysis.
            self.deliver_pending_notifications()

            try:

                market_results = fetch_market_data()

            except Exception:

                logger.exception(
                    "Market data collection failed"
                )

                return

            if not isinstance(
                market_results,
                dict,
            ):

                logger.error(
                    "Market data provider returned invalid response"
                )

                return

            for market in self.MARKETS:

                item = market_results.get(
                    market
                )

                if (
                    not isinstance(item, dict)
                    or item.get("status") != "OK"
                ):

                    logger.warning(
                        "%s data unavailable: %s",
                        market,
                        item.get(
                            "error",
                            "No valid market response",
                        )
                        if isinstance(item, dict)
                        else "No market response",
                    )

                    continue

                try:

                    candles = self.normalize_candles(
                        item.get("candles")
                    )

                    self.evaluate_market_performance(
                        market,
                        candles,
                    )

                    payload = self.analyze_market(
                        market,
                        {
                            **item,
                            "candles": candles,
                        },
                    )

                    if payload is not None:

                        self.register_and_send(
                            payload
                        )

                except Exception:

                    logger.exception(
                        "%s analysis cycle failed",
                        market,
                    )

        finally:

            try:

                self.performance.save()

            except Exception:

                logger.exception(
                    "Final paper-state save failed"
                )

            try:

                self.telegram.close()

            except Exception:

                logger.exception(
                    "Telegram session close failed"
                )


if __name__ == "__main__":

    UltimateAI().run()
