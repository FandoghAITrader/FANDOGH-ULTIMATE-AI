
import pandas as pd


class OrderBlockEngine:

    def __init__(
        self,
        atr_period=14,
        impulse_multiplier=1.5,
        scan_period=150
    ):
        self.atr_period = atr_period
        self.impulse_multiplier = impulse_multiplier
        self.scan_period = scan_period

    def analyze(self, candles):

        df = pd.DataFrame(candles).copy()

        required = ["open", "high", "low", "close"]

        if any(col not in df.columns for col in required):
            return self.empty_result("Missing OHLC columns")

        for col in required:
            df[col] = pd.to_numeric(df[col], errors="coerce")

        df = df.dropna(subset=required).reset_index(drop=True)

        if len(df) < self.atr_period + 10:
            return self.empty_result("Insufficient candles")

        df["previous_close"] = df["close"].shift(1)

        tr = pd.concat([
            df["high"] - df["low"],
            (df["high"] - df["previous_close"]).abs(),
            (df["low"] - df["previous_close"]).abs()
        ], axis=1).max(axis=1)

        df["atr"] = tr.rolling(self.atr_period).mean()

        bullish_blocks = []
        bearish_blocks = []

        start = max(
            self.atr_period + 2,
            len(df) - self.scan_period
        )

        for i in range(start, len(df)):

            candle = df.iloc[i]
            atr = candle["atr"]

            if pd.isna(atr) or atr <= 0:
                continue

            body = abs(candle["close"] - candle["open"])

            previous_high = df["high"].iloc[i-5:i].max()
            previous_low = df["low"].iloc[i-5:i].min()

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
                for j in range(i - 1, max(i - 6, 0), -1):

                    origin = df.iloc[j]

                    if origin["close"] < origin["open"]:

                        block = {
                            "low": float(origin["low"]),
                            "high": float(origin["high"]),
                            "formed_at": int(j),
                            "status": "UNMITIGATED"
                        }

                        if not self.is_mitigated(
                            df, i, block
                        ):
                            bullish_blocks.append(block)

                        break

            if bearish_impulse:
                for j in range(i - 1, max(i - 6, 0), -1):

                    origin = df.iloc[j]

                    if origin["close"] > origin["open"]:

                        block = {
                            "low": float(origin["low"]),
                            "high": float(origin["high"]),
                            "formed_at": int(j),
                            "status": "UNMITIGATED"
                        }

                        if not self.is_mitigated(
                            df, i, block
                        ):
                            bearish_blocks.append(block)

                        break

        bullish_blocks = bullish_blocks[-5:]
        bearish_blocks = bearish_blocks[-5:]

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
    def nearest_block(blocks, price):

        if not blocks:
            return None

        return min(
            blocks,
            key=lambda block: abs(
                price - (block["high"] + block["low"]) / 2
            )
        )

    @staticmethod
    def build_reasons(bullish, bearish):

        reasons = []

        if bullish:
            reasons.append("Potential bullish order block detected")

        if bearish:
            reasons.append("Potential bearish order block detected")

        if not reasons:
            reasons.append("No valid order block detected")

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
