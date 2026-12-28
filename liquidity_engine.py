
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

        if df[required].isna().any().any():
            return self.empty_result("Missing or non-numeric OHLC values")

        df = df.reset_index(drop=True)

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
            | (df["close"] < df["low"])
            | (df["close"] > df["high"])
        )

        if invalid.any():
            return self.empty_result("Invalid OHLC candle structure")

        if "open" in df.columns:
            open_values = pd.to_numeric(df["open"], errors="coerce")
            if (
                open_values.isna().any()
                or not all(math.isfinite(float(value)) for value in open_values)
                or (open_values <= 0).any()
                or (open_values < df["low"]).any()
                or (open_values > df["high"]).any()
            ):
                return self.empty_result("Invalid OHLC open values")

        if "volume" in df.columns:
            volume_values = pd.to_numeric(df["volume"], errors="coerce")
            if (volume_values.dropna() < 0).any():
                return self.empty_result("Negative candle volume")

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

        # 3b. Sweep quality: normalize the excursion and reclaim by ATR
        # calculated strictly from candles before the current candle.
        # This is diagnostic evidence only; it does not approve or reject trades.
        prior_ranges = []
        for index in range(max(1, n - 15), n - 1):
            prior_high = float(highs[index])
            prior_low = float(lows[index])
            prior_close = float(closes[index - 1])
            prior_ranges.append(max(
                prior_high - prior_low,
                abs(prior_high - prior_close),
                abs(prior_low - prior_close),
            ))
        sweep_atr = (
            sum(prior_ranges) / len(prior_ranges)
            if len(prior_ranges) == 14 else None
        )
        buy_sweep_depth_atr = None
        buy_reclaim_atr = None
        sell_sweep_depth_atr = None
        sell_reclaim_atr = None
        if sweep_atr is not None and math.isfinite(sweep_atr) and sweep_atr > 0:
            if buy_sweep:
                buy_sweep_depth_atr = (current_high - reference_high) / sweep_atr
                buy_reclaim_atr = (reference_high - current_close) / sweep_atr
            if sell_sweep:
                sell_sweep_depth_atr = (reference_low - current_low) / sweep_atr
                sell_reclaim_atr = (current_close - reference_low) / sweep_atr

        candle_range = current_high - current_low
        close_location = (
            (current_close - current_low) / candle_range
            if candle_range > 0 else None
        )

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

        if buy_sweep and sell_sweep:
            sweep_quality = "AMBIGUOUS_BOTH_SIDES"
        elif sweep == "NONE":
            sweep_quality = "NO_SWEEP"
        elif sweep_atr is None or sweep_atr <= 0:
            sweep_quality = "INSUFFICIENT_ATR_HISTORY"
        else:
            reclaim = buy_reclaim_atr if buy_sweep else sell_reclaim_atr
            if reclaim is None or reclaim < 0.10:
                sweep_quality = "WEAK_RECLAIM"
            elif relative_volume is None:
                sweep_quality = "PENDING_VOLUME_CONFIRMATION"
            elif relative_volume >= 1.5 and reclaim >= 0.25:
                sweep_quality = "STRONG_CONFIRMED"
            elif relative_volume >= 1.2 and reclaim >= 0.15:
                sweep_quality = "MODERATE_CONFIRMED"
            else:
                sweep_quality = "UNCONFIRMED_VOLUME"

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

            "sweep_atr": round(sweep_atr, 8) if sweep_atr is not None else None,
            "buy_sweep_depth_atr": (
                round(buy_sweep_depth_atr, 4)
                if buy_sweep_depth_atr is not None else None
            ),
            "buy_reclaim_atr": (
                round(buy_reclaim_atr, 4)
                if buy_reclaim_atr is not None else None
            ),
            "sell_sweep_depth_atr": (
                round(sell_sweep_depth_atr, 4)
                if sell_sweep_depth_atr is not None else None
            ),
            "sell_reclaim_atr": (
                round(sell_reclaim_atr, 4)
                if sell_reclaim_atr is not None else None
            ),
            "close_location_in_range": (
                round(close_location, 4) if close_location is not None else None
            ),
            "sweep_quality": sweep_quality,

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

            "sweep_atr": None,
            "buy_sweep_depth_atr": None,
            "buy_reclaim_atr": None,
            "sell_sweep_depth_atr": None,
            "sell_reclaim_atr": None,
            "close_location_in_range": None,
            "sweep_quality": "UNAVAILABLE",

            "buy_sweep_levels": [],
            "sell_sweep_levels": [],

            "volume_expansion": False,
            "relative_volume": None,

            "reasons": [message]
        }
