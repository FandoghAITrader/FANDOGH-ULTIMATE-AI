
import math
import logging


logger = logging.getLogger("FANDOGH_DECISION_ENGINE")


class DecisionEngine:
    """
    FANDOGH ULTIMATE AI PRO

    Conservative multi-factor educational paper decision engine.
    No live trading or order execution.

    Confidence is a score-balance indicator,
    NOT a probability of success.
    """

    def __init__(
        self,
        minimum_score=8.0,
        minimum_difference=5.0,
        minimum_adx=15.0,
        minimum_valid_timeframes=3
    ):
        self.minimum_score = float(minimum_score)
        self.minimum_difference = float(minimum_difference)
        self.minimum_adx = float(minimum_adx)
        self.minimum_valid_timeframes = int(
            minimum_valid_timeframes
        )

        if not all(
            math.isfinite(x) and x >= 0
            for x in (
                self.minimum_score,
                self.minimum_difference,
                self.minimum_adx
            )
        ):
            raise ValueError("Invalid decision thresholds")

        if not 1 <= self.minimum_valid_timeframes <= 4:
            raise ValueError("Invalid timeframe requirement")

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

    @staticmethod
    def result(
        decision,
        direction,
        long_score,
        short_score,
        reasons,
        status
    ):
        total = long_score + short_score
        difference = abs(long_score - short_score)

        confidence = (
            round(
                max(long_score, short_score) / total * 100,
                1
            )
            if total > 0 else 0.0
        )

        return {
            "decision": decision,
            "direction": direction,
            "long_score": round(long_score, 2),
            "short_score": round(short_score, 2),
            "score_difference": round(difference, 2),
            "confidence": confidence,
            "confidence_type": "SCORE_BALANCE_NOT_PROBABILITY",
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

        # 1. Essential data

        price = self.number(indicators, "price")
        ema20 = self.number(indicators, "ema20")
        ema50 = self.number(indicators, "ema50")
        ema200 = self.number(indicators, "ema200")

        adx_available = (
            isinstance(indicators, dict)
            and "adx" in indicators
            and indicators.get("adx") is not None
        )

        adx = self.number(indicators, "adx", -1)
        rsi = self.number(indicators, "rsi", -1)
        macd = self.number(indicators, "macd_histogram")

        essential_valid = all(
            value > 0
            for value in (price, ema20, ema50, ema200)
        )

        if not essential_valid:
            return self.result(
                "WAIT",
                "NONE",
                0,
                0,
                ["Essential indicator data unavailable"],
                "INVALID_DATA"
            )

        if not adx_available or not 0 <= adx <= 100:
            return self.result(
                "WAIT",
                "NONE",
                0,
                0,
                ["ADX data missing or invalid"],
                "INVALID_ADX"
            )

        if rsi < 0 or rsi > 100:
            return self.result(
                "WAIT",
                "NONE",
                0,
                0,
                ["RSI data missing or invalid"],
                "INVALID_RSI"
            )

        # 2. Strategy votes

        long_votes = min(
            5, max(0, self.number(strategy, "long_votes"))
        )

        short_votes = min(
            5, max(0, self.number(strategy, "short_votes"))
        )

        long_score += long_votes * 2
        short_score += short_votes * 2

        if long_votes > short_votes:
            reasons.append("Strategy votes favor bullish direction")
        elif short_votes > long_votes:
            reasons.append("Strategy votes favor bearish direction")
        else:
            reasons.append("Strategy votes are balanced")

        # 3. EMA trend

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
            reasons.append("Trend strength is weak")

        if price > ema200:
            long_score += 1
            reasons.append("Price above EMA200")

        elif price < ema200:
            short_score += 1
            reasons.append("Price below EMA200")

        # 4. Momentum

        bullish_momentum = rsi >= 55 and macd > 0
        bearish_momentum = rsi <= 45 and macd < 0

        if bullish_momentum:
            long_score += 2
            reasons.append("Bullish momentum confirmed")

        elif bearish_momentum:
            short_score += 2
            reasons.append("Bearish momentum confirmed")

        else:
            reasons.append("Momentum confirmation is mixed")

        # 5. Market structure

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

        # 6. BOS and CHOCH

        if "BULLISH_BOS" in event:
            long_score += 1
            reasons.append("Bullish BOS observed")

        elif "BEARISH_BOS" in event:
            short_score += 1
            reasons.append("Bearish BOS observed")

        elif "BULLISH_CHOCH" in event:
            reasons.append("Potential bullish CHOCH")

        elif "BEARISH_CHOCH" in event:
            reasons.append("Potential bearish CHOCH")

        # 7. Liquidity observations

        sweep = self.text(
            market_structure, "liquidity_sweep", "NONE"
        )

        if sweep in ("NONE", "UNKNOWN"):
            sweep = self.text(
                liquidity, "sweep", "NONE"
            )

        if (
            "LOW_SWEEP" in sweep
            or self.flag(liquidity, "sell_side_sweep")
        ):
            reasons.append("Sell-side liquidity sweep observed")

        if (
            "HIGH_SWEEP" in sweep
            or self.flag(liquidity, "buy_side_sweep")
        ):
            reasons.append("Buy-side liquidity sweep observed")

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

        # 8. Order block context

        demand = order_blocks.get("nearest_demand")
        supply = order_blocks.get("nearest_supply")

        for zone, label in (
            (demand, "demand"),
            (supply, "supply")
        ):
            if isinstance(zone, dict):
                low = self.number(zone, "low")
                high = self.number(zone, "high")

                if low > 0 and high >= low:
                    if low <= price <= high:
                        reasons.append(
                            f"Price inside {label} candidate zone"
                        )

        # 9. Multi-timeframe analysis

        alignment = self.text(
            multi_timeframe, "alignment"
        )

        overall = self.text(
            multi_timeframe, "overall_trend"
        )

        timeframe_results = multi_timeframe.get(
            "timeframes", {}
        )

        bullish_tf = 0
        bearish_tf = 0
        neutral_tf = 0
        valid_tf = 0

        if isinstance(timeframe_results, dict):

            for item in timeframe_results.values():

                if not isinstance(item, dict):
                    continue

                tf_trend = self.text(item, "trend")

                if tf_trend not in (
                    "BULLISH", "BEARISH", "NEUTRAL"
                ):
                    continue

                valid_tf += 1

                if tf_trend == "BULLISH":
                    bullish_tf += 1

                elif tf_trend == "BEARISH":
                    bearish_tf += 1

                else:
                    neutral_tf += 1

        timeframe_available = (
            multi_timeframe.get("status") in ("OK", "PARTIAL")
            and valid_tf >= self.minimum_valid_timeframes
        )

        if timeframe_available:

            if bullish_tf >= 3 and bullish_tf > bearish_tf:
                long_score += 3
                reasons.append(
                    "Strong bullish multi-timeframe agreement"
                )

            elif bearish_tf >= 3 and bearish_tf > bullish_tf:
                short_score += 3
                reasons.append(
                    "Strong bearish multi-timeframe agreement"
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
                "Insufficient valid multi-timeframe data"
            )

        if neutral_tf > 0:
            reasons.append(
                f"{neutral_tf} neutral timeframe(s)"
            )

        # 10. Preliminary decision

        difference = abs(long_score - short_score)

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

        # 11. Structure / timeframe conflict

        structure_conflict = (
            timeframe_available
            and (
                (structure_bullish and bearish_tf > bullish_tf)
                or
                (structure_bearish and bullish_tf > bearish_tf)
            )
        )

        if structure_conflict:
            decision = "WAIT"
            direction = "NONE"
            reasons.append(
                "Blocked: market structure conflicts with timeframes"
            )

        # 12. Opposing momentum protection

        if direction == "LONG" and bearish_momentum:
            decision = "WAIT"
            direction = "NONE"
            reasons.append(
                "Blocked: momentum opposes bullish decision"
            )

        elif direction == "SHORT" and bullish_momentum:
            decision = "WAIT"
            direction = "NONE"
            reasons.append(
                "Blocked: momentum opposes bearish decision"
            )

        # 13. Weak ADX protection

        if adx < self.minimum_adx:
            decision = "WAIT"
            direction = "NONE"
            reasons.append(
                "Blocked: ADX below minimum trend-strength threshold"
            )

        # 14. Final result

        status = (
            "PAPER_SIGNAL_CANDIDATE"
            if direction in ("LONG", "SHORT")
            else "PAPER_WAIT"
        )

        return self.result(
            decision,
            direction,
            long_score,
            short_score,
            reasons,
            status
        )
