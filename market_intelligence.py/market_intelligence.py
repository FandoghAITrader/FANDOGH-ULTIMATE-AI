import pandas as pd


class MarketIntelligence:

    def __init__(self, lookback=3, tolerance=0.0015):
        self.lookback = lookback
        self.tolerance = tolerance

    def analyze(self, candles):

        result = {
            "status": "WAIT",
            "trend": "UNKNOWN",
            "structure": "UNKNOWN",
            "liquidity_sweep": "NONE",
            "equal_highs": False,
            "equal_lows": False,
            "fvg": "NONE",
            "swing_high": None,
            "swing_low": None,
            "reasons": []
        }

        if not isinstance(candles, pd.DataFrame):
            result["reasons"].append("INVALID_CANDLE_DATA")
            return result

        required = ["open", "high", "low", "close"]

        if any(col not in candles.columns for col in required):
            result["reasons"].append("MISSING_COLUMNS")
            return result

        data = candles.copy()

        if len(data) < 30:
            result["reasons"].append("INSUFFICIENT_DATA")
            return result

        for col in required:
            data[col] = pd.to_numeric(
                data[col], errors="coerce"
            )

        data = data.dropna(
            subset=required
        ).reset_index(drop=True)

        if len(data) < 30:
            result["reasons"].append(
                "INSUFFICIENT_VALID_DATA"
            )
            return result

        highs = data["high"].to_numpy()
        lows = data["low"].to_numpy()
        closes = data["close"].to_numpy()

        n = len(data)
        current_price = float(closes[-1])

        swing_highs = []
        swing_lows = []

        k = self.lookback

        for i in range(k, n - k):

            if highs[i] == max(highs[i-k:i+k+1]):
                swing_highs.append(
                    (i, float(highs[i]))
                )

            if lows[i] == min(lows[i-k:i+k+1]):
                swing_lows.append(
                    (i, float(lows[i]))
                )

        if swing_highs:
            result["swing_high"] = swing_highs[-1][1]

        if swing_lows:
            result["swing_low"] = swing_lows[-1][1]

        if len(swing_highs) >= 2 and len(swing_lows) >= 2:

            previous_high = swing_highs[-2][1]
            latest_high = swing_highs[-1][1]

            previous_low = swing_lows[-2][1]
            latest_low = swing_lows[-1][1]

            if (
                latest_high > previous_high
                and latest_low > previous_low
            ):
                result["trend"] = "BULLISH"

            elif (
                latest_high < previous_high
                and latest_low < previous_low
            ):
                result["trend"] = "BEARISH"

            else:
                result["trend"] = "RANGING"

        if swing_highs:
            last_high = swing_highs[-1][1]

            if current_price > last_high:
                result["structure"] = "BULLISH_BOS"

        if swing_lows:
            last_low = swing_lows[-1][1]

            if current_price < last_low:
                result["structure"] = "BEARISH_BOS"

        if result["structure"] == "UNKNOWN":
            result["structure"] = result["trend"]

        if len(swing_highs) >= 2:

            a = swing_highs[-1][1]
            b = swing_highs[-2][1]

            if abs(a - b) / max(abs(a), 1e-9) <= self.tolerance:
                result["equal_highs"] = True

        if len(swing_lows) >= 2:

            a = swing_lows[-1][1]
            b = swing_lows[-2][1]

            if abs(a - b) / max(abs(a), 1e-9) <= self.tolerance:
                result["equal_lows"] = True

        previous = data.iloc[-2]
        current = data.iloc[-1]

        if (
            current["high"] > previous["high"]
            and current["close"] < previous["high"]
        ):
            result["liquidity_sweep"] = "HIGH_SWEEP"

        elif (
            current["low"] < previous["low"]
            and current["close"] > previous["low"]
        ):
            result["liquidity_sweep"] = "LOW_SWEEP"

        candle_1 = data.iloc[-3]
        candle_3 = data.iloc[-1]

        if candle_3["low"] > candle_1["high"]:
            result["fvg"] = "BULLISH"

        elif candle_3["high"] < candle_1["low"]:
            result["fvg"] = "BEARISH"

        result["reasons"].append(
            f"TREND_{result['trend']}"
        )

        result["reasons"].append(
            f"STRUCTURE_{result['structure']}"
        )

        if result["equal_highs"]:
            result["reasons"].append("EQUAL_HIGHS")

        if result["equal_lows"]:
            result["reasons"].append("EQUAL_LOWS")

        if result["liquidity_sweep"] != "NONE":
            result["reasons"].append(
                result["liquidity_sweep"]
            )

        if result["fvg"] != "NONE":
            result["reasons"].append(
                f"FVG_{result['fvg']}"
            )

        result["status"] = "OK"

        return result
