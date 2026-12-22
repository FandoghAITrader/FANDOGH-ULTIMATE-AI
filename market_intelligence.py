
import pandas as pd
import math


class MarketIntelligence:

    def __init__(
        self,
        lookback=3,
        tolerance=0.0015,
        min_fvg_atr=0.10,
        break_atr=0.05,
        liquidity_lookback=20
    ):
        self.lookback = max(2, int(lookback))
        self.tolerance = float(tolerance)
        self.min_fvg_atr = float(min_fvg_atr)
        self.break_atr = max(0.0, float(break_atr))
        self.liquidity_lookback = max(5, int(liquidity_lookback))

    def analyze(self, candles):

        result = {
            "status": "WAIT",
            "trend": "UNKNOWN",
            "structure": "UNKNOWN",
            "structure_event": "NONE",
            "liquidity_sweep": "NONE",
            "equal_highs": False,
            "equal_lows": False,
            "fvg": "NONE",
            "fvg_size": 0.0,
            "swing_high": None,
            "swing_low": None,
            "atr": None,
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
            data[col] = pd.to_numeric(data[col], errors="coerce")

        data = data.dropna(subset=required).reset_index(drop=True)

        if len(data) < 30:
            result["reasons"].append("INSUFFICIENT_VALID_DATA")
            return result

        invalid = (
            (data["high"] < data["low"])
            | (data["high"] < data["open"])
            | (data["high"] < data["close"])
            | (data["low"] > data["open"])
            | (data["low"] > data["close"])
        )

        data = data.loc[~invalid].reset_index(drop=True)

        if len(data) < 30:
            result["reasons"].append("INVALID_OHLC_DATA")
            return result

        highs = data["high"].to_numpy()
        lows = data["low"].to_numpy()
        closes = data["close"].to_numpy()

        n = len(data)
        current_price = float(closes[-1])

        if current_price <= 0 or not math.isfinite(current_price):
            result["reasons"].append("INVALID_PRICE")
            return result

        previous_close = data["close"].shift(1)

        true_range = pd.concat(
            [
                data["high"] - data["low"],
                (data["high"] - previous_close).abs(),
                (data["low"] - previous_close).abs()
            ],
            axis=1
        ).max(axis=1)

        atr = float(true_range.rolling(14).mean().iloc[-1])

        if not math.isfinite(atr) or atr <= 0:
            result["reasons"].append("INVALID_ATR")
            return result

        result["atr"] = round(atr, 6)

        # Confirmed swing points
        swing_highs = []
        swing_lows = []

        k = self.lookback

        for i in range(k, n - k):

            high_window = highs[i-k:i+k+1]
            low_window = lows[i-k:i+k+1]

            if highs[i] == max(high_window):
                swing_highs.append((i, float(highs[i])))

            if lows[i] == min(low_window):
                swing_lows.append((i, float(lows[i])))

        if swing_highs:
            result["swing_high"] = swing_highs[-1][1]

        if swing_lows:
            result["swing_low"] = swing_lows[-1][1]

        # Trend from confirmed swing progression
        if len(swing_highs) >= 2 and len(swing_lows) >= 2:

            previous_high = swing_highs[-2][1]
            latest_high = swing_highs[-1][1]

            previous_low = swing_lows[-2][1]
            latest_low = swing_lows[-1][1]

            higher_high = latest_high > previous_high
            higher_low = latest_low > previous_low
            lower_high = latest_high < previous_high
            lower_low = latest_low < previous_low

            if higher_high and higher_low:
                result["trend"] = "BULLISH"

            elif lower_high and lower_low:
                result["trend"] = "BEARISH"

            else:
                result["trend"] = "RANGING"

        # Structure break: use the last confirmed swing
        # and require a close beyond an ATR-based buffer.
        buffer = atr * self.break_atr

        previous_swing_high = (
            swing_highs[-1][1] if swing_highs else None
        )

        previous_swing_low = (
            swing_lows[-1][1] if swing_lows else None
        )

        bullish_break = (
            previous_swing_high is not None
            and current_price > previous_swing_high + buffer
        )

        bearish_break = (
            previous_swing_low is not None
            and current_price < previous_swing_low - buffer
        )

        if bullish_break and not bearish_break:

            result["structure"] = "BULLISH_BOS"

            result["structure_event"] = (
                "CHOCH_BULLISH"
                if result["trend"] == "BEARISH"
                else "BOS_BULLISH"
            )

        elif bearish_break and not bullish_break:

            result["structure"] = "BEARISH_BOS"

            result["structure_event"] = (
                "CHOCH_BEARISH"
                if result["trend"] == "BULLISH"
                else "BOS_BEARISH"
            )

        else:
            result["structure"] = result["trend"]

        # Equal highs and lows
        recent_highs = swing_highs[-5:]
        recent_lows = swing_lows[-5:]

        if len(recent_highs) >= 2:

            a = recent_highs[-1][1]
            b = recent_highs[-2][1]

            result["equal_highs"] = (
                abs(a - b) / max(abs(a), 1e-9)
                <= self.tolerance
            )

        if len(recent_lows) >= 2:

            a = recent_lows[-1][1]
            b = recent_lows[-2][1]

            result["equal_lows"] = (
                abs(a - b) / max(abs(a), 1e-9)
                <= self.tolerance
            )

        # Liquidity sweep against recent completed candles
        lookback_start = max(0, n - self.liquidity_lookback - 1)

        reference = data.iloc[lookback_start:-1]

        if not reference.empty:

            reference_high = float(reference["high"].max())
            reference_low = float(reference["low"].min())

            current = data.iloc[-1]

            if (
                current["high"] > reference_high
                and current["close"] < reference_high
            ):
                result["liquidity_sweep"] = "HIGH_SWEEP"

            elif (
                current["low"] < reference_low
                and current["close"] > reference_low
            ):
                result["liquidity_sweep"] = "LOW_SWEEP"

        # FVG: scan recent three-candle patterns
        # and report the newest valid gap.
        scan_start = max(2, n - 20)

        for i in range(scan_start, n):

            candle_1 = data.iloc[i - 2]
            candle_3 = data.iloc[i]

            if candle_3["low"] > candle_1["high"]:

                gap = float(candle_3["low"] - candle_1["high"])

                if gap >= atr * self.min_fvg_atr:
                    result["fvg"] = "BULLISH"
                    result["fvg_size"] = round(gap, 6)

            elif candle_3["high"] < candle_1["low"]:

                gap = float(candle_1["low"] - candle_3["high"])

                if gap >= atr * self.min_fvg_atr:
                    result["fvg"] = "BEARISH"
                    result["fvg_size"] = round(gap, 6)

        # Observations
        result["reasons"].append(
            f"TREND_{result['trend']}"
        )

        result["reasons"].append(
            f"STRUCTURE_{result['structure']}"
        )

        if result["structure_event"] != "NONE":
            result["reasons"].append(result["structure_event"])

        if result["equal_highs"]:
            result["reasons"].append("EQUAL_HIGHS")

        if result["equal_lows"]:
            result["reasons"].append("EQUAL_LOWS")

        if result["liquidity_sweep"] != "NONE":
            result["reasons"].append(result["liquidity_sweep"])

        if result["fvg"] != "NONE":
            result["reasons"].append(f"FVG_{result['fvg']}")

        result["status"] = "OK"

        return result
