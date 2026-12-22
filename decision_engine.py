
import math
import logging


logger = logging.getLogger("FANDOGH_DECISION_ENGINE")


class DecisionEngine:
    """
    FANDOGH ULTIMATE AI PRO

    Educational multi-factor paper decision engine.
    No live trading or order execution.

    Confidence is a scoring indicator, not a probability.
    """

    def __init__(
        self,
        minimum_score=8.0,
        minimum_difference=5.0,
        minimum_adx=15.0
    ):
        self.minimum_score = float(minimum_score)
        self.minimum_difference = float(minimum_difference)
        self.minimum_adx = float(minimum_adx)

        if not all(
            math.isfinite(x) and x >= 0
            for x in (
                self.minimum_score,
                self.minimum_difference,
                self.minimum_adx
            )
        ):
            raise ValueError("Invalid decision thresholds")

    @staticmethod
    def number(data, key, default=0.0):
        if not isinstance(data, dict):
            return default

        value = data.get(key, default)

        if isinstance(value, bool):
            return default

        try:
            result = float(value)
            return result if math.isfinite(result) else default
        except (TypeError, ValueError, OverflowError):
            return default

    @staticmethod
    def text(data, key, default="UNKNOWN"):
        if not isinstance(data, dict):
            return default

        value = data.get(key, default)

        if value is None:
            return default

        return str(value).strip().upper()

    @staticmethod
    def flag(data, key):
        return (
            isinstance(data, dict)
            and data.get(key) is True
        )

    def analyze(
        self,
        indicators=None,
        strategy=None,
        market_structure=None,
        liquidity=None,
        order_blocks=None,
        multi_timeframe=None
    ):

        indicators = indicators if isinstance(indicators, dict) else {}
        strategy = strategy if isinstance(strategy, dict) else {}
        market_structure = (
            market_structure
            if isinstance(market_structure, dict) else {}
        )
        liquidity = liquidity if isinstance(liquidity, dict) else {}
        order_blocks = order_blocks if isinstance(order_blocks, dict) else {}
        multi_timeframe = (
            multi_timeframe
            if isinstance(multi_timeframe, dict) else {}
        )

        long_score = 0.0
        short_score = 0.0
        reasons = []

        # --------------------------------------------------
        # 1. Essential data validation
        # --------------------------------------------------

        price = self.number(indicators, "price")
        ema20 = self.number(indicators, "ema20")
        ema50 = self.number(indicators, "ema50")
        ema200 = self.number(indicators, "ema200")
        adx = self.number(indicators, "adx")
        rsi = self.number(indicators, "rsi")
        macd = self.number(indicators, "macd_histogram")

        essential_valid = all(
            value > 0
            for value in (price, ema20, ema50, ema200)
        )

        if not essential_valid:
            return {
                "decision": "WAIT",
                "direction": "NONE",
                "long_score": 0,
                "short_score": 0,
                "score_difference": 0,
                "confidence": 0,
                "reasons": [
                    "Decision blocked: essential indicator data unavailable"
                ],
                "status": "INVALID_DATA"
            }

        # --------------------------------------------------
        # 2. Strategy votes
        # --------------------------------------------------

        long_votes = max(
            0, self.number(strategy, "long_votes")
        )
        short_votes = max(
            0, self.number(strategy, "short_votes")
        )

        long_score += long_votes * 2
        short_score += short_votes * 2

        if long_votes > short_votes:
            reasons.append("Strategy votes favor bullish direction")
        elif short_votes > long_votes:
            reasons.append("Strategy votes favor bearish direction")
        else:
            reasons.append("Strategy votes are balanced")

        # --------------------------------------------------
        # 3. Trend and EMA alignment
        # --------------------------------------------------

        if adx >= 25:

            if ema20 > ema50 > ema200:
                long_score += 3
                reasons.append("Strong bullish EMA alignment")

            elif ema20 < ema50 < ema200:
                short_score += 3
                reasons.append("Strong bearish EMA alignment")

            else:
                reasons.append("EMA alignment is mixed")

        elif adx < self.minimum_adx:
            reasons.append("Weak trend strength")

        if price > ema200:
            long_score += 1
            reasons.append("Price above EMA200")

        elif price < ema200:
            short_score += 1
            reasons.append("Price below EMA200")

        # --------------------------------------------------
        # 4. Momentum
        # --------------------------------------------------

        if rsi >= 55 and macd > 0:
            long_score += 2
            reasons.append("Bullish momentum confirmation")

        elif rsi <= 45 and macd < 0:
            short_score += 2
            reasons.append("Bearish momentum confirmation")

        else:
            reasons.append("Momentum confirmation is mixed")

        # --------------------------------------------------
        # 5. Market structure
        # --------------------------------------------------

        structure = self.text(
            market_structure, "structure"
        )

        trend = self.text(
            market_structure, "market_trend"
        )

        event = self.text(
            market_structure, "structure_event", "NONE"
        )

        structure_bullish = (
            "BULLISH" in structure
            or "UPTREND" in trend
        )

        structure_bearish = (
            "BEARISH" in structure
            or "DOWNTREND" in trend
        )

        if structure_bullish and not structure_bearish:
            long_score += 2
            reasons.append("Bullish market structure")

        elif structure_bearish and not structure_bullish:
            short_score += 2
            reasons.append("Bearish market structure")

        elif structure_bullish and structure_bearish:
            reasons.append("Conflicting market structure")

        # --------------------------------------------------
        # 6. BOS and CHOCH
        # --------------------------------------------------

        if "BULLISH_BOS" in event:
            long_score += 1
            reasons.append("Bullish BOS observation")

        elif "BEARISH_BOS" in event:
            short_score += 1
            reasons.append("Bearish BOS observation")

        elif "BULLISH_CHOCH" in event:
            reasons.append("Potential bullish CHOCH")

        elif "BEARISH_CHOCH" in event:
            reasons.append("Potential bearish CHOCH")

        # --------------------------------------------------
        # 7. Liquidity observations
        # --------------------------------------------------

        sweep = self.text(
            market_structure, "liquidity_sweep", "NONE"
        )

        if sweep in ("NONE", "UNKNOWN"):
            sweep = self.text(
                liquidity, "sweep", "NONE"
            )

        buy_sweep = self.flag(
            liquidity, "buy_side_sweep"
        )

        sell_sweep = self.flag(
            liquidity, "sell_side_sweep"
        )

        if "LOW_SWEEP" in sweep or sell_sweep:
            reasons.append(
                "Sell-side liquidity sweep observed; confirmation required"
            )

        if "HIGH_SWEEP" in sweep or buy_sweep:
            reasons.append(
                "Buy-side liquidity sweep observed; confirmation required"
            )

        if (
            self.flag(liquidity, "equal_highs")
            or self.flag(market_structure, "equal_highs")
        ):
            reasons.append("Equal highs observed")

        if (
            self.flag(liquidity, "equal_lows")
            or self.flag(market_structure, "equal_lows")
        ):
            reasons.append("Equal lows observed")

        # --------------------------------------------------
        # 8. Order block context
        # --------------------------------------------------

        demand = order_blocks.get("nearest_demand")
        supply = order_blocks.get("nearest_supply")

        if isinstance(demand, dict):
            low = self.number(demand, "low")
            high = self.number(demand, "high")

            if low > 0 and high >= low:
                if low <= price <= high:
                    reasons.append(
                        "Price inside demand candidate zone"
                    )

        if isinstance(supply, dict):
            low = self.number(supply, "low")
            high = self.number(supply, "high")

            if low > 0 and high >= low:
                if low <= price <= high:
                    reasons.append(
                        "Price inside supply candidate zone"
                    )

        # --------------------------------------------------
        # 9. Multi-timeframe confirmation
        # --------------------------------------------------

        alignment = self.text(
            multi_timeframe, "alignment"
        )

        overall = self.text(
            multi_timeframe, "overall_trend"
        )

        bullish_tf = self.number(
            multi_timeframe, "bullish_timeframes"
        )

        bearish_tf = self.number(
            multi_timeframe, "bearish_timeframes"
        )

        neutral_tf = self.number(
            multi_timeframe, "neutral_timeframes"
        )

        timeframe_results = multi_timeframe.get(
            "timeframes", {}
        )

        timeframe_available = (
            multi_timeframe.get("status") == "OK"
            and isinstance(timeframe_results, dict)
            and bool(timeframe_results)
        )

        if timeframe_available:

            if (
                alignment in ("BULLISH", "FULL_BULLISH")
                or overall == "BULLISH"
            ):
                long_score += 3
                reasons.append(
                    "Bullish multi-timeframe confirmation"
                )

            elif (
                alignment in ("BEARISH", "FULL_BEARISH")
                or overall == "BEARISH"
            ):
                short_score += 3
                reasons.append(
                    "Bearish multi-timeframe confirmation"
                )

            elif bullish_tf > bearish_tf:
                long_score += 1
                reasons.append(
                    "Partial bullish timeframe majority"
                )

            elif bearish_tf > bullish_tf:
                short_score += 1
                reasons.append(
                    "Partial bearish timeframe majority"
                )

            else:
                reasons.append(
                    "Multi-timeframe confirmation is balanced"
                )

        else:
            reasons.append(
                "Multi-timeframe data unavailable; no score added"
            )

        if neutral_tf > 0:
            reasons.append(
                f"{int(neutral_tf)} neutral timeframe(s)"
            )

        # --------------------------------------------------
        # 10. Preliminary decision
        # --------------------------------------------------

        difference = abs(long_score - short_score)
        total = long_score + short_score

        confidence = (
            round(
                max(long_score, short_score) / total * 100,
                1
            )
            if total > 0 else 0
        )

        decision = "WAIT"
        direction = "NONE"

        if (
            difference >= self.minimum_difference
            and max(long_score, short_score) >= self.minimum_score
        ):

            if long_score > short_score:
                decision = "BULLISH BIAS"
                direction = "LONG"

            elif short_score > long_score:
                decision = "BEARISH BIAS"
                direction = "SHORT"

        # --------------------------------------------------
        # 11. Conflict protection
        # --------------------------------------------------

        structure_conflict = (
            (structure_bullish and bearish_tf > bullish_tf)
            or
            (structure_bearish and bullish_tf > bearish_tf)
        )

        if structure_conflict and timeframe_available:
            decision = "WAIT"
            direction = "NONE"
            reasons.append(
                "Decision blocked: structure conflicts with timeframe majority"
            )

        # --------------------------------------------------
        # 12. Weak trend protection
        # --------------------------------------------------

        if adx < self.minimum_adx:
            decision = "WAIT"
            direction = "NONE"
            reasons.append(
                "Decision blocked: weak ADX trend strength"
            )

        # --------------------------------------------------
        # 13. Final result
        # --------------------------------------------------

        return {
            "decision": decision,
            "direction": direction,
            "long_score": round(long_score, 2),
            "short_score": round(short_score, 2),
            "score_difference": round(difference, 2),
            "confidence": confidence,
            "reasons": reasons,
            "status": "PAPER_ANALYSIS_ONLY",
            "educational_only": True
        }
