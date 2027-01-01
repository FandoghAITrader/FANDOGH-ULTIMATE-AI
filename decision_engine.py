import math
import logging

from signal_policy import MIN_SIGNAL_SCORE

logger = logging.getLogger("FANDOGH_DECISION_ENGINE")


class DecisionEngine:
    """
    Conservative multi-factor decision engine.

    Educational analysis and PAPER ONLY.
    No live orders are placed.

    confirmation_score is a technical quality score,
    NOT a probability of success.
    """

    SCORE_THRESHOLD = MIN_SIGNAL_SCORE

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

    TIMEFRAMES = ("4h", "1h")
    DIRECTION_TIMEFRAMES = ("4h", "1h")

    def __init__(
        self,
        minimum_adx=16.0,
        minimum_di_gap=1.5,
        minimum_strategy_votes=1,
        minimum_timeframe_votes=2,
        maximum_ema_distance_atr=2.5,
        minimum_score_difference=1
    ):
        self.minimum_adx = float(minimum_adx)
        self.minimum_di_gap = float(minimum_di_gap)
        self.minimum_strategy_votes = int(minimum_strategy_votes)
        self.minimum_timeframe_votes = int(minimum_timeframe_votes)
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

        if self.minimum_timeframe_votes not in (1, 2):
            raise ValueError("Invalid minimum_timeframe_votes")

        if (
            not math.isfinite(self.maximum_ema_distance_atr)
            or self.maximum_ema_distance_atr <= 0
        ):
            raise ValueError("Invalid maximum_ema_distance_atr")

        if self.minimum_score_difference < 0:
            raise ValueError("Invalid minimum_score_difference")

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
        multi_timeframe=None,
        market_regime=None,
        minimum_timeframe_votes=None
    ):
        required_timeframe_votes = (
            self.minimum_timeframe_votes
            if minimum_timeframe_votes is None
            else int(minimum_timeframe_votes)
        )
        if required_timeframe_votes not in (1, 2):
            raise ValueError("Invalid minimum_timeframe_votes")

        if market_regime is None:
            market_regime = {}

        inputs = (
            indicators,
            strategy,
            market_structure,
            liquidity,
            order_blocks,
            multi_timeframe,
            market_regime
        )

        if any(not isinstance(item, dict) for item in inputs):
            return self.output(
                "NONE", 0, 0, 0,
                ["Invalid analysis input"],
                "INVALID_DATA"
            )

        reasons = []
        long_score = 0
        short_score = 0
        analytical_candidate = "NONE"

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

        if votes < opposite_votes:
            return blocked(
                "Opposing strategies have more directional votes",
                "STRATEGY_VOTE_CONFLICT"
            )

        score_margin = candidate_score - opposite_score

        # A vote tie is not an automatic veto when the weighted strategy
        # evidence clearly favors one side. This preserves a quality gate
        # while avoiding missed setups where one richer strategy outweighs
        # a weaker opposing strategy (for example trend score 4 vs momentum 2).
        if (
            votes == opposite_votes
            and score_margin < 2.0
        ):
            return blocked(
                "Strategy votes are tied without sufficient score dominance",
                "STRATEGY_VOTE_CONFLICT"
            )

        if (
            candidate_score <= opposite_score
            or score_margin < self.minimum_score_difference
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
        entry_confirmation_reason = self.word(
            market_structure, "entry_confirmation_reason", ""
        )
        expected_choch = (
            "CHOCH_BULLISH" if candidate == "LONG"
            else "CHOCH_BEARISH"
        )
        expected_sweep = (
            "LOW_SWEEP" if candidate == "LONG"
            else "HIGH_SWEEP"
        )
        reversal_confirmation = (
            expected_choch in entry_confirmation_reason
            and "REVERSAL_CONFIRMED_BY" in entry_confirmation_reason
            and self.word(market_structure, "structure_event", "NONE") == expected_choch
            and self.word(market_structure, "liquidity_sweep", "NONE") == expected_sweep
            and self.word(liquidity, "liquidity_sweep", "NONE") == expected_sweep
        )

        if (
            "RANGING" in structure_text
            or "SIDEWAYS" in structure_text
        ):
            return blocked(
                "Market structure is ranging",
                "RANGE_STRUCTURE"
            )

        # Directional structure conflicts are scored below rather than
        # treated as an automatic rejection. Ranging markets remain blocked.

        # --------------------------------------------------
        # 5. ADX minimum
        # --------------------------------------------------

        if adx < self.minimum_adx:
            return blocked(
                (
                    f"ADX {adx:.2f} is below configured minimum "
                    f"{self.minimum_adx:.2f}"
                ),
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

        # EMA, DI and momentum are evidence inputs, not independent
        # all-or-nothing gates. This allows early setups while retaining
        # a weighted penalty when evidence is mixed.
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

        di_gap = plus_di - minus_di
        di_aligned = (
            di_gap >= self.minimum_di_gap
            if candidate == "LONG"
            else di_gap <= -self.minimum_di_gap
        )
        di_directional = (
            di_gap > 0 if candidate == "LONG" else di_gap < 0
        )

        momentum_checks = (
            (rsi > 50, macd > 0)
            if candidate == "LONG"
            else (rsi < 50, macd < 0)
        )
        momentum_hits = sum(bool(value) for value in momentum_checks)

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

        expected_trend = (
            "BULLISH" if candidate == "LONG"
            else "BEARISH"
        )

        aligned_tf = 0
        opposed_tf = 0
        valid_tf = 0
        timeframe_details = {}

        for timeframe in self.DIRECTION_TIMEFRAMES:
            item = timeframe_results.get(timeframe)
            if not isinstance(item, dict):
                continue

            trend = self.word(item, "trend")
            timeframe_details[timeframe] = trend

            if trend not in ("BULLISH", "BEARISH"):
                continue

            valid_tf += 1
            if trend == expected_trend:
                aligned_tf += 1
            else:
                opposed_tf += 1

        if valid_tf < required_timeframe_votes or aligned_tf < 1:
            return blocked(
                "No valid higher-timeframe directional support",
                "INSUFFICIENT_TIMEFRAMES"
            )

        # One aligned higher timeframe is enough to keep a setup in play;
        # opposing higher-timeframe evidence reduces quality instead of
        # cancelling the setup automatically.
        mtf_factor = self.clamp(
            0.50 + 0.25 * aligned_tf - 0.25 * opposed_tf,
            0.20,
            1.0
        )

        # Daily trend is a soft context filter, never a hard veto.
        # The 4h/1h requirements above remain the actual directional gate.
        daily_item = timeframe_results.get("1d")
        daily_trend = (
            self.word(daily_item, "trend")
            if isinstance(daily_item, dict)
            else "UNKNOWN"
        )
        daily_adjustment = 0.0
        if daily_trend in ("BULLISH", "BEARISH"):
            timeframe_details["1d"] = daily_trend
            if daily_trend == expected_trend:
                daily_adjustment = 0.10
                reasons.append("Daily trend supports the candidate direction")
            else:
                daily_adjustment = -0.10
                reasons.append("Daily trend opposes the candidate; quality reduced")

        mtf_factor = self.clamp(
            mtf_factor + daily_adjustment,
            0.20,
            1.0
        )
        reasons.append(
            f"MTF support: aligned={aligned_tf}, opposed={opposed_tf}, "
            f"daily={daily_trend}"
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

        if candidate == "LONG":
            ema_hits = sum((
                price > ema200,
                ema20 > ema50,
                ema50 > ema200,
            ))
        else:
            ema_hits = sum((
                price < ema200,
                ema20 < ema50,
                ema50 < ema200,
            ))
        factors["ema"] = 0.25 + 0.75 * (ema_hits / 3.0)

        if di_aligned:
            factors["di"] = 1.0
        elif di_directional:
            factors["di"] = 0.65
        else:
            factors["di"] = 0.25

        factors["momentum"] = (
            1.0 if momentum_hits == 2
            else 0.65 if momentum_hits == 1
            else 0.25
        )
        factors["rsi"] = (
            1.0 if (
                (candidate == "LONG" and 52 <= rsi < 70)
                or (candidate == "SHORT" and 30 < rsi <= 48)
            )
            else 0.65
        )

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
            structure_aligned = "BULLISH" in structure_text
            structure_opposed = "BEARISH" in structure_text
        else:
            structure_aligned = "BEARISH" in structure_text
            structure_opposed = "BULLISH" in structure_text

        if reversal_confirmation:
            factors["structure"] = 0.90
            reasons.append(
                "Reversal quality bonus: CHoCH, matching liquidity sweep and lower-timeframe trigger confirmed"
            )
        elif structure_aligned and structure_opposed:
            factors["structure"] = 0.55
        elif structure_aligned:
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

        aligned_sweep = (
            (sweep == "LOW_SWEEP" and candidate == "LONG")
            or (sweep == "HIGH_SWEEP" and candidate == "SHORT")
        )
        opposed_sweep = (
            (sweep == "HIGH_SWEEP" and candidate == "LONG")
            or (sweep == "LOW_SWEEP" and candidate == "SHORT")
        )

        if aligned_sweep:
            relative_volume = self.number(
                liquidity, "relative_volume"
            )
            if relative_volume is None or relative_volume < 0:
                # Missing volume is unknown, never fabricated as confirmation.
                volume_factor = 0.50
                reasons.append(
                    "Aligned liquidity sweep has no valid relative-volume confirmation"
                )
            else:
                # 1.0x average volume is neutral; 2.0x or higher receives
                # full confirmation. The score changes continuously in between.
                volume_factor = self.clamp(
                    0.50 + 0.50 * (relative_volume - 1.0),
                    0.25,
                    1.0,
                )
                reasons.append(
                    f"Aligned sweep relative volume: {relative_volume:.2f}x"
                )
            factors["liquidity"] = volume_factor
        elif opposed_sweep:
            factors["liquidity"] = 0.20
            reasons.append("Liquidity sweep opposes the candidate direction")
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
            reasons.append("Nearby aligned order block detected")

        elif (
            opposing_distance is not None
            and opposing_distance <= atr * 0.25
        ):
            factors["order_block"] = 0.20
            reasons.append("Nearby opposing order block detected")

        else:
            factors["order_block"] = 0.50
            reasons.append("No nearby order block confirmation")

        # --------------------------------------------------
        # 15. Market-regime suitability
        # --------------------------------------------------

        regime_name = self.word(
            market_regime, "regime", "UNKNOWN"
        )
        regime_direction = self.word(
            market_regime, "direction", "UNKNOWN"
        )
        regime_factor = 1.0

        if market_regime.get("status") == "OK":
            if regime_name == "RANGING":
                regime_factor = 0.50
                reasons.append(
                    "Market regime is ranging; directional strategy quality reduced"
                )
            elif regime_name == "TRENDING":
                if regime_direction in ("BULLISH", "BEARISH"):
                    if regime_direction != expected_trend:
                        regime_factor = 0.70
                        reasons.append(
                            "Detected trend regime opposes the candidate direction"
                        )
                    else:
                        reasons.append(
                            "Detected trend regime supports the candidate direction"
                        )
            elif regime_name == "HIGH_VOLATILITY":
                regime_factor = 0.75
                reasons.append(
                    "Elevated volatility regime reduces signal quality pending confirmation"
                )
            elif regime_name == "TRANSITIONAL":
                regime_factor = 0.85
                reasons.append(
                    "Transitional market regime reduces directional conviction"
                )
            elif regime_name == "VOLATILITY_COMPRESSION":
                regime_factor = 0.90
                reasons.append(
                    "Volatility compression detected; directional conviction stays cautious until a confirmed breakout"
                )

        factors["strategy"] = self.clamp(
            factors["strategy"] * regime_factor
        )

        # --------------------------------------------------
        # 16. Final weighted quality score
        # --------------------------------------------------

        raw_weighted_score = sum(
            self.WEIGHTS[name] * factors[name]
            for name in self.WEIGHTS
        )

        # Prevent a stack of correlated technical indicators from looking
        # like broad confirmation. Only independently-derived structure,
        # higher-timeframe, liquidity and order-block evidence count here.
        independent_evidence = {
            "market_structure": factors["structure"] >= 0.80,
            "higher_timeframe": factors["mtf"] >= 0.75,
            "liquidity": factors["liquidity"] >= 0.80,
            "order_block": factors["order_block"] >= 0.80,
        }
        evidence_count = sum(independent_evidence.values())
        diversity_factor = {
            0: 0.75,
            1: 0.82,
            2: 0.90,
            3: 0.96,
            4: 1.00,
        }[evidence_count]

        weighted_score = raw_weighted_score * diversity_factor
        weighted_score = max(0.0, min(100.0, weighted_score))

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
        breakdown["independent_evidence"] = {
            "count": evidence_count,
            "available": len(independent_evidence),
            "factor": round(diversity_factor, 3),
            "families": dict(independent_evidence),
            "description": "Independent confirmation breadth; not a probability",
        }
        breakdown["raw_weighted_score"] = {
            "points": round(raw_weighted_score, 2),
            "weight": 0.0,
        }
        breakdown["market_regime"] = {
            "regime": regime_name,
            "direction": regime_direction,
            "factor": round(regime_factor, 3),
            "weight": 0.0,
            "points": 0.0,
        }
        breakdown["reversal_confirmation"] = {
            "confirmed": reversal_confirmation,
            "structure_event": self.word(market_structure, "structure_event", "NONE"),
            "expected_event": expected_choch,
            "liquidity_sweep": self.word(liquidity, "liquidity_sweep", "NONE"),
            "expected_sweep": expected_sweep,
            "entry_confirmation_reason": entry_confirmation_reason or None,
            "weight": 0.0,
        }

        reasons.append(
            f"Independent confirmation: {evidence_count}/4 evidence families "
            f"(quality multiplier {diversity_factor:.2f})"
        )
        reasons.append(
            f"Weighted quality score: {weighted_score:.1f}/100 "
            f"(raw {raw_weighted_score:.1f})"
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
