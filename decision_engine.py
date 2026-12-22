
import math
import logging

logger = logging.getLogger("FANDOGH_DECISION_ENGINE")


class DecisionEngine:
    """
    Conservative multi-factor decision engine.

    Educational analysis and PAPER ONLY.
    No live orders are placed.

    confirmation_score is a technical quality score,
    NOT a probability of success.
    """

    SCORE_THRESHOLD = 62.0

    WEIGHTS = {
        "strategy": 12.0,
        "adx": 8.0,
        "ema": 10.0,
        "di": 8.0,
        "momentum": 10.0,
        "rsi": 5.0,
        "distance": 8.0,
        "structure": 10.0,
        "mtf": 15.0,
        "liquidity": 7.0,
        "order_block": 7.0,
    }

    TIMEFRAMES = ("5m", "15m", "1h", "4h")

    def __init__(
        self,
        minimum_adx=16.0,
        minimum_di_gap=1.5,
        minimum_strategy_votes=1,
        minimum_timeframe_votes=3,
        maximum_ema_distance_atr=2.5,
        minimum_score_difference=1
    ):
        self.minimum_adx = float(minimum_adx)
        self.minimum_di_gap = float(minimum_di_gap)
        self.minimum_strategy_votes = int(
            minimum_strategy_votes
        )
        self.minimum_timeframe_votes = int(
            minimum_timeframe_votes
        )
        self.maximum_ema_distance_atr = float(
            maximum_ema_distance_atr
        )
        self.minimum_score_difference = int(
            minimum_score_difference
        )

        if (
            not math.isfinite(self.minimum_adx)
            or not 0 <= self.minimum_adx <= 100
        ):
            raise ValueError("Invalid minimum_adx")

        if (
            not math.isfinite(self.minimum_di_gap)
            or self.minimum_di_gap < 0
        ):
            raise ValueError("Invalid minimum_di_gap")

        if self.minimum_strategy_votes < 1:
            raise ValueError("Invalid minimum_strategy_votes")

        if not 1 <= self.minimum_timeframe_votes <= 4:
            raise ValueError("Invalid minimum_timeframe_votes")

        if (
            not math.isfinite(self.maximum_ema_distance_atr)
            or self.maximum_ema_distance_atr <= 0
        ):
            raise ValueError(
                "Invalid maximum_ema_distance_atr"
            )

        if self.minimum_score_difference < 0:
            raise ValueError(
                "Invalid minimum_score_difference"
            )

    @staticmethod
    def number(data, key, default=None):
        if not isinstance(data, dict):
            return default

        value = data.get(key, default)

        if isinstance(value, bool) or value is None:
            return default

        try:
            result = float(value)
        except (TypeError, ValueError, OverflowError):
            return default

        return result if math.isfinite(result) else default

    @staticmethod
    def word(data, key, default="UNKNOWN"):
        if not isinstance(data, dict):
            return default

        value = data.get(key, default)

        if value is None:
            return default

        return str(value).strip().upper()

    @staticmethod
    def clamp(value, low=0.0, high=1.0):
        return max(low, min(high, float(value)))

    @staticmethod
    def output(
        direction,
        confirmation_score,
        long_score,
        short_score,
        reasons,
        status,
        analytical_direction=None,
        score_breakdown=None
    ):
        if analytical_direction is None:
            analytical_direction = (
                direction
                if direction in ("LONG", "SHORT")
                else "NONE"
            )

        score = max(
            0.0,
            min(100.0, float(confirmation_score))
        )

        return {
            "decision": (
                direction
                if direction in ("LONG", "SHORT")
                else "WAIT"
            ),
            "direction": direction,
            "analytical_direction": analytical_direction,
            "long_score": round(float(long_score), 2),
            "short_score": round(float(short_score), 2),
            "strategy_long_score": round(float(long_score), 2),
            "strategy_short_score": round(float(short_score), 2),
            "score_difference": round(
                float(long_score - short_score), 2
            ),
            "confidence": round(score, 1),
            "confirmation_score": round(score, 1),
            "confidence_type": (
                "CONFIRMATION_SCORE_NOT_PROBABILITY"
            ),
            "score_method": "WEIGHTED_QUALITY_SCORE",
            "score_breakdown": score_breakdown or {},
            "reasons": list(reasons),
            "status": status,
            "educational_only": True,
            "paper_only": True
        }

    @staticmethod
    def block_distance(block, price, side):
        if not isinstance(block, dict):
            return None

        try:
            low = float(block.get("low"))
            high = float(block.get("high"))

            if (
                not math.isfinite(low)
                or not math.isfinite(high)
                or low <= 0
                or high < low
            ):
                return None

        except (TypeError, ValueError, OverflowError):
            return None

        if side == "demand":
            if price < low:
                return None
            return max(0.0, price - high)

        if side == "supply":
            if price > high:
                return None
            return max(0.0, low - price)

        return None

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

        reasons = []

        def blocked(reason, status):
            return self.output(
                "NONE",
                0,
                long_score,
                short_score,
                reasons + [reason],
                status,
                analytical_direction=analytical_candidate
            )

        # --------------------------------------------------
        # 1. Validate indicators
        # --------------------------------------------------

        price = self.number(indicators, "price")
        ema20 = self.number(indicators, "ema20")
        ema50 = self.number(indicators, "ema50")
        ema200 = self.number(indicators, "ema200")
        atr = self.number(indicators, "atr")
        adx = self.number(indicators, "adx")
        rsi = self.number(indicators, "rsi")

        macd = self.number(
            indicators,
            "macd_histogram",
            self.number(indicators, "macd_hist")
        )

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
            or not 0 <= plus_di <= 100
            or not 0 <= minus_di <= 100
        ):
            return self.output(
                "NONE", 0, 0, 0,
                ["Indicator values outside valid range"],
                "INVALID_DATA"
            )

        # --------------------------------------------------
        # 2. Validate strategy scores and votes
        # --------------------------------------------------

        long_score = self.number(strategy, "long_score")
        short_score = self.number(strategy, "short_score")
        long_votes = self.number(strategy, "long_votes")
        short_votes = self.number(strategy, "short_votes")

        values = (
            long_score, short_score,
            long_votes, short_votes
        )

        if any(
            value is None
            or value < 0
            or not value.is_integer()
            for value in values
        ):
            return self.output(
                "NONE", 0, 0, 0,
                ["Invalid strategy score or vote data"],
                "INVALID_STRATEGY"
            )

        long_score = int(long_score)
        short_score = int(short_score)
        long_votes = int(long_votes)
        short_votes = int(short_votes)

        strategy_direction = self.word(
            strategy, "signal", "WAIT"
        )

        if strategy_direction not in ("LONG", "SHORT", "WAIT"):
            return self.output(
                "NONE", 0, long_score, short_score,
                ["Invalid strategy direction"],
                "INVALID_STRATEGY"
            )

        analytical_candidate = "NONE"

        if strategy_direction == "WAIT":
            return self.output(
                "NONE", 0, long_score, short_score,
                ["Strategy engine has no directional signal"],
                "STRATEGY_NOT_CONFIRMED"
            )

        candidate = strategy_direction
        analytical_candidate = candidate

        # --------------------------------------------------
        # 3. Strategy vote and score dominance
        # --------------------------------------------------

        if candidate == "LONG":
            votes = long_votes
            opposite_votes = short_votes
            candidate_score = long_score
            opposite_score = short_score
        else:
            votes = short_votes
            opposite_votes = long_votes
            candidate_score = short_score
            opposite_score = long_score

        if votes < self.minimum_strategy_votes:
            return blocked(
                "Insufficient strategy votes",
                "INSUFFICIENT_STRATEGY_VOTES"
            )

        if votes <= opposite_votes:
            return blocked(
                "Strategy votes are tied or favor the opposite direction",
                "STRATEGY_VOTE_CONFLICT"
            )

        if (
            candidate_score <= opposite_score
            or candidate_score - opposite_score
            < self.minimum_score_difference
        ):
            return blocked(
                "Directional score advantage is insufficient",
                "INSUFFICIENT_SCORE"
            )

        reasons.append(
            "Strategy direction and vote dominance confirmed"
        )

        # --------------------------------------------------
        # 4. Market structure
        # --------------------------------------------------

        structure_trend = self.word(
            market_structure, "trend"
        )
        structure_type = self.word(
            market_structure, "structure"
        )
        market_trend = self.word(
            market_structure, "market_trend"
        )

        structure_text = (
            structure_trend + " "
            + structure_type + " "
            + market_trend
        )

        if (
            "RANGING" in structure_text
            or "SIDEWAYS" in structure_text
        ):
            return blocked(
                "Market structure is ranging",
                "RANGE_STRUCTURE"
            )

        if candidate == "LONG" and "BEARISH" in structure_trend:
            return blocked(
                "Market structure opposes LONG direction",
                "STRUCTURE_CONFLICT"
            )

        if candidate == "SHORT" and "BULLISH" in structure_trend:
            return blocked(
                "Market structure opposes SHORT direction",
                "STRUCTURE_CONFLICT"
            )

        # --------------------------------------------------
        # 5. ADX minimum
        # --------------------------------------------------

        if adx < self.minimum_adx:
            return blocked(
                "ADX is below configured minimum",
                "RANGE_FILTER"
            )

        # --------------------------------------------------
        # 6. EMA distance hard filter
        # --------------------------------------------------

        ema_distance = abs(price - ema20) / atr

        if ema_distance > self.maximum_ema_distance_atr:
            return blocked(
                "Price is too far from EMA20 relative to ATR",
                "EXCESSIVE_EMA_DISTANCE"
            )

        # --------------------------------------------------
        # 7. EMA directional alignment
        # --------------------------------------------------

        bullish_ema = (
            price > ema200
            and ema20 > ema50
            and ema50 > ema200
        )

        bearish_ema = (
            price < ema200
            and ema20 < ema50
            and ema50 < ema200
        )

        ema_aligned = (
            bullish_ema if candidate == "LONG"
            else bearish_ema
        )

        if not ema_aligned:
            return blocked(
                "EMA structure does not confirm the proposed direction",
                "EMA_CONFLICT"
            )

        # --------------------------------------------------
        # 8. Directional movement confirmation
        # --------------------------------------------------

        di_gap = plus_di - minus_di

        di_aligned = (
            di_gap >= self.minimum_di_gap
            if candidate == "LONG"
            else di_gap <= -self.minimum_di_gap
        )

        if not di_aligned:
            return blocked(
                "Directional movement does not confirm the proposed direction",
                "DI_CONFLICT"
            )

        # --------------------------------------------------
        # 9. Momentum confirmation
        # --------------------------------------------------

        momentum_aligned = (
            rsi > 50 and macd > 0
            if candidate == "LONG"
            else rsi < 50 and macd < 0
        )

        if not momentum_aligned:
            return blocked(
                "RSI and MACD momentum do not confirm the proposed direction",
                "MOMENTUM_CONFLICT"
            )

        # --------------------------------------------------
        # 10. RSI overextension filter
        # --------------------------------------------------

        overextended = (
            candidate == "LONG" and rsi >= 70
        ) or (
            candidate == "SHORT" and rsi <= 30
        )

        if overextended:
            return blocked(
                "RSI indicates possible momentum overextension",
                "RSI_OVEREXTENDED"
            )

        # --------------------------------------------------
        # 11. Multi-timeframe validation
        # --------------------------------------------------

        timeframe_results = multi_timeframe.get("timeframes")

        if not isinstance(timeframe_results, dict):
            return blocked(
                "Invalid timeframe structure",
                "INVALID_TIMEFRAMES"
            )

        aligned_tf = 0
        opposing_tf = 0
        neutral_tf = 0
        valid_tf = 0

        expected_trend = (
            "BULLISH" if candidate == "LONG"
            else "BEARISH"
        )

        opposite_trend = (
            "BEARISH" if candidate == "LONG"
            else "BULLISH"
        )

        for timeframe in self.TIMEFRAMES:
            item = timeframe_results.get(timeframe)

            if not isinstance(item, dict):
                continue

            trend = self.word(item, "trend")

            if trend not in ("BULLISH", "BEARISH", "NEUTRAL"):
                continue

            valid_tf += 1

            if trend == expected_trend:
                aligned_tf += 1
            elif trend == opposite_trend:
                opposing_tf += 1
            else:
                neutral_tf += 1

        if valid_tf < self.minimum_timeframe_votes:
            return blocked(
                "Insufficient valid timeframe data",
                "INSUFFICIENT_TIMEFRAMES"
            )

        if aligned_tf == 0:
            return blocked(
                "No timeframe confirms the proposed direction",
                "TIMEFRAME_NOT_CONFIRMED"
            )

        if opposing_tf >= aligned_tf and opposing_tf > 0:
            return blocked(
                "Opposing timeframes equal or outnumber aligned timeframes",
                "TIMEFRAME_CONFLICT"
            )

        mtf_factor = (
            aligned_tf + neutral_tf * 0.5
        ) / valid_tf

        reasons.append(
            f"MTF aligned={aligned_tf}, "
            f"opposing={opposing_tf}, "
            f"neutral={neutral_tf}, "
            f"valid={valid_tf}"
        )

        # --------------------------------------------------
        # 12. Weighted score components
        # --------------------------------------------------

        factors = {}

        margin = candidate_score - opposite_score

        vote_factor = min(
            1.0,
            0.65 + max(0, votes - 1) * 0.15
        )

        if margin >= 3:
            vote_factor += 0.15

        factors["strategy"] = self.clamp(vote_factor)

        if adx >= 25:
            factors["adx"] = 1.0
        else:
            factors["adx"] = self.clamp(
                0.35 + 0.65 * (
                    (adx - self.minimum_adx)
                    / max(1.0, 25.0 - self.minimum_adx)
                )
            )

        factors["ema"] = 1.0
        factors["di"] = 1.0
        factors["momentum"] = 1.0
        factors["rsi"] = 1.0

        distance_factor = 1.0 - (
            ema_distance
            / self.maximum_ema_distance_atr
        ) * 0.35

        factors["distance"] = self.clamp(
            distance_factor,
            0.50,
            1.0
        )

        if candidate == "LONG":
            structure_aligned = (
                "BULLISH" in structure_text
            )
            structure_opposed = (
                "BEARISH" in structure_text
            )
        else:
            structure_aligned = (
                "BEARISH" in structure_text
            )
            structure_opposed = (
                "BULLISH" in structure_text
            )

        if structure_aligned:
            factors["structure"] = 1.0
        elif structure_opposed:
            factors["structure"] = 0.15
        else:
            factors["structure"] = 0.50

        factors["mtf"] = self.clamp(mtf_factor)

        # --------------------------------------------------
        # 13. Liquidity analysis
        # --------------------------------------------------

        sweep = self.word(
            liquidity, "liquidity_sweep", "NONE"
        )

        if sweep == "LOW_SWEEP":
            factors["liquidity"] = (
                1.0 if candidate == "LONG" else 0.20
            )
        elif sweep == "HIGH_SWEEP":
            factors["liquidity"] = (
                1.0 if candidate == "SHORT" else 0.20
            )
        elif sweep == "BOTH_SWEEP":
            factors["liquidity"] = 0.35
        else:
            factors["liquidity"] = 0.50

        # --------------------------------------------------
        # 14. Order block proximity
        # --------------------------------------------------

        if candidate == "LONG":
            aligned_block = order_blocks.get("nearest_demand")
            opposing_block = order_blocks.get("nearest_supply")
            aligned_side = "demand"
            opposing_side = "supply"
        else:
            aligned_block = order_blocks.get("nearest_supply")
            opposing_block = order_blocks.get("nearest_demand")
            aligned_side = "supply"
            opposing_side = "demand"

        aligned_distance = self.block_distance(
            aligned_block, price, aligned_side
        )

        opposing_distance = self.block_distance(
            opposing_block, price, opposing_side
        )

        if (
            aligned_distance is not None
            and aligned_distance <= atr * 0.5
        ):
            factors["order_block"] = 1.0
            reasons.append(
                "Nearby aligned order block detected"
            )

        elif (
            opposing_distance is not None
            and opposing_distance <= atr * 0.25
        ):
            factors["order_block"] = 0.20
            reasons.append(
                "Nearby opposing order block detected"
            )

        else:
            factors["order_block"] = 0.50
            reasons.append(
                "No nearby order block confirmation"
            )

        # --------------------------------------------------
        # 15. Final weighted quality score
        # --------------------------------------------------

        weighted_score = sum(
            self.WEIGHTS[name] * factors[name]
            for name in self.WEIGHTS
        )

        weighted_score = max(
            0.0,
            min(100.0, weighted_score)
        )

        breakdown = {
            name: {
                "factor": round(factors[name], 3),
                "weight": self.WEIGHTS[name],
                "points": round(
                    factors[name] * self.WEIGHTS[name], 2
                )
            }
            for name in self.WEIGHTS
        }

        reasons.append(
            f"Weighted quality score: {weighted_score:.1f}/100"
        )
        reasons.append(
            f"EMA distance: {ema_distance:.2f} ATR"
        )

        if weighted_score < self.SCORE_THRESHOLD:
            return self.output(
                "NONE",
                weighted_score,
                long_score,
                short_score,
                reasons + [
                    "Weighted quality score below threshold"
                ],
                "LOW_CONFIRMATION",
                analytical_direction=candidate,
                score_breakdown=breakdown
            )

        reasons.append(
            "All conservative paper-analysis filters passed"
        )

        return self.output(
            candidate,
            weighted_score,
            long_score,
            short_score,
            reasons,
            "PAPER_SIGNAL_CANDIDATE",
            analytical_direction=candidate,
            score_breakdown=breakdown
        )
