
import pandas as pd
import numpy as np


class LiquidityEngine:

    def __init__(
        self,
        lookback=3,
        tolerance=0.0015,
        scan_period=100
    ):
        self.lookback = lookback
        self.tolerance = tolerance
        self.scan_period = scan_period

    def analyze(self, candles):

        result = {
            "status": "WAIT",
            "buy_side_liquidity": [],
            "sell_side_liquidity": [],
            "equal_highs": False,
            "equal_lows": False,
            "high_sweep": False,
            "low_sweep": False,
            "volume_confirmation": False,
            "sweep_direction": "NONE",
            "reasons": []
        }

        required = ["open", "high", "low", "close"]

        if not isinstance(candles, pd.DataFrame):
            result["reasons"].append("INVALID_DATA")
            return result

        if any(c not in candles.columns for c in required):
            result["reasons"].append("MISSING_COLUMNS")
            return result

        data = candles.copy()

        for col in required:
            data[col] = pd.to_numeric(
                data[col], errors="coerce"
            )

        data = data.replace(
            [np.inf, -np.inf], np.nan
        ).dropna(subset=required).reset_index(drop=True)

        if len(data) < 30:
            result["reasons"].append("INSUFFICIENT_DATA")
            return result

        data = data.tail(self.scan_period).reset_index(drop=True)

        highs = data["high"].to_numpy()
        lows = data["low"].to_numpy()

        swing_highs = []
        swing_lows = []

        k = self.lookback

        for i in range(k, len(data) - k):

            if highs[i] == max(highs[i-k:i+k+1]):
                swing_highs.append(float(highs[i]))

            if lows[i] == min(lows[i-k:i+k+1]):
                swing_lows.append(float(lows[i]))

        def cluster_levels(levels):

            clusters = []

            for price in levels:

                matched = False

                for cluster in clusters:

                    average = float(np.mean(cluster))

                    if abs(price - average) / max(
                        abs(average), 1e-9
                    ) <= self.tolerance:

                        cluster.append(price)
                        matched = True
                        break

                if not matched:
                    clusters.append([price])

            return [
                {
                    "price": round(float(np.mean(c)), 6),
                    "touches": len(c)
                }
                for c in clusters
            ]

        buy_levels = cluster_levels(swing_highs)
        sell_levels = cluster_levels(swing_lows)

        result["buy_side_liquidity"] = buy_levels
        result["sell_side_liquidity"] = sell_levels

        result["equal_highs"] = any(
            x["touches"] >= 2 for x in buy_levels
        )

        result["equal_lows"] = any(
            x["touches"] >= 2 for x in sell_levels
        )

        previous = data.iloc[-2]
        current = data.iloc[-1]

        high_sweep = (
            current["high"] > previous["high"]
            and current["close"] < previous["high"]
        )

        low_sweep = (
            current["low"] < previous["low"]
            and current["close"] > previous["low"]
        )

        result["high_sweep"] = bool(high_sweep)
        result["low_sweep"] = bool(low_sweep)

        if high_sweep and not low_sweep:
            result["sweep_direction"] = "HIGH_SWEEP"

        elif low_sweep and not high_sweep:
            result["sweep_direction"] = "LOW_SWEEP"

        if "volume" in data.columns:

            volume = pd.to_numeric(
                data["volume"], errors="coerce"
            )

            baseline = volume.iloc[-21:-1].mean()

            if pd.notna(baseline) and baseline > 0:
                result["volume_confirmation"] = bool(
                    volume.iloc[-1] > baseline * 1.5
                )

        if result["equal_highs"]:
            result["reasons"].append("EQUAL_HIGHS")

        if result["equal_lows"]:
            result["reasons"].append("EQUAL_LOWS")

        if high_sweep:
            result["reasons"].append("HIGH_SWEEP")

        if low_sweep:
            result["reasons"].append("LOW_SWEEP")

        if result["volume_confirmation"]:
            result["reasons"].append(
                "VOLUME_EXPANSION"
            )

        result["status"] = "OK"

        return result
