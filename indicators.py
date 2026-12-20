
import pandas as pd
import numpy as np


class TechnicalIndicators:

    @staticmethod
    def calculate(df):

        required = ["open", "high", "low", "close", "volume"]

        if not all(col in df.columns for col in required):
            raise ValueError("Missing OHLCV columns")

        df = df.copy()

        for col in required:
            df[col] = pd.to_numeric(df[col], errors="coerce")

        df = df.dropna(subset=required)

        if len(df) < 200:
            raise ValueError("At least 200 candles required")

        close = df["close"]
        high = df["high"]
        low = df["low"]
        volume = df["volume"]

        # EMA
        df["EMA20"] = close.ewm(span=20, adjust=False).mean()
        df["EMA50"] = close.ewm(span=50, adjust=False).mean()
        df["EMA100"] = close.ewm(span=100, adjust=False).mean()
        df["EMA200"] = close.ewm(span=200, adjust=False).mean()

        # RSI
        delta = close.diff()
        gain = delta.clip(lower=0)
        loss = -delta.clip(upper=0)

        avg_gain = gain.ewm(
            alpha=1/14, adjust=False, min_periods=14
        ).mean()

        avg_loss = loss.ewm(
            alpha=1/14, adjust=False, min_periods=14
        ).mean()

        rs = avg_gain / avg_loss.replace(0, np.nan)
        df["RSI14"] = 100 - (100 / (1 + rs))

        # MACD
        ema12 = close.ewm(span=12, adjust=False).mean()
        ema26 = close.ewm(span=26, adjust=False).mean()

        df["MACD"] = ema12 - ema26
        df["MACD_SIGNAL"] = df["MACD"].ewm(
            span=9, adjust=False
        ).mean()
        df["MACD_HIST"] = (
            df["MACD"] - df["MACD_SIGNAL"]
        )

        # Bollinger Bands
        middle = close.rolling(20).mean()
        std = close.rolling(20).std()

        df["BB_MIDDLE"] = middle
        df["BB_UPPER"] = middle + (2 * std)
        df["BB_LOWER"] = middle - (2 * std)

        # ATR
        previous_close = close.shift(1)

        tr = pd.concat([
            high - low,
            (high - previous_close).abs(),
            (low - previous_close).abs()
        ], axis=1).max(axis=1)

        df["ATR14"] = tr.ewm(
            alpha=1/14, adjust=False
        ).mean()

        # Stochastic
        lowest = low.rolling(14).min()
        highest = high.rolling(14).max()

        denominator = (highest - lowest).replace(0, np.nan)

        df["STOCH_K"] = (
            100 * (close - lowest) / denominator
        )

        df["STOCH_D"] = df["STOCH_K"].rolling(3).mean()

        # OBV
        direction = np.sign(close.diff()).fillna(0)
        df["OBV"] = (direction * volume).cumsum()

        # VWAP
        typical_price = (high + low + close) / 3

        cumulative_volume = volume.cumsum().replace(0, np.nan)

        df["VWAP"] = (
            typical_price * volume
        ).cumsum() / cumulative_volume

        # Return latest indicator values
        latest = df.iloc[-1]

        return {
            "price": float(latest["close"]),
            "ema20": float(latest["EMA20"]),
            "ema50": float(latest["EMA50"]),
            "ema100": float(latest["EMA100"]),
            "ema200": float(latest["EMA200"]),
            "rsi": float(latest["RSI14"]),
            "macd": float(latest["MACD"]),
            "macd_signal": float(latest["MACD_SIGNAL"]),
            "macd_hist": float(latest["MACD_HIST"]),
            "bb_upper": float(latest["BB_UPPER"]),
            "bb_middle": float(latest["BB_MIDDLE"]),
            "bb_lower": float(latest["BB_LOWER"]),
            "atr": float(latest["ATR14"]),
            "stoch_k": float(latest["STOCH_K"]),
            "stoch_d": float(latest["STOCH_D"]),
            "obv": float(latest["OBV"]),
            "vwap": float(latest["VWAP"])
        }
