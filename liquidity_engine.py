
import pandas as pd


class LiquidityEngine:

    def __init__(
        self,
        tolerance=0.0015,
        swing_window=3,
        liquidity_lookback=30
    ):
        self.tolerance = tolerance
        self.swing_window = swing_window
        self.liquidity_lookback = liquidity_lookback

    def analyze(self, candles):

        try:
            df = pd.DataFrame(candles).copy()
        except Exception:
            return self.empty_result("Invalid candle data")

        required = ["high", "low", "close"]

        if any(col not in df.columns for col in required):
            return self.empty_result("Missing OHLC columns")

        for col in required:
            df[col] = pd.to_numeric(df[col], errors="coerce")

        df = df.dropna(subset=required).reset_index(drop=True)

        if len(df) < 30:
            return self.empty_result("Insufficient candles")

        if (df["high"] < df["low"]).any():
            return self.empty_result("Invalid OHLC values")

        highs = df["high"]
        lows = df["low"]
        close = df["close"]

        w = self.swing_window

        swing_highs = []
        swing_lows = []

        # Identify confirmed historical swing points.
        for i in range(w, len(df) - w):

            high_window = highs.iloc[i-w:i+w+1]
            low_window = lows.iloc[i-w:i+w+1]

            if highs.iloc[i] == high_window.max():
                swing_highs.append({
                    "index": i,
                    "price": float(highs.iloc[i])
                })

            if lows.iloc[i] == low_window.min():
                swing_lows.append({
                    "index": i,
                    "price": float(lows.iloc[i])
                })

        high_values = [x["price"] for x in swing_highs]
        low_values = [x["price"] for x in swing_lows]

        equal_highs = self.find_equal_levels(high_values)
        equal_lows = self.find_equal_levels(low_values)

        # The latest candle is treated as the candle being evaluated.
        current_high = float(highs.iloc[-1])
        current_low = float(lows.iloc[-1])
        current_close = float(close.iloc[-1])

        # Only use historical swing levels before the current candle.
        start_index = max(
            0,
            len(df) - self.liquidity_lookback - 1
        )

        recent_highs = [
            x["price"]
            for x in swing_highs
            if start_index <= x["index"] < len(df) - 1
        ]

        recent_lows = [
            x["price"]
            for x in swing_lows
            if start_index <= x["index"] < len(df) - 1
        ]

        # Fallback if no confirmed swing exists in the lookback.
        if not recent_highs:
            recent_highs = [float(highs.iloc[-2])]

        if not recent_lows:
            recent_lows = [float(lows.iloc[-2])]

        # A sweep requires a wick beyond a previous level
        # and a close back on the opposite side.
        buy_sweep_levels = [
            level for level in recent_highs
            if current_high > level and current_close < level
        ]

        sell_sweep_levels = [
            level for level in recent_lows
            if current_low < level and current_close > level
        ]

        buy_side_sweep = bool(buy_sweep_levels)
        sell_side_sweep = bool(sell_sweep_levels)

        if buy_side_sweep and sell_side_sweep:
            sweep = "BOTH_SIDES_SWEEP"

        elif buy_side_sweep:
            sweep = "BUY_SIDE_SWEEP"

        elif sell_side_sweep:
            sweep = "SELL_SIDE_SWEEP"

        else:
            sweep = "NONE"

        # Volume expansion check.
        volume_expansion = False

        if "volume" in df.columns:

            volume = pd.to_numeric(
                df["volume"],
                errors="coerce"
            )

            average_volume = volume.iloc[-21:-1].mean()
            current_volume = volume.iloc[-1]

            if (
                pd.notna(average_volume)
                and pd.notna(current_volume)
                and average_volume > 0
            ):
                volume_expansion = (
                    current_volume > average_volume * 1.5
                )

        return {
            "status": "OK",

            "buy_side_liquidity": equal_highs,
            "sell_side_liquidity": equal_lows,

            "equal_highs": bool(equal_highs),
            "equal_lows": bool(equal_lows),

            "buy_side_sweep": buy_side_sweep,
            "sell_side_sweep": sell_side_sweep,

            "liquidity_sweep": sweep,

            "buy_sweep_levels": buy_sweep_levels,
            "sell_sweep_levels": sell_sweep_levels,

            "volume_expansion": bool(volume_expansion),

            "reasons": self.build_reasons(
                equal_highs,
                equal_lows,
                sweep,
                volume_expansion
            )
        }

    def find_equal_levels(self, levels):

        matches = []

        if len(levels) < 2:
            return matches

        for i in range(len(levels)):

            for j in range(i + 1, len(levels)):

                first = levels[i]
                second = levels[j]

                average = (first + second) / 2

                if average == 0:
                    continue

                difference = abs(first - second) / abs(average)

                if difference <= self.tolerance:

                    level = round(average, 5)

                    if level not in matches:
                        matches.append(level)

        return matches[-5:]

    def build_reasons(
        self,
        equal_highs,
        equal_lows,
        sweep,
        volume_expansion
    ):

        reasons = []

        if equal_highs:
            reasons.append(
                "Potential buy-side liquidity levels detected"
            )

        if equal_lows:
            reasons.append(
                "Potential sell-side liquidity levels detected"
            )

        if sweep != "NONE":
            reasons.append(
                f"Possible liquidity sweep: {sweep}"
            )

        if volume_expansion:
            reasons.append(
                "Volume expansion detected"
            )

        if not reasons:
            reasons.append(
                "No clear liquidity event detected"
            )

        return reasons

    def empty_result(self, message):

        return {
            "status": "UNAVAILABLE",

            "buy_side_liquidity": [],
            "sell_side_liquidity": [],

            "equal_highs": False,
            "equal_lows": False,

            "buy_side_sweep": False,
            "sell_side_sweep": False,

            "liquidity_sweep": "NONE",

            "buy_sweep_levels": [],
            "sell_sweep_levels": [],

            "volume_expansion": False,

            "reasons": [message]
        }
