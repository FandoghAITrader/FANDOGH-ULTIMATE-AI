
import pandas as pd
import numpy as np


class OrderBlockEngine:

    def __init__(
        self,
        lookback=20,
        atr_period=14,
        impulse_multiplier=1.5,
        scan_period=150
    ):
        self.lookback = lookback
        self.atr_period = atr_period
        self.impulse_multiplier = impulse_multiplier
        self.scan_period = scan_period

    def analyze(self, candles):

        result = {
            "status": "WAIT",
            "bullish_order_blocks": [],
            "bearish_order_blocks": [],
            "nearest_demand": None,
            "nearest_supply": None,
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

        data = data.tail(self.scan_period).reset_index(drop=True)

        if len(data) < max(30, self.atr_period + 5):
            result["reasons"].append("INSUFFICIENT_DATA")
            return result

        previous_close = data["close"].shift(1)

        true_range = pd.concat([
            data["high"] - data["low"],
            (data["high"] - previous_close).abs(),
            (data["low"] - previous_close).abs()
        ], axis=1).max(axis=1)

        atr = true_range.rolling(
            self.atr_period
        ).mean()

        if pd.isna(atr.iloc[-1]) or atr.iloc[-1] <= 0:
            result["reasons"].append("INVALID_ATR")
            return result

        blocks = []

        start = max(
            self.lookback,
            self.atr_period + 2
        )

        end = len(data) - 1

        for i in range(start, end):

            candle = data.iloc[i]

            body = abs(
                candle["close"] - candle["open"]
            )

            candle_atr = atr.iloc[i]

            if pd.isna(candle_atr) or candle_atr <= 0:
                continue

            # Bullish displacement:
            # Strong bullish candle breaks recent highs.
            if (
                candle["close"] > candle["open"]
                and body >= candle_atr * self.impulse_multiplier
            ):

                previous_high = data["high"].iloc[
                    max(0, i - self.lookback):i
                ].max()

                if candle["close"] > previous_high:

                    candidates = data.iloc[
                        max(0, i - 5):i
                    ]

                    opposing = candidates[
                        candidates["close"] < candidates["open"]
                    ]

                    if not opposing.empty:

                        origin = opposing.iloc[-1]
                        upper = float(origin["high"])
                        lower = float(origin["low"])

                        future = data.iloc[i + 1:]

                        mitigated = bool(
                            (
                                (future["low"] <= upper)
                                & (future["high"] >= lower)
                            ).any()
                        )

                        blocks.append({
                            "type": "BULLISH",
                            "upper": upper,
                            "lower": lower,
                            "formed_at": int(i),
                            "mitigated": mitigated,
                            "status": (
                                "MITIGATED" if mitigated
                                else "UNTESTED"
                            )
                        })

            # Bearish displacement:
            # Strong bearish candle breaks recent lows.
            if (
                candle["close"] < candle["open"]
                and body >= candle_atr * self.impulse_multiplier
            ):

                previous_low = data["low"].iloc[
                    max(0, i - self.lookback):i
                ].min()

                if candle["close"] < previous_low:

                    candidates = data.iloc[
                        max(0, i - 5):i
                    ]

                    opposing = candidates[
                        candidates["close"] > candidates["open"]
                    ]

                    if not opposing.empty:

                        origin = opposing.iloc[-1]
                        upper = float(origin["high"])
                        lower = float(origin["low"])

                        future = data.iloc[i + 1:]

                        mitigated = bool(
                            (
                                (future["high"] >= lower)
                                & (future["low"] <= upper)
                            ).any()
                        )

                        blocks.append({
                            "type": "BEARISH",
                            "upper": upper,
                            "lower": lower,
                            "formed_at": int(i),
                            "mitigated": mitigated,
                            "status": (
                                "MITIGATED" if mitigated
                                else "UNTESTED"
                            )
                        })

        current_price = float(data["close"].iloc[-1])

        bullish = [
            b for b in blocks
            if b["type"] == "BULLISH"
            and not b["mitigated"]
            and current_price > b["upper"]
        ]

        bearish = [
            b for b in blocks
            if b["type"] == "BEARISH"
            and not b["mitigated"]
            and current_price < b["lower"]
        ]

        result["bullish_order_blocks"] = bullish[-5:]
        result["bearish_order_blocks"] = bearish[-5:]

        if bullish:
            result["nearest_demand"] = max(
                bullish,
                key=lambda b: b["formed_at"]
            )

        if bearish:
            result["nearest_supply"] = max(
                bearish,
                key=lambda b: b["formed_at"]
            )

        if bullish:
            result["reasons"].append(
                "VALID_BULLISH_ORDER_BLOCK"
            )

        if bearish:
            result["reasons"].append(
                "VALID_BEARISH_ORDER_BLOCK"
            )

        if not bullish and not bearish:
            result["reasons"].append(
                "NO_UNMITIGATED_ORDER_BLOCK"
            )

        result["status"] = "OK"

        return result
