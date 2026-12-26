
import math
import pandas as pd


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

    @staticmethod
    def classify_swing_trend(
        previous_high,
        latest_high,
        previous_low,
        latest_low,
        atr,
        range_tolerance_atr=0.5,
    ):
        """
        Separate a genuinely compressed range from mixed swing progression.

        Mixed higher-high/lower-low combinations are transitional/unclear
        structure, not proof that price is ranging. Only classify a range
        when both recent swing boundaries remain close relative to ATR.
        """
        values = (
            previous_high, latest_high,
            previous_low, latest_low, atr,
            range_tolerance_atr,
        )
        if any(
            not math.isfinite(float(value))
            for value in values
        ) or atr <= 0 or range_tolerance_atr < 0:
            raise ValueError("Invalid swing values for trend classification")

        higher_high = latest_high > previous_high
        higher_low = latest_low > previous_low
        lower_high = latest_high < previous_high
        lower_low = latest_low < previous_low

        high_change = abs(latest_high - previous_high)
        low_change = abs(latest_low - previous_low)
        if (
            high_change <= atr * range_tolerance_atr
            and low_change <= atr * range_tolerance_atr
        ):
            return "RANGING"

        if higher_high and higher_low:
            return "BULLISH"
        if lower_high and lower_low:
            return "BEARISH"

        return "MIXED"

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

        # 1. Input validation

        if not isinstance(candles, pd.DataFrame):
            result["reasons"].append("INVALID_CANDLE_DATA")
            return result

        data = candles.copy()
        data.columns = [
            str(column).strip().lower()
            for column in data.columns
        ]

        required = ["open", "high", "low", "close"]

        if any(col not in data.columns for col in required):
            result["reasons"].append("MISSING_COLUMNS")
            return result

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

        values = data[required].to_numpy().flatten()

        if not all(
            math.isfinite(float(value))
            for value in values
        ):
            result["reasons"].append("NON_FINITE_OHLC")
            return result

        invalid = (
            (data["high"] < data["low"])
            | (data["high"] < data["open"])
            | (data["high"] < data["close"])
            | (data["low"] > data["open"])
            | (data["low"] > data["close"])
            | (data["low"] <= 0)
        )

        data = data.loc[~invalid].reset_index(drop=True)

        if len(data) < 30:
            result["reasons"].append("INVALID_OHLC_DATA")
            return result

        highs = data["high"].to_numpy(dtype=float)
        lows = data["low"].to_numpy(dtype=float)
        closes = data["close"].to_numpy(dtype=float)

        n = len(data)
        current_price = float(closes[-1])
        previous_price = float(closes[-2])

        if (
            current_price <= 0
            or not math.isfinite(current_price)
        ):
            result["reasons"].append("INVALID_PRICE")
            return result

        # 2. ATR

        previous_close = data["close"].shift(1)

        true_range = pd.concat(
            [
                data["high"] - data["low"],
                (data["high"] - previous_close).abs(),
                (data["low"] - previous_close).abs()
            ],
            axis=1
        ).max(axis=1)

        atr = float(
            true_range.rolling(14).mean().iloc[-1]
        )

        if not math.isfinite(atr) or atr <= 0:
            result["reasons"].append("INVALID_ATR")
            return result

        result["atr"] = round(atr, 6)

        # 3. Confirmed swing points
        # The newest lookback candles are excluded because
        # they do not yet have enough candles for confirmation.

        swing_highs = []
        swing_lows = []

        k = self.lookback

        for i in range(k, n - k):

            high_window = highs[i-k:i+k+1]
            low_window = lows[i-k:i+k+1]

            if highs[i] == max(high_window):
                swing_highs.append(
                    (i, float(highs[i]))
                )

            if lows[i] == min(low_window):
                swing_lows.append(
                    (i, float(lows[i]))
                )

        if swing_highs:
            result["swing_high"] = swing_highs[-1][1]

        if swing_lows:
            result["swing_low"] = swing_lows[-1][1]

        # 4. Trend from swing progression

        if len(swing_highs) >= 2 and len(swing_lows) >= 2:

            previous_high = swing_highs[-2][1]
            latest_high = swing_highs[-1][1]

            previous_low = swing_lows[-2][1]
            latest_low = swing_lows[-1][1]

            result["trend"] = self.classify_swing_trend(
                previous_high,
                latest_high,
                previous_low,
                latest_low,
                atr,
            )

        # 5. BOS and CHOCH
        # A break is counted only when the close crosses
        # a previously confirmed swing level.

        buffer = atr * self.break_atr

        previous_swing_high = (
            swing_highs[-1][1]
            if swing_highs else None
        )

        previous_swing_low = (
            swing_lows[-1][1]
            if swing_lows else None
        )

        bullish_break = (
            previous_swing_high is not None
            and previous_price <= previous_swing_high + buffer
            and current_price > previous_swing_high + buffer
        )

        bearish_break = (
            previous_swing_low is not None
            and previous_price >= previous_swing_low - buffer
            and current_price < previous_swing_low - buffer
        )

        if bullish_break and not bearish_break:

            result["structure"] = "BULLISH_BOS"

            if result["trend"] == "BEARISH":
                result["structure_event"] = "CHOCH_BULLISH"
            else:
                result["structure_event"] = "BOS_BULLISH"

        elif bearish_break and not bullish_break:

            result["structure"] = "BEARISH_BOS"

            if result["trend"] == "BULLISH":
                result["structure_event"] = "CHOCH_BEARISH"
            else:
                result["structure_event"] = "BOS_BEARISH"

        else:
            result["structure"] = result["trend"]

        # 6. Equal highs and equal lows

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

        # 7. Liquidity sweep
        # HIGH_SWEEP: price takes previous highs but closes below.
        # LOW_SWEEP: price takes previous lows but closes above.

        lookback_start = max(
            0, n - self.liquidity_lookback - 1
        )

        reference = data.iloc[lookback_start:-1]

        if not reference.empty:

            reference_high = float(
                reference["high"].max()
            )

            reference_low = float(
                reference["low"].min()
            )

            current = data.iloc[-1]

            high_sweep = (
                float(current["high"]) > reference_high
                and current_price < reference_high
            )

            low_sweep = (
                float(current["low"]) < reference_low
                and current_price > reference_low
            )

            if high_sweep and not low_sweep:
                result["liquidity_sweep"] = "HIGH_SWEEP"

            elif low_sweep and not high_sweep:
                result["liquidity_sweep"] = "LOW_SWEEP"

            elif high_sweep and low_sweep:
                result["liquidity_sweep"] = "BOTH_SWEEP"

        # 8. Fair Value Gap
        # Keep the newest valid three-candle gap.

        scan_start = max(2, n - 20)

        for i in range(scan_start, n):

            candle_1 = data.iloc[i - 2]
            candle_3 = data.iloc[i]

            if candle_3["low"] > candle_1["high"]:

                gap = float(
                    candle_3["low"] - candle_1["high"]
                )

                if gap >= atr * self.min_fvg_atr:
                    result["fvg"] = "BULLISH"
                    result["fvg_size"] = round(gap, 6)

            elif candle_3["high"] < candle_1["low"]:

                gap = float(
                    candle_1["low"] - candle_3["high"]
                )

                if gap >= atr * self.min_fvg_atr:
                    result["fvg"] = "BEARISH"
                    result["fvg_size"] = round(gap, 6)

        # 9. Observations

        result["reasons"].append(
            f"TREND_{result['trend']}"
        )

        result["reasons"].append(
            f"STRUCTURE_{result['structure']}"
        )

        if result["structure_event"] != "NONE":
            result["reasons"].append(
                result["structure_event"]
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
