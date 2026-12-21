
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
                value = float(data.get(key, default))
                return value if value == value else default
            except (TypeError, ValueError):
                return default

        # 1. Strategy votes
        long_votes = number(strategy, "long_votes")
        short_votes = number(strategy, "short_votes")

        long_score += long_votes * 2
        short_score += short_votes * 2

        # 2. Trend and EMA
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
            reasons.append(
                "Weak trend strength: ranging conditions possible"
            )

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

        # 5. Liquidity observations
        sweep = str(
            market_structure.get("liquidity_sweep", "")
        ).upper()

        if not sweep:
            sweep = str(liquidity.get("sweep", "")).upper()

        if "LOW_SWEEP" in sweep:
            reasons.append(
                "Low-side liquidity sweep detected; confirmation required"
            )
        elif "HIGH_SWEEP" in sweep:
            reasons.append(
                "High-side liquidity sweep detected; confirmation required"
            )

        # 6. Order block context
        if order_blocks.get("nearest_demand"):
            reasons.append("Demand order block available for context")

        if order_blocks.get("nearest_supply"):
            reasons.append("Supply order block available for context")

        # 7. Multi-timeframe analysis
        alignment = str(
            multi_timeframe.get("alignment", "")
        ).upper()

        bullish_tf = number(
            multi_timeframe, "bullish_timeframes"
        )
        bearish_tf = number(
            multi_timeframe, "bearish_timeframes"
        )
        neutral_tf = number(
            multi_timeframe, "neutral_timeframes"
        )

        if alignment in ("BULLISH", "FULL_BULLISH"):
            long_score += 3
            reasons.append("Full bullish multi-timeframe alignment")

        elif alignment in ("BEARISH", "FULL_BEARISH"):
            short_score += 3
            reasons.append("Full bearish multi-timeframe alignment")

        elif bullish_tf > bearish_tf:
            long_score += 1
            reasons.append("Partial bullish timeframe majority")

        elif bearish_tf > bullish_tf:
            short_score += 1
            reasons.append("Partial bearish timeframe majority")

        else:
            reasons.append(
                "Multi-timeframe confirmation unavailable or balanced"
            )

        if neutral_tf > 0:
            reasons.append(
                f"{int(neutral_tf)} neutral timeframe(s) detected"
            )

        # 8. Final decision
        difference = abs(long_score - short_score)
        total = long_score + short_score

        if total > 0:
            confidence = round(
                max(long_score, short_score) / total * 100,
                1
            )
        else:
            confidence = 0

        decision = "WAIT"
        direction = "NONE"

        if (
            difference >= 5
            and max(long_score, short_score) >= 8
        ):
            if long_score > short_score:
                decision = "BULLISH BIAS"
                direction = "LONG"
            else:
                decision = "BEARISH BIAS"
                direction = "SHORT"

        # Conflicting market evidence blocks directional bias
        if (
            ("BULLISH" in structure and bearish_tf > bullish_tf)
            or
            ("BEARISH" in structure and bullish_tf > bearish_tf)
        ):
            decision = "WAIT"
            direction = "NONE"
            reasons.append(
                "Decision blocked: market structure conflicts with timeframe majority"
            )

        # Weak trend blocks directional bias
        if adx < 15:
            decision = "WAIT"
            direction = "NONE"
            reasons.append(
                "Decision blocked: ADX indicates weak trend"
            )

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
