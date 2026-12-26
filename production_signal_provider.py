"""Adapter that reuses the production FANDOGH analysis stack in PAPER backtests.

Only completed higher/lower-timeframe candles at or before the 1h signal close
are passed into UltimateAI.analyze_market. Cooldown and existing-open-signal
checks are disabled on this isolated adapter instance because the backtester
itself serializes simulated positions and owns the test chronology.
"""
import os
import tempfile

import pandas as pd

from ultimate_ai import UltimateAI


TIMEFRAME_MS = {
    "5m": 300_000,
    "15m": 900_000,
    "1h": 3_600_000,
    "4h": 14_400_000,
    "1d": 86_400_000,
}


class ProductionSignalProvider:
    def __init__(
        self,
        market,
        timeframe_candles,
        tick_size,
        trading_rules,
        data_source,
        ai=None,
    ):
        if market not in ("BTC/USD", "XAU/USD"):
            raise ValueError("Unsupported FANDOGH market")
        if not isinstance(timeframe_candles, dict):
            raise ValueError("timeframe_candles must be a mapping")
        if not isinstance(data_source, str) or not data_source.strip():
            raise ValueError("data_source is required")
        if isinstance(tick_size, bool):
            raise ValueError("Invalid tick_size")
        try:
            tick_size = float(tick_size)
        except (TypeError, ValueError, OverflowError) as error:
            raise ValueError("Invalid tick_size") from error
        if not pd.notna(tick_size) or tick_size <= 0:
            raise ValueError("Invalid tick_size")
        if not isinstance(trading_rules, dict) or not trading_rules:
            raise ValueError("Current exchange trading_rules are required")

        self.market = market
        self.tick_size = tick_size
        self.trading_rules = dict(trading_rules)
        self.data_source = data_source
        self.frames = {}
        for timeframe, frame in timeframe_candles.items():
            if timeframe not in TIMEFRAME_MS or timeframe == "1h":
                raise ValueError(f"Unsupported auxiliary timeframe: {timeframe}")
            if not isinstance(frame, pd.DataFrame):
                raise ValueError(f"{timeframe} candles must be a DataFrame")
            required = {"time", "open", "high", "low", "close", "volume"}
            if not required.issubset(frame.columns):
                raise ValueError(f"{timeframe} candles are missing OHLCV/time columns")
            normalized = frame.copy()
            normalized["time"] = pd.to_numeric(normalized["time"], errors="coerce")
            if normalized["time"].isna().any():
                raise ValueError(f"{timeframe} contains invalid timestamps")
            self.frames[timeframe] = normalized.sort_values("time").reset_index(drop=True)

        self._temporary_directory = None
        if ai is None:
            self._temporary_directory = tempfile.TemporaryDirectory(
                prefix="fandogh-paper-backtest-"
            )
            state_path = os.path.join(
                self._temporary_directory.name,
                "isolated-performance.json",
            )
            ai = UltimateAI(performance_filename=state_path, telegram_enabled=False)
        self.ai = ai

        # The backtest engine already prevents overlapping trades. These
        # production runtime guards depend on wall-clock state and must not
        # suppress historical signals.
        self.ai.existing_active_signal = lambda market: False
        self.ai.is_in_cooldown = lambda market, candle_time: False

    def close(self):
        if self._temporary_directory is not None:
            self._temporary_directory.cleanup()
            self._temporary_directory = None

    def __call__(self, history):
        if not isinstance(history, pd.DataFrame) or history.empty:
            return {"signal": "WAIT"}
        if "time" not in history.columns:
            raise ValueError("1h history must include candle timestamps")

        last_open_time = int(history["time"].iloc[-1])
        cutoff_ms = last_open_time + TIMEFRAME_MS["1h"]
        timeframes = {"1h": history.to_dict("records")}

        for timeframe in ("1d", "4h", "15m", "5m"):
            source = self.frames.get(timeframe)
            if source is None:
                timeframes[timeframe] = []
                continue
            interval_ms = TIMEFRAME_MS[timeframe]
            completed = source[
                source["time"] + interval_ms <= cutoff_ms
            ]
            timeframes[timeframe] = completed.to_dict("records")

        item = {
            "candles": history.to_dict("records"),
            "age_minutes": 0.0,
            "timeframes": timeframes,
            "tick_size": self.tick_size,
            "trading_rules": self.trading_rules,
            "data_source": self.data_source,
        }
        payload = self.ai.analyze_market(self.market, item)
        if not isinstance(payload, dict):
            return {"signal": "WAIT"}

        direction = payload.get("signal")
        if direction not in ("LONG", "SHORT"):
            return {"signal": "WAIT"}

        context = payload.get("market_context")
        atr = context.get("atr") if isinstance(context, dict) else None
        risk_payload = payload.get("risk")
        reference_entry = (
            risk_payload.get("entry")
            if isinstance(risk_payload, dict)
            else None
        )
        try:
            atr = float(atr)
            reference_entry = float(reference_entry)
        except (TypeError, ValueError, OverflowError):
            return {"signal": "WAIT"}
        if (
            not pd.notna(atr)
            or atr <= 0
            or not pd.notna(reference_entry)
            or reference_entry <= 0
        ):
            return {"signal": "WAIT"}

        return {
            "signal": direction,
            "atr": atr,
            "quality_score": payload.get("quality_score"),
            "strategy": payload.get("strategy"),
            "signal_candle_time": payload.get("signal_candle_time"),
            "reference_entry": reference_entry,
            "max_entry_deviation_atr": 1.0,
        }
