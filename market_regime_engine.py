import math

import pandas as pd


class MarketRegimeEngine:
    """
    Deterministic market-regime classifier for Toobit Futures candle data.

    The output is analytical context only; it does not estimate a win
    probability or place orders.
    """

    MIN_CANDLES = 74

    def __init__(
        self,
        trend_adx=25.0,
        range_adx=16.0,
        high_volatility_ratio=1.8,
        minimum_trend_efficiency=0.35,
        maximum_range_efficiency=0.35,
        maximum_range_ema_spread_atr=0.50,
        compression_atr_ratio=0.75,
        compression_max_adx=20.0,
        compression_max_ema_spread_atr=0.65,
    ):
        self.trend_adx = float(trend_adx)
        self.range_adx = float(range_adx)
        self.high_volatility_ratio = float(high_volatility_ratio)
        self.minimum_trend_efficiency = float(minimum_trend_efficiency)
        self.maximum_range_efficiency = float(maximum_range_efficiency)
        self.maximum_range_ema_spread_atr = float(
            maximum_range_ema_spread_atr
        )
        self.compression_atr_ratio = float(compression_atr_ratio)
        self.compression_max_adx = float(compression_max_adx)
        self.compression_max_ema_spread_atr = float(
            compression_max_ema_spread_atr
        )

        values = (
            self.trend_adx,
            self.range_adx,
            self.high_volatility_ratio,
            self.minimum_trend_efficiency,
            self.maximum_range_efficiency,
            self.maximum_range_ema_spread_atr,
            self.compression_atr_ratio,
            self.compression_max_adx,
            self.compression_max_ema_spread_atr,
        )
        if (
            any(not math.isfinite(value) for value in values)
            or not 0 <= self.range_adx < self.trend_adx <= 100
            or self.high_volatility_ratio <= 1
            or not 0 <= self.minimum_trend_efficiency <= 1
            or not 0 <= self.maximum_range_efficiency <= 1
            or self.maximum_range_ema_spread_atr < 0
            or not 0 < self.compression_atr_ratio < 1
            or not self.range_adx < self.compression_max_adx < self.trend_adx
            or self.compression_max_ema_spread_atr <= 0
        ):
            raise ValueError("Invalid market regime configuration")

    @staticmethod
    def _number(data, key):
        if not isinstance(data, dict):
            return None
        value = data.get(key)
        if isinstance(value, bool) or value is None:
            return None
        try:
            number = float(value)
        except (TypeError, ValueError, OverflowError):
            return None
        return number if math.isfinite(number) else None

    @staticmethod
    def _unknown(reason):
        return {
            "status": "INSUFFICIENT_DATA",
            "regime": "UNKNOWN",
            "direction": "UNKNOWN",
            "atr_ratio": None,
            "trend_efficiency": None,
            "ema_spread_atr": None,
            "reasons": [reason],
        }

    @staticmethod
    def _transition_diagnostics(data, atr_series, regime):
        """Describe early regime changes from trailing closed candles.

        This is explanatory telemetry only. It is not a probability estimate
        and does not change signal approval or position sizing.
        """
        close = data["close"].astype(float)
        high = data["high"].astype(float)
        low = data["low"].astype(float)
        previous_close = close.shift(1)
        true_range = pd.concat(
            [
                high - low,
                (high - previous_close).abs(),
                (low - previous_close).abs(),
            ],
            axis=1,
        ).max(axis=1)
        atr = true_range.ewm(
            alpha=1 / 14, adjust=False, min_periods=14
        ).mean()
        plus_dm_raw = high.diff()
        minus_dm_raw = -low.diff()
        plus_dm = pd.Series(
            [
                up if up > down and up > 0 else 0.0
                for up, down in zip(plus_dm_raw.fillna(0), minus_dm_raw.fillna(0))
            ],
            index=data.index,
            dtype=float,
        )
        minus_dm = pd.Series(
            [
                down if down > up and down > 0 else 0.0
                for up, down in zip(plus_dm_raw.fillna(0), minus_dm_raw.fillna(0))
            ],
            index=data.index,
            dtype=float,
        )
        plus_di = 100.0 * plus_dm.ewm(
            alpha=1 / 14, adjust=False, min_periods=14
        ).mean() / atr.replace(0, float("nan"))
        minus_di = 100.0 * minus_dm.ewm(
            alpha=1 / 14, adjust=False, min_periods=14
        ).mean() / atr.replace(0, float("nan"))
        dx = 100.0 * (plus_di - minus_di).abs() / (
            plus_di + minus_di
        ).replace(0, float("nan"))
        adx_series = dx.ewm(
            alpha=1 / 14, adjust=False, min_periods=14
        ).mean().dropna()

        if len(adx_series) < 8 or len(atr) < 70:
            return {
                "transition_state": "INSUFFICIENT_HISTORY",
                "transition_direction": "UNKNOWN",
                "transition_strength": "UNKNOWN",
                "transition_metrics": {},
            }

        adx_now = float(adx_series.iloc[-1])
        adx_previous = float(adx_series.iloc[-6])
        adx_delta_5 = adx_now - adx_previous
        di_delta = float(plus_di.iloc[-1] - minus_di.iloc[-1])
        signed_di = (plus_di - minus_di).dropna()
        recent_signs = [
            1 if value > 0 else -1 if value < 0 else 0
            for value in signed_di.iloc[-4:].to_list()
        ]
        directional_cross = any(
            left != 0 and right != 0 and left != right
            for left, right in zip(recent_signs, recent_signs[1:])
        )

        recent_close = close.tail(11).to_numpy(dtype=float)
        recent_path = float(abs(pd.Series(recent_close).diff().dropna()).sum())
        recent_efficiency = (
            abs(float(recent_close[-1] - recent_close[0])) / recent_path
            if recent_path > 0 else 0.0
        )
        prior_atr_baseline = float(atr.iloc[-66:-6].median())
        previous_atr = float(atr.iloc[-6])
        previous_atr_ratio = (
            previous_atr / prior_atr_baseline
            if prior_atr_baseline > 0 else float("nan")
        )
        current_atr_baseline = float(atr.iloc[-61:-1].median())
        current_atr_ratio = (
            float(atr.iloc[-1]) / current_atr_baseline
            if current_atr_baseline > 0 else float("nan")
        )

        transition = "STABLE"
        strength = "LOW"
        if directional_cross:
            transition = "DIRECTIONAL_CROSSOVER_CANDIDATE"
            strength = "MODERATE"
        elif (
            math.isfinite(previous_atr_ratio)
            and math.isfinite(current_atr_ratio)
            and previous_atr_ratio <= 0.85
            and current_atr_ratio >= 1.25
        ):
            transition = "COMPRESSION_RELEASE"
            strength = "HIGH"
        elif (
            adx_delta_5 >= 2.5
            and abs(di_delta) >= 5.0
            and recent_efficiency >= 0.35
        ):
            transition = (
                "TREND_STRENGTHENING"
                if adx_now >= 25.0 else "RANGE_TO_TREND_EARLY"
            )
            strength = "HIGH" if adx_delta_5 >= 5.0 else "MODERATE"
        elif regime == "TRENDING" and adx_delta_5 <= -2.5:
            transition = "TREND_WEAKENING"
            strength = "MODERATE"
        elif (
            regime == "TRENDING"
            and recent_efficiency < 0.25
            and adx_delta_5 < 0
        ):
            transition = "TREND_EXHAUSTION_WARNING"
            strength = "MODERATE"

        direction = (
            "BULLISH" if di_delta > 0
            else "BEARISH" if di_delta < 0
            else "UNKNOWN"
        )
        if transition in {
            "STABLE", "COMPRESSION_RELEASE", "TREND_EXHAUSTION_WARNING"
        }:
            direction = "UNKNOWN"

        return {
            "transition_state": transition,
            "transition_direction": direction,
            "transition_strength": strength,
            "transition_metrics": {
                "adx_delta_5_candles": round(adx_delta_5, 3),
                "di_spread": round(di_delta, 3),
                "recent_trend_efficiency": round(recent_efficiency, 4),
                "previous_atr_ratio": (
                    round(previous_atr_ratio, 4)
                    if math.isfinite(previous_atr_ratio) else None
                ),
                "current_atr_ratio": (
                    round(current_atr_ratio, 4)
                    if math.isfinite(current_atr_ratio) else None
                ),
                "recent_di_crossover": directional_cross,
            },
        }

    def analyze(self, candles, indicators):
        if not isinstance(candles, pd.DataFrame):
            return self._unknown("CANDLE_DATA_UNAVAILABLE")

        required_columns = ("high", "low", "close")
        if any(column not in candles.columns for column in required_columns):
            return self._unknown("REQUIRED_CANDLE_COLUMNS_MISSING")

        if len(candles) < self.MIN_CANDLES:
            return self._unknown("INSUFFICIENT_CANDLES")

        data = candles.loc[:, required_columns].copy()
        for column in required_columns:
            data[column] = pd.to_numeric(data[column], errors="coerce")

        if data.isna().any().any():
            return self._unknown("INVALID_CANDLE_VALUES")

        values = data.to_numpy(dtype=float).flatten()
        if not all(math.isfinite(float(value)) for value in values):
            return self._unknown("NON_FINITE_CANDLE_VALUES")

        if (
            (data["low"] <= 0).any()
            or (data["high"] < data["low"]).any()
        ):
            return self._unknown("INVALID_OHLC_VALUES")

        previous_close = data["close"].shift(1)
        true_range = pd.concat(
            [
                data["high"] - data["low"],
                (data["high"] - previous_close).abs(),
                (data["low"] - previous_close).abs(),
            ],
            axis=1,
        ).max(axis=1)
        atr_series = true_range.rolling(14).mean().dropna()

        if len(atr_series) < 61:
            return self._unknown("INSUFFICIENT_ATR_HISTORY")

        current_atr = float(atr_series.iloc[-1])
        # Compare the latest ATR with a full 60-observation baseline. A short
        # 20-bar baseline can absorb a sustained squeeze and miss compression.
        baseline_atr = float(atr_series.iloc[-61:-1].median())
        if (
            not math.isfinite(current_atr)
            or not math.isfinite(baseline_atr)
            or current_atr <= 0
            or baseline_atr <= 0
        ):
            return self._unknown("INVALID_ATR_BASELINE")

        atr_ratio = current_atr / baseline_atr
        recent_close = data["close"].tail(21).to_numpy(dtype=float)
        path_length = float(abs(pd.Series(recent_close).diff().dropna()).sum())
        net_move = abs(float(recent_close[-1] - recent_close[0]))
        trend_efficiency = (
            net_move / path_length if path_length > 0 else 0.0
        )

        adx = self._number(indicators, "adx")
        ema20 = self._number(indicators, "ema20")
        ema50 = self._number(indicators, "ema50")
        ema200 = self._number(indicators, "ema200")
        plus_di = self._number(indicators, "plus_di")
        minus_di = self._number(indicators, "minus_di")

        if any(
            value is None
            for value in (adx, ema20, ema50, ema200, plus_di, minus_di)
        ):
            return self._unknown("REQUIRED_REGIME_INDICATORS_MISSING")

        if (
            not 0 <= adx <= 100
            or not 0 <= plus_di <= 100
            or not 0 <= minus_di <= 100
            or min(ema20, ema50, ema200) <= 0
        ):
            return self._unknown("INVALID_REGIME_INDICATORS")

        ema_spread_atr = abs(ema20 - ema50) / current_atr
        bullish = ema20 > ema50 > ema200 and plus_di > minus_di
        bearish = ema20 < ema50 < ema200 and minus_di > plus_di
        direction = (
            "BULLISH" if bullish
            else "BEARISH" if bearish
            else "UNKNOWN"
        )

        reasons = [
            f"ADX={adx:.2f}",
            f"ATR expansion={atr_ratio:.2f}x baseline",
            f"Trend efficiency={trend_efficiency:.2f}",
            f"EMA spread={ema_spread_atr:.2f} ATR",
        ]

        if atr_ratio >= self.high_volatility_ratio:
            regime = "HIGH_VOLATILITY"
            reasons.append("Current ATR is elevated versus its recent baseline")
        elif (
            atr_ratio <= self.compression_atr_ratio
            and adx <= self.compression_max_adx
            and ema_spread_atr <= self.compression_max_ema_spread_atr
            and trend_efficiency <= self.maximum_range_efficiency
        ):
            regime = "VOLATILITY_COMPRESSION"
            direction = "UNKNOWN"
            reasons.append(
                "Volatility compression detected; breakout direction remains unknown"
            )
        elif (
            adx >= self.trend_adx
            and direction in ("BULLISH", "BEARISH")
            and trend_efficiency >= self.minimum_trend_efficiency
        ):
            regime = "TRENDING"
            reasons.append("ADX, EMA ordering, DI and price efficiency align")
        elif (
            adx < self.range_adx
            and ema_spread_atr <= self.maximum_range_ema_spread_atr
            and trend_efficiency <= self.maximum_range_efficiency
        ):
            regime = "RANGING"
            direction = "UNKNOWN"
            reasons.append("Weak ADX, compressed EMAs and low trend efficiency")
        else:
            regime = "TRANSITIONAL"
            reasons.append("Trend and range evidence is mixed")

        transition = self._transition_diagnostics(
            data, atr_series, regime
        )
        return {
            "status": "OK",
            "regime": regime,
            "direction": direction,
            "atr_ratio": round(atr_ratio, 4),
            **transition,
            "trend_efficiency": round(trend_efficiency, 4),
            "ema_spread_atr": round(ema_spread_atr, 4),
            "volatility_state": (
                "COMPRESSED" if regime == "VOLATILITY_COMPRESSION"
                else "EXPANDING" if regime == "HIGH_VOLATILITY"
                else "BASELINE"
            ),
            "reasons": reasons,
        }
