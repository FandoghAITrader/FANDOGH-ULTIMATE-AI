
import math
import logging
import pandas as pd


logger = logging.getLogger("FANDOGH_ORDER_BLOCK")


class OrderBlockEngine:

    REQUIRED = ["open", "high", "low", "close"]

    def __init__(
        self,
        atr_period=14,
        impulse_multiplier=1.5,
        scan_period=150,
        max_blocks=5
    ):
        self.atr_period = int(atr_period)
        self.impulse_multiplier = float(impulse_multiplier)
        self.scan_period = int(scan_period)
        self.max_blocks = int(max_blocks)

        if self.atr_period < 2:
            raise ValueError("atr_period must be >= 2")

        if not math.isfinite(self.impulse_multiplier):
            raise ValueError("Invalid impulse_multiplier")

        if self.impulse_multiplier <= 0:
            raise ValueError("impulse_multiplier must be positive")

        if self.scan_period < 10:
            raise ValueError("scan_period must be >= 10")

        if self.max_blocks < 1:
            raise ValueError("max_blocks must be >= 1")

    def analyze(self, candles):

        try:
            df = pd.DataFrame(candles).copy()

            if any(col not in df.columns for col in self.REQUIRED):
                return self.empty_result("Missing OHLC columns")

            for col in self.REQUIRED:
                df[col] = pd.to_numeric(
                    df[col], errors="coerce"
                )

            df = df.dropna(
                subset=self.REQUIRED
            ).reset_index(drop=True)

            if len(df) < self.atr_period + 10:
                return self.empty_result(
                    "Insufficient valid candles"
                )

            numeric = df[self.REQUIRED].to_numpy(dtype=float)

            if not all(math.isfinite(x) for x in numeric.flatten()):
                return self.empty_result("Non-finite OHLC data")

            valid = (
                (df["high"] >= df["low"])
                & (df["open"] >= df["low"])
                & (df["open"] <= df["high"])
                & (df["close"] >= df["low"])
                & (df["close"] <= df["high"])
            )

            if not valid.all():
                return self.empty_result("Invalid OHLC candle structure")

            df["previous_close"] = df["close"].shift(1)

            tr = pd.concat(
                [
                    df["high"] - df["low"],
                    (df["high"] - df["previous_close"]).abs(),
                    (df["low"] - df["previous_close"]).abs()
                ],
                axis=1
            ).max(axis=1)

            df["atr"] = tr.ewm(
                alpha=1 / self.atr_period,
                adjust=False,
                min_periods=self.atr_period
            ).mean()

            bullish_blocks = []
            bearish_blocks = []

            start = max(
                self.atr_period + 2,
                len(df) - self.scan_period
            )

            for i in range(start, len(df)):

                candle = df.iloc[i]
                atr = candle["atr"]

                if pd.isna(atr) or not math.isfinite(float(atr)):
                    continue

                if atr <= 0:
                    continue

                body = abs(
                    float(candle["close"]) -
                    float(candle["open"])
                )

                previous_high = float(
                    df["high"].iloc[i - 5:i].max()
                )

                previous_low = float(
                    df["low"].iloc[i - 5:i].min()
                )

                bullish_impulse = (
                    candle["close"] > candle["open"]
                    and body >= atr * self.impulse_multiplier
                    and candle["close"] > previous_high
                )

                bearish_impulse = (
                    candle["close"] < candle["open"]
                    and body >= atr * self.impulse_multiplier
                    and candle["close"] < previous_low
                )

                if bullish_impulse:
                    block = self.find_origin(
                        df, i, "BULLISH"
                    )

                    if block and not self.is_mitigated(
                        df, i, block
                    ):
                        bullish_blocks.append(block)

                if bearish_impulse:
                    block = self.find_origin(
                        df, i, "BEARISH"
                    )

                    if block and not self.is_mitigated(
                        df, i, block
                    ):
                        bearish_blocks.append(block)

            bullish_blocks = self.remove_duplicates(
                bullish_blocks
            )[-self.max_blocks:]

            bearish_blocks = self.remove_duplicates(
                bearish_blocks
            )[-self.max_blocks:]

            price = float(df["close"].iloc[-1])

            demand = self.nearest_block(
                bullish_blocks, price
            )

            supply = self.nearest_block(
                bearish_blocks, price
            )

            return {
                "status": "OK",
                "bullish_order_blocks": bullish_blocks,
                "bearish_order_blocks": bearish_blocks,
                "nearest_demand": demand,
                "nearest_supply": supply,
                "price": price,
                "reasons": self.build_reasons(
                    bullish_blocks, bearish_blocks
                )
            }

        except Exception as exc:
            logger.exception("Order block analysis failed")
            return self.empty_result(
                f"Analysis error: {type(exc).__name__}"
            )

    @staticmethod
    def find_origin(df, impulse_index, direction):

        start = max(0, impulse_index - 5)

        for j in range(impulse_index - 1, start - 1, -1):

            origin = df.iloc[j]

            is_bearish = origin["close"] < origin["open"]
            is_bullish = origin["close"] > origin["open"]

            if direction == "BULLISH" and is_bearish:
                return {
                    "low": float(origin["low"]),
                    "high": float(origin["high"]),
                    "formed_at": int(j),
                    "impulse_at": int(impulse_index),
                    "status": "UNMITIGATED"
                }

            if direction == "BEARISH" and is_bullish:
                return {
                    "low": float(origin["low"]),
                    "high": float(origin["high"]),
                    "formed_at": int(j),
                    "impulse_at": int(impulse_index),
                    "status": "UNMITIGATED"
                }

        return None

    @staticmethod
    def is_mitigated(df, impulse_index, block):

        future = df.iloc[impulse_index + 1:]

        for _, candle in future.iterrows():

            overlaps = (
                candle["low"] <= block["high"]
                and candle["high"] >= block["low"]
            )

            if overlaps:
                return True

        return False

    @staticmethod
    def remove_duplicates(blocks):

        unique = []
        seen = set()

        for block in sorted(
            blocks,
            key=lambda item: item["formed_at"]
        ):
            key = (
                block["formed_at"],
                block["impulse_at"],
                block["low"],
                block["high"]
            )

            if key not in seen:
                seen.add(key)
                unique.append(block)

        return unique

    @staticmethod
    def nearest_block(blocks, price):

        if not blocks:
            return None

        return min(
            blocks,
            key=lambda block: abs(
                price - (
                    block["high"] + block["low"]
                ) / 2
            )
        )

    @staticmethod
    def build_reasons(bullish, bearish):

        reasons = []

        if bullish:
            reasons.append(
                "Potential bullish order block detected"
            )

        if bearish:
            reasons.append(
                "Potential bearish order block detected"
            )

        if not reasons:
            reasons.append(
                "No valid unmitigated order block detected"
            )

        return reasons

    @staticmethod
    def empty_result(message):

        return {
            "status": "UNAVAILABLE",
            "bullish_order_blocks": [],
            "bearish_order_blocks": [],
            "nearest_demand": None,
            "nearest_supply": None,
            "price": None,
            "reasons": [message]
        }
