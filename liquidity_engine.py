
import pandas as pd


class LiquidityEngine:

    def __init__(self, tolerance=0.0015, swing_window=3):
        self.tolerance = tolerance
        self.swing_window = swing_window

    def analyze(self, candles):

        df = pd.DataFrame(candles).copy()

        required = ["high", "low", "close"]

        if any(col not in df.columns for col in required):
            return self.empty_result("Missing OHLC columns")

        for col in required:
            df[col] = pd.to_numeric(df[col], errors="coerce")

        df = df.dropna(subset=required).reset_index(drop=True)

        if len(df) < 30:
            return self.empty_result("Insufficient candles")

        highs = df["high"]
        lows = df["low"]
        close = df["close"]

        swing_highs = []
        swing_lows = []

        w = self.swing_window

        for i in range(w, len(df) - w):

            if highs.iloc[i] == highs.iloc[i-w:i+w+1].max():
                swing_highs.append(float(highs.iloc[i]))

            if lows.iloc[i] == lows.iloc[i-w:i+w+1].min():
                swing_lows.append(float(lows.iloc[i]))

        equal_highs = self.find_equal_levels(swing_highs)
        equal_lows = self.find_equal_levels(swing_lows)

        previous_high = float(highs.iloc[-2])
        previous_low = float(lows.iloc[-2])

        current_high = float(highs.iloc[-1])
        current_low = float(lows.iloc[-1])
        current_close = float(close.iloc[-1])

        buy_sweep = (
            current_high > previous_high
            and current_close < previous_high
        )

        sell_sweep = (
            current_low < previous_low
            and current_close > previous_low
        )

        sweep = "NONE"

        if buy_sweep:
            sweep = "BUY_SIDE_SWEEP"

        elif sell_sweep:
            sweep = "SELL_SIDE_SWEEP"

        volume_expansion = False

        if "volume" in df.columns:

            volume = pd.to_numeric(
                df["volume"], errors="coerce"
            )

            average_volume = volume.iloc[-21:-1].mean()

            if pd.notna(average_volume) and average_volume > 0:
                volume_expansion = (
                    volume.iloc[-1] > average_volume * 1.5
                )

        return {
            "status": "OK",
            "buy_side_liquidity": equal_highs,
            "sell_side_liquidity": equal_lows,
            "equal_highs": bool(equal_highs),
            "equal_lows": bool(equal_lows),
            "buy_side_sweep": bool(buy_sweep),
            "sell_side_sweep": bool(sell_sweep),
            "liquidity_sweep": sweep,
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

                difference = abs(first - second) / average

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
            reasons.append("Potential buy-side liquidity detected")

        if equal_lows:
            reasons.append("Potential sell-side liquidity detected")

        if sweep != "NONE":
            reasons.append(f"Possible liquidity sweep: {sweep}")

        if volume_expansion:
            reasons.append("Volume expansion detected")

        if not reasons:
            reasons.append("No clear liquidity event detected")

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
            "volume_expansion": False,
            "reasons": [message]
        }
