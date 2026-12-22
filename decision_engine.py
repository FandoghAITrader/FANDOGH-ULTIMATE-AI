
import math
import logging

logger = logging.getLogger("FANDOGH_DECISION_ENGINE")


class DecisionEngine:
    """
    Conservative multi-factor paper decision engine.
    Confirmation score is NOT probability of success.
    Educational analysis only. No live trading.
    """

    def __init__(
        self,
        minimum_adx=18.0,
        minimum_di_gap=3.0,
        minimum_strategy_votes=2,
        minimum_timeframe_votes=3,
        maximum_ema_distance_atr=1.5
    ):
        self.minimum_adx = float(minimum_adx)
        self.minimum_di_gap = float(minimum_di_gap)
        self.minimum_strategy_votes = int(minimum_strategy_votes)
        self.minimum_timeframe_votes = int(minimum_timeframe_votes)
        self.maximum_ema_distance_atr = float(
            maximum_ema_distance_atr
        )

    @staticmethod
    def number(data, key, default=None):
        if not isinstance(data, dict):
            return default

        value = data.get(key)

        if isinstance(value, bool) or value is None:
            return default

        try:
            result = float(value)
            return result if math.isfinite(result) else default
        except (TypeError, ValueError, OverflowError):
            return default

    @staticmethod
    def word(data, key, default="UNKNOWN"):
        if not isinstance(data, dict):
            return default

        value = data.get(key, default)

        if value is None:
            return default

        return str(value).strip().upper()

    @staticmethod
    def output(
        direction,
        score,
        long_score,
        short_score,
        reasons,
        status
    ):
        return {
            "decision": (
                "BULLISH BIAS" if direction == "LONG"
                else "BEARISH BIAS" if direction == "SHORT"
                else "WAIT"
            ),
            "direction": direction,
            "long_score": round(long_score, 2),
            "short_score": round(short_score, 2),
            "score_difference": round(
                abs(long_score - short_score), 2
            ),
            "confidence": round(score, 1),
            "confidence_type": "CONFIRMATION_SCORE_NOT_PROBABILITY",
            "reasons": reasons,
            "status": status,
            "educational_only": True
        }

    def analyze(
        self,
        indicators=None,
        strategy=None,
        market_structure=None,
        liquidity=None,
        order_blocks=None,
        multi_timeframe=None
    ):

        inputs = (
            indicators,
            strategy,
            market_structure,
            liquidity,
            order_blocks,
            multi_timeframe
        )

        if any(not isinstance(item, dict) for item in inputs):
            return self.output(
                "NONE", 0, 0, 0,
                ["Invalid analysis input"],
                "INVALID_DATA"
            )

        indicators = indicators or {}
        strategy = strategy or {}
        market_structure = market_structure or {}
        liquidity = liquidity or {}
        order_blocks = order_blocks or {}
        multi_timeframe = multi_timeframe or {}

        reasons = []

        # 1. Validate essential indicators

        price = self.number(indicators, "price")
        ema20 = self.number(indicators, "ema20")
        ema50 = self.number(indicators, "ema50")
        ema200 = self.number(indicators, "ema200")
        atr = self.number(indicators, "atr")
        adx = self.number(indicators, "adx")
        rsi = self.number(indicators, "rsi")
        macd = self.number(indicators, "macd_histogram")
        plus_di = self.number(indicators, "plus_di")
        minus_di = self.number(indicators, "minus_di")

        required = (
            price, ema20, ema50, ema200,
            atr, adx, rsi, macd, plus_di, minus_di
        )

        if any(value is None for value in required):
            return self.output(
                "NONE", 0, 0, 0,
                ["Required indicator data missing"],
                "INVALID_DATA"
            )

        if (
            price <= 0
            or ema20 <= 0
            or ema50 <= 0
            or ema200 <= 0
            or atr <= 0
            or not 0 <= adx <= 100
            or not 0 <= rsi <= 100
            or plus_di < 0
            or minus_di < 0
        ):
            return self.output(
                "NONE", 0, 0, 0,
                ["Indicator values outside valid range"],
                "INVALID_DATA"
            )

        # 2. Detect market regime

        if adx < 15:
            reasons.append(
                "RANGE: ADX indicates very weak trend"
            )
            return self.output(
                "NONE", 0, 0, 0,
                reasons + [
                    "Blocked: no trend-following signal in weak market"
                ],
                "RANGE_FILTER"
            )

        if adx < self.minimum_adx:
            return self.output(
                "NONE", 0, 0, 0,
                reasons + [
                    "Trend strength is below required threshold"
                ],
                "WEAK_TREND"
            )

        reasons.append("Trend strength passed")

        # 3. Strategy confirmation

        strategy_direction = self.word(
            strategy, "signal", "WAIT"
        )

        long_votes = self.number(strategy, "long_votes", 0)
        short_votes = self.number(strategy, "short_votes", 0)

        if (
            long_votes is None
            or short_votes is None
            or long_votes < 0
            or short_votes < 0
        ):
            return self.output(
                "NONE", 0, 0, 0,
                reasons + ["Invalid strategy vote data"],
                "INVALID_STRATEGY"
            )

        if strategy_direction not in ("LONG", "SHORT"):
            return self.output(
                "NONE", 0, 0, 0,
                reasons + [
                    "Blocked: strategy engine has no directional signal"
                ],
                "STRATEGY_NOT_CONFIRMED"
            )

        if strategy_direction == "LONG":

            if long_votes < self.minimum_strategy_votes:
                return self.output(
                    "NONE", 0, 0, 0,
                    reasons + [
                        "Blocked: insufficient bullish strategy votes"
                    ],
                    "INSUFFICIENT_STRATEGY_VOTES"
                )

            candidate = "LONG"

        else:

            if short_votes < self.minimum_strategy_votes:
                return self.output(
                    "NONE", 0, 0, 0,
                    reasons + [
                        "Blocked: insufficient bearish strategy votes"
                    ],
                    "INSUFFICIENT_STRATEGY_VOTES"
                )

            candidate = "SHORT"

        reasons.append("Strategy direction and votes confirmed")

        # 4. EMA trend confirmation

        bullish_ema = (
            price > ema200
            and ema20 > ema50
            and ema20 > ema200
        )

        bearish_ema = (
            price < ema200
            and ema20 < ema50
            and ema20 < ema200
        )

        if candidate == "LONG" and not bullish_ema:
            return self.output(
                "NONE", 0, 0, 0,
                reasons + ["Blocked: bullish EMA alignment missing"],
                "EMA_CONFLICT"
            )

        if candidate == "SHORT" and not bearish_ema:
            return self.output(
                "NONE", 0, 0, 0,
                reasons + ["Blocked: bearish EMA alignment missing"],
                "EMA_CONFLICT"
            )

        reasons.append("EMA trend alignment confirmed")

        # 5. Directional strength confirmation

        di_gap = plus_di - minus_di

        if candidate == "LONG" and di_gap < self.minimum_di_gap:
            return self.output(
                "NONE", 0, 0, 0,
                reasons + ["Blocked: bullish DI confirmation missing"],
                "DI_CONFLICT"
            )

        if candidate == "SHORT" and di_gap > -self.minimum_di_gap:
            return self.output(
                "NONE", 0, 0, 0,
                reasons + ["Blocked: bearish DI confirmation missing"],
                "DI_CONFLICT"
            )

        reasons.append("Directional DI confirmation passed")

        # 6. Momentum confirmation

        if candidate == "LONG":

            if rsi < 52 or macd <= 0:
                return self.output(
                    "NONE", 0, 0, 0,
                    reasons + [
                        "Blocked: bullish momentum not confirmed"
                    ],
                    "MOMENTUM_CONFLICT"
                )

            if rsi >= 70:
                return self.output(
                    "NONE", 0, 0, 0,
                    reasons + [
                        "Blocked: bullish momentum may be overextended"
                    ],
                    "MOMENTUM_OVEREXTENDED"
                )

        else:

            if rsi > 48 or macd >= 0:
                return self.output(
                    "NONE", 0, 0, 0,
                    reasons + [
                        "Blocked: bearish momentum not confirmed"
                    ],
                    "MOMENTUM_CONFLICT"
                )

            if rsi <= 30:
                return self.output(
                    "NONE", 0, 0, 0,
                    reasons + [
                        "Blocked: bearish momentum may be overextended"
                    ],
                    "MOMENTUM_OVEREXTENDED"
                )

        reasons.append("RSI and MACD momentum confirmed")

        # 7. Avoid chasing an extended move

        ema_distance = abs(price - ema20) / atr

        if ema_distance > self.maximum_ema_distance_atr:
            return self.output(
                "NONE", 0, 0, 0,
                reasons + [
                    "Blocked: price is too far from EMA20 relative to ATR"
                ],
                "LATE_ENTRY_FILTER"
            )

        reasons.append("Price distance from EMA20 is acceptable")

        # 8. Market structure confirmation

        structure_trend = self.word(
            market_structure, "trend"
        )

        structure_type = self.word(
            market_structure, "structure"
        )

        structure_event = self.word(
            market_structure, "structure_event", "NONE"
        )

        if structure_trend in (
            "UNKNOWN", "RANGING", "SIDEWAYS"
        ):
            return self.output(
                "NONE", 0, 0, 0,
                reasons + [
                    "Blocked: market trend is unknown or ranging"
                ],
                "RANGE_STRUCTURE"
            )

        if structure_type in (
            "UNKNOWN", "RANGING", "SIDEWAYS"
        ):
            return self.output(
                "NONE", 0, 0, 0,
                reasons + [
                    "Blocked: market structure is unknown or ranging"
                ],
                "RANGE_STRUCTURE"
            )

        if candidate == "LONG":

            if (
                "BEARISH" in structure_trend
                or "BEARISH" in structure_type
            ):
                return self.output(
                    "NONE", 0, 0, 0,
                    reasons + [
                        "Blocked: bearish structure conflict"
                    ],
                    "STRUCTURE_CONFLICT"
                )

            if not (
                "BULLISH" in structure_trend
                or "BULLISH" in structure_type
            ):
                return self.output(
                    "NONE", 0, 0, 0,
                    reasons + [
                        "Blocked: bullish structure not confirmed"
                    ],
                    "STRUCTURE_NOT_CONFIRMED"
                )

            if structure_event == "CHOCH_BEARISH":
                return self.output(
                    "NONE", 0, 0, 0,
                    reasons + [
                        "Blocked: bearish change of character"
                    ],
                    "STRUCTURE_CONFLICT"
                )

        else:

            if (
                "BULLISH" in structure_trend
                or "BULLISH" in structure_type
            ):
                return self.output(
                    "NONE", 0, 0, 0,
                    reasons + [
                        "Blocked: bullish structure conflict"
                    ],
                    "STRUCTURE_CONFLICT"
                )

            if not (
                "BEARISH" in structure_trend
                or "BEARISH" in structure_type
            ):
                return self.output(
                    "NONE", 0, 0, 0,
                    reasons + [
                        "Blocked: bearish structure not confirmed"
                    ],
                    "STRUCTURE_NOT_CONFIRMED"
                )

            if structure_event == "CHOCH_BULLISH":
                return self.output(
                    "NONE", 0, 0, 0,
                    reasons + [
                        "Blocked: bullish change of character"
                    ],
                    "STRUCTURE_CONFLICT"
                )

        reasons.append("Market structure agrees with direction")

        # 9. Multi-timeframe confirmation

        timeframe_results = multi_timeframe.get(
            "timeframes"
        )

        if not isinstance(timeframe_results, dict):
            return self.output(
                "NONE", 0, 0, 0,
                reasons + [
                    "Blocked: invalid timeframe structure"
                ],
                "INVALID_TIMEFRAMES"
            )

        bullish_tf = 0
        bearish_tf = 0
        neutral_tf = 0
        valid_tf = 0

        for timeframe in ("5m", "15m", "1h", "4h"):

            item = timeframe_results.get(timeframe)

            if not isinstance(item, dict):
                continue

            trend = self.word(item, "trend")

            if trend == "BULLISH":
                bullish_tf += 1
                valid_tf += 1

            elif trend == "BEARISH":
                bearish_tf += 1
                valid_tf += 1

            elif trend == "NEUTRAL":
                neutral_tf += 1
                valid_tf += 1

        if valid_tf < self.minimum_timeframe_votes:
            return self.output(
                "NONE", 0, 0, 0,
                reasons + [
                    "Blocked: insufficient valid timeframe data"
                ],
                "INSUFFICIENT_TIMEFRAMES"
            )

        if candidate == "LONG":

            if bullish_tf < self.minimum_timeframe_votes:
                return self.output(
                    "NONE", 0, 0, 0,
                    reasons + [
                        "Blocked: bullish timeframe agreement missing"
                    ],
                    "TIMEFRAME_CONFLICT"
                )

        else:

            if bearish_tf < self.minimum_timeframe_votes:
                return self.output(
                    "NONE", 0, 0, 0,
                    reasons + [
                        "Blocked: bearish timeframe agreement missing"
                    ],
                    "TIMEFRAME_CONFLICT"
                )

        reasons.append(
            f"MTF confirmed: bullish={bullish_tf}, "
            f"bearish={bearish_tf}, neutral={neutral_tf}"
        )

        # 10. Liquidity and order-block input validation
        # These modules are informational at this stage.
        # They do not independently create a directional signal.

        if not isinstance(liquidity, dict):
            return self.output(
                "NONE", 0, 0, 0,
                reasons + ["Invalid liquidity data"],
                "INVALID_LIQUIDITY"
            )

        if not isinstance(order_blocks, dict):
            return self.output(
                "NONE", 0, 0, 0,
                reasons + ["Invalid order block data"],
                "INVALID_ORDER_BLOCKS"
            )

        # 11. Final confirmation score
        # This is a checklist score, NOT a probability.

        checks_passed = 8
        confirmation_score = 100.0

        long_score = 0.0
        short_score = 0.0

        if candidate == "LONG":
            long_score = float(checks_passed)
        else:
            short_score = float(checks_passed)

        reasons.append(
            f"All {checks_passed} confirmation checks passed"
        )

        return self.output(
            candidate,
            confirmation_score,
            long_score,
            short_score,
            reasons,
            "PAPER_SIGNAL_CANDIDATE"
        )
