
class DecisionEngine:
    """
    FANDOGH ULTIMATE AI
    Educational paper decision engine.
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

        def number(data, key, default=0):
            try:
                return float(data.get(key, default))
            except (TypeError, ValueError):
                return default

        # 1. Strategy agreement
        long_votes = number(strategy, "long_votes")
        short_votes = number(strategy, "short_votes")

        long_score += long_votes * 2
        short_score += short_votes * 2

        # 2. Trend strength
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
        structure = str(
            market_structure.get("structure", "")
        ).upper()

        trend = str(
            market_structure.get("market_trend", "")
        ).upper()

        if "BULLISH" in structure or "UPTREND" in trend:
            long_score += 2
            reasons.append("Bullish market structure")
        elif "BEARISH" in structure or "DOWNTREND" in trend:
            short_score += 2
            reasons.append("Bearish market structure")
        elif "RANGING" in structure or "RANGING" in trend:
            reasons.append("Market structure is ranging")

        # 5. Liquidity sweep: observation only, not a trade trigger
        sweep = str(
            market_structure.get("liquidity_sweep", "")
        ).upper()

        if not sweep:
            sweep = str(liquidity.get("sweep", "")).upper()

        if "LOW_SWEEP" in sweep:
            reasons.append("Low-side liquidity sweep detected; confirmation required")
        elif "HIGH_SWEEP" in sweep:
            reasons.append("High-side liquidity sweep detected; confirmation required")

        # 6. Order block context
        demand = order_blocks.get("nearest_demand")
        supply = order_blocks.get("nearest_supply")

        if demand:
            reasons.append("Demand order block available for context")
        if supply:
            reasons.append("Supply order block available for context")

        # 7. Multi-timeframe agreement
        alignment = str(
            multi_timeframe.get("alignment", "")
        ).upper()

        if alignment in ("BULLISH", "FULL_BULLISH"):
            long_score += 3
            reasons.append("Multi-timeframe bullish alignment")
        elif alignment in ("BEARISH", "FULL_BEARISH"):
            short_score += 3
            reasons.append("Multi-timeframe bearish alignment")
        else:
            reasons.append("Multi-timeframe confirmation unavailable or mixed")

        # 8. Final decision
        difference = abs(long_score - short_score)
        total = long_score + short_score

        if total == 0:
            confidence = 0
        else:
            confidence = round(
                (max(long_score, short_score) / total) * 100,
                1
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

        if adx < 15:
            decision = "WAIT"
            direction = "NONE"
            reasons.append("Decision blocked: ADX indicates weak trend")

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
