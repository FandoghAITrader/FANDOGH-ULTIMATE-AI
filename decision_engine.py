
import math
import logging

logger = logging.getLogger("FANDOGH_DECISION_ENGINE")


class DecisionEngine:
    """
    Conservative multi-factor paper decision engine.

    Strategy scores remain visible even when a confirmation
    filter blocks the candidate.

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
        confirmation_score,
        long_score,
        short_score,
        reasons,
        status
    ):
        long_score = round(float(long_score), 2)
        short_score = round(float(short_score), 2)

        return {
            "decision": (
                "BULLISH BIAS" if direction == "LONG"
                else "BEARISH BIAS" if direction == "SHORT"
                else "WAIT"
            ),
            "direction": direction,
            "long_score": long_score,
            "short_score": short_score,
            "strategy_long_score": long_score,
            "strategy_short_score": short_score,
            "score_difference": round(
                abs(long_score - short_score), 2
            ),
            "confidence": round(float(confirmation_score), 1),
            "confirmation_score": round(
                float(confirmation_score), 1
            ),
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

        # 2. Preserve original strategy scores.
        # These scores are analytical inputs, not probabilities.

        long_score = self.number(strategy, "long_score", 0)
        short_score = self.number(strategy, "short_score", 0)

        long_votes = self.number(strategy, "long_votes", 0)
        short_votes = self.number(strategy, "short_votes", 0)

        if any(
            value is None or value < 0
            for value in (
                long_score, short_score,
                long_votes, short_votes
            )
        ):
            return self.output(
                "NONE", 0, 0, 0,
                ["Invalid strategy score or vote data"],
                "INVALID_STRATEGY"
            )

        strategy_direction = self.word(
            strategy, "signal", "WAIT"
        )

        def blocked(reason, status):
            return self.output(
                "NONE",
                0,
                long_score,
                short_score,
                reasons + [reason],
                status
            )

        # 3. Detect market regime

        if adx < 15:
            reasons.append(
                "RANGE: ADX indicates very weak trend"
            )
            return blocked(
                "Blocked: no trend-following signal in weak market",
                "RANGE_FILTER"
            )

        if adx < self.minimum_adx:
            return blocked(
                "Trend strength is below required threshold",
                "WEAK_TREND"
            )

        reasons.append("Trend strength passed")

        # 4. Strategy confirmation

        if strategy_direction not in ("LONG", "SHORT"):
            return blocked(
                "Blocked: strategy engine has no directional signal",
                "STRATEGY_NOT_CONFIRMED"
            )

        if strategy_direction == "LONG":

            if long_votes < self.minimum_strategy_votes:
                return blocked(
                    "Blocked: insufficient bullish strategy votes",
                    "INSUFFICIENT_STRATEGY_VOTES"
                )

            candidate = "LONG"

        else:

            if short_votes < self.minimum_strategy_votes:
                return blocked(
                    "Blocked: insufficient bearish strategy votes",
                    "INSUFFICIENT_STRATEGY_VOTES"
                )

            candidate = "SHORT"

        reasons.append("Strategy direction and votes confirmed")

        # 5. EMA trend confirmation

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
            return blocked(
                "Blocked: bullish EMA alignment missing",
                "EMA_CONFLICT"
            )

        if candidate == "SHORT" and not bearish_ema:
            return blocked(
                "Blocked: bearish EMA alignment missing",
                "EMA_CONFLICT"
            )

        reasons.append("EMA trend alignment confirmed")

        # 6. Directional strength confirmation

        di_gap = plus_di - minus_di

        if candidate == "LONG" and di_gap < self.minimum_di_gap:
            return blocked(
                "Blocked: bullish DI confirmation missing",
                "DI_CONFLICT"
            )

        if candidate == "SHORT" and di_gap > -self.minimum_di_gap:
            return blocked(
                "Blocked: bearish DI confirmation missing",
                "DI_CONFLICT"
            )

        reasons.append("Directional DI confirmation passed")

        # 7. Momentum confirmation

        if candidate == "LONG":

            if rsi < 52 or macd <= 0:
                return blocked(
                    "Blocked: bullish momentum not confirmed",
                    "MOMENTUM_CONFLICT"
                )

            if rsi >= 70:
                return blocked(
                    "Blocked: bullish momentum may be overextended",
                    "MOMENTUM_OVEREXTENDED"
                )

        else:

            if rsi > 48 or macd >= 0:
                return blocked(
                    "Blocked: bearish momentum not confirmed",
                    "MOMENTUM_CONFLICT"
                )

            if rsi <= 30:
                return blocked(
                    "Blocked: bearish momentum may be overextended",
                    "MOMENTUM_OVEREXTENDED"
                )

        reasons.append("RSI and MACD momentum confirmed")

        # 8. Avoid chasing an extended move

        ema_distance = abs(price - ema20) / atr

        if ema_distance > self.maximum_ema_distance_atr:
            return blocked(
                "Blocked: price is too far from EMA20 relative to ATR",
                "LATE_ENTRY_FILTER"
            )

        reasons.append("Price distance from EMA20 is acceptable")

        # 9. Market structure confirmation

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
            return blocked(
                "Blocked: market trend is unknown or ranging",
                "RANGE_STRUCTURE"
            )

        if structure_type in (
            "UNKNOWN", "RANGING", "SIDEWAYS"
        ):
            return blocked(
                "Blocked: market structure is unknown or ranging",
                "RANGE_STRUCTURE"
            )

        if candidate == "LONG":

            if (
                "BEARISH" in structure_trend
                or "BEARISH" in structure_type
            ):
                return blocked(
                    "Blocked: bearish structure conflict",
                    "STRUCTURE_CONFLICT"
                )

            if not (
                "BULLISH" in structure_trend
                or "BULLISH" in structure_type
            ):
                return blocked(
                    "Blocked: bullish structure not confirmed",
                    "STRUCTURE_NOT_CONFIRMED"
                )

            if structure_event == "CHOCH_BEARISH":
                return blocked(
                    "Blocked: bearish change of character",
                    "STRUCTURE_CONFLICT"
                )

        else:

            if (
                "BULLISH" in structure_trend
                or "BULLISH" in structure_type
            ):
                return blocked(
                    "Blocked: bullish structure conflict",
                    "STRUCTURE_CONFLICT"
                )

            if not (
                "BEARISH" in structure_trend
                or "BEARISH" in structure_type
            ):
                return blocked(
                    "Blocked: bearish structure not confirmed",
                    "STRUCTURE_NOT_CONFIRMED"
                )

            if structure_event == "CHOCH_BULLISH":
                return blocked(
                    "Blocked: bullish change of character",
                    "STRUCTURE_CONFLICT"
                )

        reasons.append("Market structure agrees with direction")

        # 10. Multi-timeframe confirmation

        timeframe_results = multi_timeframe.get("timeframes")

        if not isinstance(timeframe_results, dict):
            return blocked(
                "Blocked: invalid timeframe structure",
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
            return blocked(
                "Blocked: insufficient valid timeframe data",
                "INSUFFICIENT_TIMEFRAMES"
            )

        if candidate == "LONG":

            if bullish_tf < self.minimum_timeframe_votes:
                return blocked(
                    "Blocked: bullish timeframe agreement missing",
                    "TIMEFRAME_CONFLICT"
                )

        else:

            if bearish_tf < self.minimum_timeframe_votes:
                return blocked(
                    "Blocked: bearish timeframe agreement missing",
                    "TIMEFRAME_CONFLICT"
                )

        reasons.append(
            f"MTF confirmed: bullish={bullish_tf}, "
            f"bearish={bearish_tf}, neutral={neutral_tf}"
        )

        # 11. Validate informational modules

        if not isinstance(liquidity, dict):
            return blocked(
                "Invalid liquidity data",
                "INVALID_LIQUIDITY"
            )

        if not isinstance(order_blocks, dict):
            return blocked(
                "Invalid order block data",
                "INVALID_ORDER_BLOCKS"
            )

        # 12. All confirmation checks passed

        confirmation_score = 100.0

        reasons.append(
            "All confirmation checks passed"
        )

        return self.output(
            candidate,
            confirmation_score,
            long_score,
            short_score,
            reasons,
            "PAPER_SIGNAL_CANDIDATE"
        )
