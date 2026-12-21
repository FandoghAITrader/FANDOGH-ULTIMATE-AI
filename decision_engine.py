
class DecisionEngine:
    """
    FANDOGH ULTIMATE AI PRO
    Educational multi-factor paper decision engine.
    No live trading or order execution.
    """

    def analyze(
        self,
        indicators=None,
        strategy=None,
        market_structure=None,
        liquidity=None,
        order_blocks=None,
        multi_timeframe=None
    ):
        indicators = indicators or {}
        strategy = strategy or {}
        market_structure = market_structure or {}
        liquidity = liquidity or {}
        order_blocks = order_blocks or {}
        multi_timeframe = multi_timeframe or {}

        long_score = 0.0
        short_score = 0.0
        reasons = []

        def number(data, key, default=0.0):
            try:
                value = float(data.get(key, default))
                if value != value or abs(value) == float("inf"):
                    return default
                return value
            except (TypeError, ValueError, OverflowError):
                return default

        def text(data, key, default="UNKNOWN"):
            value = data.get(key, default)
            return str(value or default).upper()

        # 1. Strategy votes
        long_votes = number(strategy, "long_votes")
        short_votes = number(strategy, "short_votes")

        long_score += long_votes * 2
        short_score += short_votes * 2

        # 2. Trend strength and EMA alignment
        adx = number(indicators, "adx")
        ema20 = number(indicators, "ema20")
        ema50 = number(indicators, "ema50")
        ema200 = number(indicators, "ema200")
        price = number(indicators, "price")

        if adx >= 25:
            if ema20 > ema50 > ema200:
                long_score += 3
                reasons.append("Strong bullish EMA alignment")
            elif ema20 < ema50 < ema200:
                short_score += 3
                reasons.append("Strong bearish EMA alignment")
        elif adx < 15:
            reasons.append("Weak trend strength: ranging conditions possible")

        if price > 0 and ema200 > 0:
            if price > ema200:
                long_score += 1
                reasons.append("Price above EMA200")
            elif price < ema200:
                short_score += 1
                reasons.append("Price below EMA200")

        # 3. Momentum
        rsi = number(indicators, "rsi")
        macd = number(indicators, "macd_histogram")

        if rsi >= 55 and macd > 0:
            long_score += 2
            reasons.append("Bullish momentum confirmation")
        elif rsi <= 45 and macd < 0:
            short_score += 2
            reasons.append("Bearish momentum confirmation")

        # 4. Market structure
        structure = text(market_structure, "structure")
        trend = text(market_structure, "market_trend")
        event = text(market_structure, "structure_event", "NONE")

        structure_bullish = (
            "BULLISH" in structure
            or "UPTREND" in trend
            or "BULLISH" in event
        )

        structure_bearish = (
            "BEARISH" in structure
            or "DOWNTREND" in trend
            or "BEARISH" in event
        )

        if structure_bullish and not structure_bearish:
            long_score += 2
            reasons.append("Bullish market structure context")
        elif structure_bearish and not structure_bullish:
            short_score += 2
            reasons.append("Bearish market structure context")
        elif structure_bullish and structure_bearish:
            reasons.append("Conflicting market structure observations")

        # 5. BOS and CHOCH events
        if "BULLISH_BOS" in event:
            long_score += 1
            reasons.append("Bullish BOS observation")
        elif "BEARISH_BOS" in event:
            short_score += 1
            reasons.append("Bearish BOS observation")
        elif "BULLISH_CHOCH" in event:
            reasons.append("Potential bullish CHOCH; confirmation required")
        elif "BEARISH_CHOCH" in event:
            reasons.append("Potential bearish CHOCH; confirmation required")

        # 6. Liquidity sweep observations
        sweep = text(market_structure, "liquidity_sweep", "NONE")

        if sweep in ("NONE", "UNKNOWN"):
            sweep = text(liquidity, "sweep", "NONE")

        buy_sweep = liquidity.get("buy_side_sweep", False)
        sell_sweep = liquidity.get("sell_side_sweep", False)

        if "LOW_SWEEP" in sweep or sell_sweep is True:
            reasons.append(
                "Sell-side liquidity sweep observed; bullish confirmation required"
            )

        if "HIGH_SWEEP" in sweep or buy_sweep is True:
            reasons.append(
                "Buy-side liquidity sweep observed; bearish confirmation required"
            )

        if (
            liquidity.get("equal_highs") is True
            or market_structure.get("equal_highs") is True
        ):
            reasons.append("Equal highs indicate potential buy-side liquidity")

        if (
            liquidity.get("equal_lows") is True
            or market_structure.get("equal_lows") is True
        ):
            reasons.append("Equal lows indicate potential sell-side liquidity")

        # 7. Order block context
        demand = order_blocks.get("nearest_demand")
        supply = order_blocks.get("nearest_supply")

        if isinstance(demand, dict):
            low = number(demand, "low")
            high = number(demand, "high")

            if price > 0 and low > 0 and high >= low:
                if low <= price <= high:
                    reasons.append("Price is inside demand candidate zone")
                elif price > high:
                    reasons.append("Demand candidate zone below current price")

        if isinstance(supply, dict):
            low = number(supply, "low")
            high = number(supply, "high")

            if price > 0 and low > 0 and high >= low:
                if low <= price <= high:
                    reasons.append("Price is inside supply candidate zone")
                elif price < low:
                    reasons.append("Supply candidate zone above current price")

        # 8. Multi-timeframe confirmation
        alignment = text(multi_timeframe, "alignment")
        overall = text(multi_timeframe, "overall_trend")

        bullish_tf = number(multi_timeframe, "bullish_timeframes")
        bearish_tf = number(multi_timeframe, "bearish_timeframes")
        neutral_tf = number(multi_timeframe, "neutral_timeframes")

        if alignment in ("BULLISH", "FULL_BULLISH") or overall == "BULLISH":
            long_score += 3
            reasons.append("Bullish multi-timeframe confirmation")

        elif alignment in ("BEARISH", "FULL_BEARISH") or overall == "BEARISH":
            short_score += 3
            reasons.append("Bearish multi-timeframe confirmation")

        elif bullish_tf > bearish_tf:
            long_score += 1
            reasons.append("Partial bullish timeframe majority")

        elif bearish_tf > bullish_tf:
            short_score += 1
            reasons.append("Partial bearish timeframe majority")

        else:
            reasons.append("Multi-timeframe confirmation is balanced or unavailable")

        if neutral_tf > 0:
            reasons.append(
                f"{int(neutral_tf)} neutral timeframe(s) detected"
            )

        # 9. Preliminary scoring
        difference = abs(long_score - short_score)
        total = long_score + short_score

        confidence = (
            round(max(long_score, short_score) / total * 100, 1)
            if total > 0 else 0
        )

        decision = "WAIT"
        direction = "NONE"

        if difference >= 5 and max(long_score, short_score) >= 8:
            if long_score > short_score:
                decision = "BULLISH BIAS"
                direction = "LONG"
            else:
                decision = "BEARISH BIAS"
                direction = "SHORT"

        # 10. Conflict protection
        structure_conflict = (
            (structure_bullish and bearish_tf > bullish_tf)
            or
            (structure_bearish and bullish_tf > bearish_tf)
        )

        if structure_conflict:
            decision = "WAIT"
            direction = "NONE"
            reasons.append(
                "Decision blocked: structure conflicts with timeframe majority"
            )

        # 11. Weak trend protection
        if adx < 15:
            decision = "WAIT"
            direction = "NONE"
            reasons.append(
                "Decision blocked: ADX indicates weak trend strength"
            )

        # 12. Data availability protection
        if price <= 0 or ema20 <= 0 or ema50 <= 0:
            decision = "WAIT"
            direction = "NONE"
            reasons.append("Decision blocked: essential indicator data unavailable")

        return {
            "decision": decision,
            "direction": direction,
            "long_score": round(long_score, 2),
            "short_score": round(short_score, 2),
            "score_difference": round(difference, 2),
            "confidence": confidence,
            "reasons": reasons,
            "status": "PAPER_ANALYSIS_ONLY"
        }
