
import pandas as pd
import numpy as np


class TechnicalIndicators:

    @staticmethod
    def calculate(df):

        required = [
            "open", "high", "low", "close", "volume"
        ]

        if df is None or not isinstance(df, pd.DataFrame):
            raise ValueError("Invalid candle data")

        if not all(col in df.columns for col in required):
            raise ValueError("Missing OHLCV columns")

        df = df.copy()

        for col in required:
            df[col] = pd.to_numeric(
                df[col], errors="coerce"
            )

        df = df.dropna(subset=required).reset_index(drop=True)

        if len(df) < 250:
            raise ValueError("At least 250 candles required")

        prices = df[["open", "high", "low", "close"]]

        if not np.isfinite(prices.to_numpy()).all():
            raise ValueError("Non-finite price values")

        if (prices <= 0).any().any():
            raise ValueError("Invalid price values")

        if not np.isfinite(df["volume"].to_numpy()).all():
            raise ValueError("Invalid volume values")

        if (df["volume"] < 0).any():
            raise ValueError("Negative volume")

        invalid = (
            (df["high"] < df["low"]) |
            (df["high"] < df[["open", "close"]].max(axis=1)) |
            (df["low"] > df[["open", "close"]].min(axis=1))
        )

        if invalid.any():
            raise ValueError("Invalid OHLC candles")

        close = df["close"]
        high = df["high"]
        low = df["low"]
        volume = df["volume"]

        # EMA
        for period in [20, 50, 100, 200]:
            df[f"EMA{period}"] = close.ewm(
                span=period, adjust=False
            ).mean()

        # RSI - Wilder smoothing
        delta = close.diff()

        gain = delta.clip(lower=0)
        loss = -delta.clip(upper=0)

        avg_gain = gain.ewm(
            alpha=1 / 14,
            adjust=False,
            min_periods=14
        ).mean()

        avg_loss = loss.ewm(
            alpha=1 / 14,
            adjust=False,
            min_periods=14
        ).mean()

        rs = avg_gain / avg_loss.replace(0, np.nan)

        df["RSI14"] = 100 - (100 / (1 + rs))

        df["RSI14"] = df["RSI14"].mask(
            (avg_loss == 0) & (avg_gain > 0), 100
        )

        df["RSI14"] = df["RSI14"].mask(
            (avg_gain == 0) & (avg_loss > 0), 0
        )

        df["RSI14"] = df["RSI14"].mask(
            (avg_gain == 0) & (avg_loss == 0), 50
        )

        # MACD
        ema12 = close.ewm(span=12, adjust=False).mean()
        ema26 = close.ewm(span=26, adjust=False).mean()

        df["MACD"] = ema12 - ema26

        df["MACD_SIGNAL"] = df["MACD"].ewm(
            span=9, adjust=False
        ).mean()

        df["MACD_HIST"] = df["MACD"] - df["MACD_SIGNAL"]

        # Bollinger Bands
        middle = close.rolling(20).mean()
        std = close.rolling(20).std()

        df["BB_MIDDLE"] = middle
        df["BB_UPPER"] = middle + 2 * std
        df["BB_LOWER"] = middle - 2 * std

        # True Range
        previous_close = close.shift(1)

        tr = pd.concat([
            high - low,
            (high - previous_close).abs(),
            (low - previous_close).abs()
        ], axis=1).max(axis=1)

        # ATR
        df["ATR14"] = tr.ewm(
            alpha=1 / 14,
            adjust=False,
            min_periods=14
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

        # UTC session VWAP. Reset at each UTC calendar day so old
        # sessions do not distort the current intraday reference.
        typical_price = (high + low + close) / 3
        price_volume = typical_price * volume

        if "time" in df.columns:
            timestamps = pd.to_numeric(
                df["time"], errors="coerce"
            )

            if (
                timestamps.isna().any()
                or not np.isfinite(timestamps.to_numpy()).all()
                or (timestamps <= 0).any()
            ):
                raise ValueError("Invalid candle timestamps for VWAP")

            timestamps_ms = timestamps.where(
                timestamps >= 100_000_000_000,
                timestamps * 1000,
            )

            sessions = pd.to_datetime(
                timestamps_ms.astype("int64"),
                unit="ms",
                utc=True,
                errors="coerce",
            ).dt.floor("D")

            if sessions.isna().any():
                raise ValueError("Invalid UTC session timestamps for VWAP")

            cumulative_volume = volume.groupby(
                sessions, sort=False
            ).cumsum()

            cumulative_price_volume = price_volume.groupby(
                sessions, sort=False
            ).cumsum()

        else:
            # Backward-compatible fallback for synthetic/offline data
            # that does not carry candle timestamps.
            cumulative_volume = volume.cumsum()
            cumulative_price_volume = price_volume.cumsum()

        df["VWAP"] = (
            cumulative_price_volume
            / cumulative_volume.replace(0, np.nan)
        )

        # ADX - trend strength
        up_move = high.diff()
        down_move = -low.diff()

        plus_dm = pd.Series(
            np.where(
                (up_move > down_move) & (up_move > 0),
                up_move, 0
            ),
            index=df.index
        )

        minus_dm = pd.Series(
            np.where(
                (down_move > up_move) & (down_move > 0),
                down_move, 0
            ),
            index=df.index
        )

        atr_smooth = tr.ewm(
            alpha=1 / 14,
            adjust=False,
            min_periods=14
        ).mean()

        plus_di = (
            100 * plus_dm.ewm(
                alpha=1 / 14,
                adjust=False,
                min_periods=14
            ).mean() / atr_smooth.replace(0, np.nan)
        )

        minus_di = (
            100 * minus_dm.ewm(
                alpha=1 / 14,
                adjust=False,
                min_periods=14
            ).mean() / atr_smooth.replace(0, np.nan)
        )

        dx = (
            100 * (plus_di - minus_di).abs()
            / (plus_di + minus_di).replace(0, np.nan)
        )

        df["ADX14"] = dx.ewm(
            alpha=1 / 14,
            adjust=False,
            min_periods=14
        ).mean()

        # CCI
        tp = typical_price
        tp_mean = tp.rolling(20).mean()

        mean_deviation = tp.rolling(20).apply(
            lambda x: np.mean(np.abs(x - np.mean(x))),
            raw=True
        )

        df["CCI20"] = (
            (tp - tp_mean)
            / (0.015 * mean_deviation.replace(0, np.nan))
        )

        # ROC
        df["ROC10"] = close.pct_change(10) * 100

        # Latest indicators
        latest = df.iloc[-1]

        result = {
            "price": latest["close"],
            "ema20": latest["EMA20"],
            "ema50": latest["EMA50"],
            "ema100": latest["EMA100"],
            "ema200": latest["EMA200"],
            "rsi": latest["RSI14"],
            "macd": latest["MACD"],
            "macd_signal": latest["MACD_SIGNAL"],
            "macd_hist": latest["MACD_HIST"],
            "bb_upper": latest["BB_UPPER"],
            "bb_middle": latest["BB_MIDDLE"],
            "bb_lower": latest["BB_LOWER"],
            "atr": latest["ATR14"],
            "stoch_k": latest["STOCH_K"],
            "stoch_d": latest["STOCH_D"],
            "obv": latest["OBV"],
            "vwap": latest["VWAP"],
            "adx": latest["ADX14"],
            "plus_di": plus_di.iloc[-1],
            "minus_di": minus_di.iloc[-1],
            "cci": latest["CCI20"],
            "roc": latest["ROC10"]
        }

        for key, value in result.items():

            if pd.isna(value) or not np.isfinite(value):
                raise ValueError(
                    f"Invalid indicator value: {key}"
                )

            result[key] = float(value)

        return result
