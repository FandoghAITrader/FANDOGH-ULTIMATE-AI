"""Adapter that reuses the production FANDOGH analysis stack in PAPER backtests.

The selected signal timeframe is explicit (1h or 4h). The provider supplies
only completed candles from the signal and auxiliary timeframes at the
historical signal close. No live orders or exchange credentials are used.
"""
import os
import tempfile

import pandas as pd

from ultimate_ai import UltimateAI


MARKET_CONTRACTS = {
    "BTC/USD": "BTC-SWAP-USDT",
    "XAU/USD": "XAU-SWAP-USDT",
}

TIMEFRAME_MS = {
    "5m": 300_000,
    "15m": 900_000,
    "1h": 3_600_000,
    "4h": 14_400_000,
    "1d": 86_400_000,
}


class _OfflineTelegram:
    """No-op Telegram transport for historical PAPER analysis only."""

    def send_signal(self, *args, **kwargs):
        return False

    def send_status(self, *args, **kwargs):
        return False

    def send_message(self, *args, **kwargs):
        return False

    def close(self):
        return None


class ProductionSignalProvider:
    def __init__(
        self,
        market,
        timeframe_candles,
        tick_size,
        trading_rules,
        data_source,
        signal_timeframe="1h",
        ai=None,
    ):
        if market not in ("BTC/USD", "XAU/USD"):
            raise ValueError("Unsupported FANDOGH market")
        if not isinstance(timeframe_candles, dict):
            raise ValueError("timeframe_candles must be a mapping")
        if signal_timeframe not in ("1h", "4h"):
            raise ValueError("signal_timeframe must be 1h or 4h")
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
        expected_symbol = MARKET_CONTRACTS[market]
        if (
            trading_rules.get("symbol") != expected_symbol
            or trading_rules.get("instrument_type") != "USDT_PERPETUAL"
        ):
            raise ValueError("Historical PAPER rules must identify the exact Toobit USDT perpetual contract")

        self.market = market
        self.signal_timeframe = signal_timeframe
        self.tick_size = tick_size
        self.trading_rules = dict(trading_rules)
        self.data_source = data_source
        self.frames = {}
        for timeframe, frame in timeframe_candles.items():
            if timeframe not in TIMEFRAME_MS or timeframe == signal_timeframe:
                raise ValueError(f"Unsupported auxiliary timeframe: {timeframe}")
            if not isinstance(frame, pd.DataFrame):
                raise ValueError(f"{timeframe} candles must be a DataFrame")
            required = {"time", "open", "high", "low", "close", "volume"}
            if not required.issubset(frame.columns):
                raise ValueError(
                    f"{timeframe} candles are missing OHLCV/time columns"
                )
            normalized = frame.copy()
            normalized["time"] = pd.to_numeric(
                normalized["time"], errors="coerce"
            )
            if normalized["time"].isna().any():
                raise ValueError(f"{timeframe} contains invalid timestamps")
            self.frames[timeframe] = (
                normalized.sort_values("time").reset_index(drop=True)
            )

        self._temporary_directory = None
        if ai is None:
            self._temporary_directory = tempfile.TemporaryDirectory(
                prefix="fandogh-paper-backtest-"
            )
            state_path = os.path.join(
                self._temporary_directory.name,
                "isolated-performance.json",
            )
            ai = UltimateAI(
                performance_filename=state_path,
                telegram=_OfflineTelegram(),
            )
        self.ai = ai

        # The backtest engine owns historical position chronology and
        # duplicate/cooldown handling. Accept the production timeframe kwarg.
        self.ai.existing_active_signal = lambda market: False
        self.ai.is_in_cooldown = (
            lambda market, candle_time, timeframe=None: False
        )

    def close(self):
        if self._temporary_directory is not None:
            self._temporary_directory.cleanup()
            self._temporary_directory = None

    def __call__(self, history):
        if not isinstance(history, pd.DataFrame) or history.empty:
            return {"signal": "WAIT"}
        if "time" not in history.columns:
            raise ValueError("Signal history must include candle timestamps")

        last_open_time = int(history["time"].iloc[-1])
        cutoff_ms = last_open_time + TIMEFRAME_MS[self.signal_timeframe]

        # The main history itself is the selected signal timeframe. All other
        # feeds are truncated at the same completed-candle boundary.
        timeframes = {name: [] for name in TIMEFRAME_MS}
        timeframes[self.signal_timeframe] = history.to_dict("records")
        for timeframe, source in self.frames.items():
            interval_ms = TIMEFRAME_MS[timeframe]
            completed = source[
                source["time"] + interval_ms <= cutoff_ms
            ]
            timeframes[timeframe] = completed.to_dict("records")

        item = {
            "candles": history.to_dict("records"),
            "age_minutes": 0.0,
            "signal_timeframe": self.signal_timeframe,
            "timeframes": timeframes,
            "tick_size": self.tick_size,
            "trading_rules": self.trading_rules,
            # Keep historical candle provenance separate from the instrument
            # identity consumed by read-only execution telemetry.
            "data_source": "TOOBIT_PERPETUAL",
            "source_symbol": self.trading_rules["symbol"],
            "historical_data_source": self.data_source,
            # Explicitly marks this isolated historical simulation path. The
            # production/live data pipeline never sets this flag.
            "paper_backtest_mode": True,
        }
        payload = self.ai.analyze_market(
            self.market, item, timeframe=self.signal_timeframe
        )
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
            # Preserve the production analysis context for post-trade diagnostics.
            # This is metadata only; it does not change signal approval or sizing.
            "signal_context": {
                **(dict(context) if isinstance(context, dict) else {}),
                "data_source": "TOOBIT_PERPETUAL",
                "historical_data_source": self.data_source,
                "contract_symbol": self.trading_rules["symbol"],
                "instrument_type": self.trading_rules["instrument_type"],
            },
            "signal_reasons": (
                list(payload.get("reasons", []))
                if isinstance(payload.get("reasons"), (list, tuple))
                else []
            ),
            "reference_entry": reference_entry,
            "max_entry_deviation_atr": 1.0,
        }
