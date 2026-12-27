
import math
import pandas as pd


class LiquidityEngine:

    def __init__(
        self,
        tolerance=0.0015,
        swing_window=3,
        liquidity_lookback=20
    ):
        self.tolerance = float(tolerance)
        self.swing_window = max(2, int(swing_window))
        self.liquidity_lookback = max(
            5, int(liquidity_lookback)
        )

    def analyze(self, candles):

        try:
            df = pd.DataFrame(candles).copy()
        except Exception:
            return self.empty_result("Invalid candle data")

        df.columns = [
            str(col).strip().lower()
            for col in df.columns
        ]

        required = ["high", "low", "close"]

        if any(col not in df.columns for col in required):
            return self.empty_result("Missing OHLC columns")

        for col in required:
            df[col] = pd.to_numeric(
                df[col], errors="coerce"
            )

        df = df.dropna(
            subset=required
        ).reset_index(drop=True)

        if len(df) < 30:
            return self.empty_result("Insufficient candles")

        values = df[required].to_numpy().flatten()

        if not all(
            math.isfinite(float(value))
            for value in values
        ):
            return self.empty_result("Non-finite OHLC values")

        invalid = (
            (df["high"] < df["low"])
            | (df["low"] <= 0)
        )

        df = df.loc[~invalid].reset_index(drop=True)

        if len(df) < 30:
            return self.empty_result("Invalid OHLC values")

        highs = df["high"].to_numpy(dtype=float)
        lows = df["low"].to_numpy(dtype=float)
        closes = df["close"].to_numpy(dtype=float)

        n = len(df)

        current_high = float(highs[-1])
        current_low = float(lows[-1])
        current_close = float(closes[-1])
        previous_close = float(closes[-2])

        if current_close <= 0:
            return self.empty_result("Invalid current price")

        # 1. Confirmed swing points
        # Same swing confirmation logic as MarketIntelligence.

        k = self.swing_window

        swing_highs = []
        swing_lows = []

        for i in range(k, n - k):

            high_window = highs[i-k:i+k+1]
            low_window = lows[i-k:i+k+1]

            if highs[i] == max(high_window):
                swing_highs.append(float(highs[i]))

            if lows[i] == min(low_window):
                swing_lows.append(float(lows[i]))

        # 2. Equal highs / lows
        # Compare the latest two confirmed swing points,
        # matching MarketIntelligence.

        equal_highs = False
        equal_lows = False

        buy_side_levels = []
        sell_side_levels = []

        if len(swing_highs) >= 2:

            a = swing_highs[-1]
            b = swing_highs[-2]

            difference = (
                abs(a - b) / max(abs(a), 1e-9)
            )

            if difference <= self.tolerance:
                equal_highs = True
                buy_side_levels = [
                    round((a + b) / 2, 5)
                ]

        if len(swing_lows) >= 2:

            a = swing_lows[-1]
            b = swing_lows[-2]

            difference = (
                abs(a - b) / max(abs(a), 1e-9)
            )

            if difference <= self.tolerance:
                equal_lows = True
                sell_side_levels = [
                    round((a + b) / 2, 5)
                ]

        # 3. Liquidity sweep
        # Same previous-candle range logic as MarketIntelligence.

        start_index = max(
            0, n - self.liquidity_lookback - 1
        )

        reference = df.iloc[start_index:-1]

        buy_sweep_levels = []
        sell_sweep_levels = []

        if not reference.empty:

            reference_high = float(
                reference["high"].max()
            )

            reference_low = float(
                reference["low"].min()
            )

            buy_sweep = (
                current_high > reference_high
                and current_close < reference_high
            )

            sell_sweep = (
                current_low < reference_low
                and current_close > reference_low
            )

            if buy_sweep:
                buy_sweep_levels = [reference_high]

            if sell_sweep:
                sell_sweep_levels = [reference_low]

        else:
            buy_sweep = False
            sell_sweep = False

        if buy_sweep and sell_sweep:
            sweep = "BOTH_SWEEP"

        elif buy_sweep:
            sweep = "HIGH_SWEEP"

        elif sell_sweep:
            sweep = "LOW_SWEEP"

        else:
            sweep = "NONE"

        # 4. Relative volume confirmation.
        # Keep the raw ratio so the decision layer can grade a sweep
        # continuously instead of treating every volume spike as equal.

        relative_volume = None
        volume_expansion = False

        if "volume" in df.columns:
            volume = pd.to_numeric(
                df["volume"], errors="coerce"
            )
            previous_volume = volume.iloc[-21:-1]
            current_volume = volume.iloc[-1]

            valid_volume = (
                len(previous_volume) == 20
                and previous_volume.notna().all()
                and pd.notna(current_volume)
                and (previous_volume >= 0).all()
                and current_volume >= 0
            )

            if valid_volume:
                average_volume = float(previous_volume.mean())
                if math.isfinite(average_volume) and average_volume > 0:
                    relative_volume = float(current_volume) / average_volume
                    if math.isfinite(relative_volume):
                        relative_volume = round(relative_volume, 4)
                        volume_expansion = relative_volume > 1.5
                    else:
                        relative_volume = None

        # 5. Reasons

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

        return {
            "status": "OK",

            "buy_side_liquidity": buy_side_levels,
            "sell_side_liquidity": sell_side_levels,

            "equal_highs": equal_highs,
            "equal_lows": equal_lows,

            "buy_side_sweep": buy_sweep,
            "sell_side_sweep": sell_sweep,

            "liquidity_sweep": sweep,

            "buy_sweep_levels": buy_sweep_levels,
            "sell_sweep_levels": sell_sweep_levels,

            "volume_expansion": bool(volume_expansion),
            "relative_volume": relative_volume,

            "reasons": reasons
        }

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
            "relative_volume": None,

            "reasons": [message]
        }
