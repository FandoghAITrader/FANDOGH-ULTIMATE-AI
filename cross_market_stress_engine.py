"""Cross-market systemic volatility monitor for Toobit USDT perpetuals.

This module is risk context only. It never predicts direction, creates signals,
or aligns candles by interpolation/nearest-neighbour matching.
"""
import math

import pandas as pd


EXPECTED_CONTRACTS = {
    "BTC/USD": "BTC-SWAP-USDT",
    "XAU/USD": "XAU-SWAP-USDT",
}


class CrossMarketStressEngine:
    MIN_ALIGNED_CANDLES = 61
    WATCH_RANGE_MULTIPLE = 4.0
    HALT_RANGE_MULTIPLE = 8.0
    EXPECTED_INTERVAL_MS = 900_000  # Production cross-market input is 15m.
    UNKNOWN_RISK_MULTIPLIER = 0.75

    @staticmethod
    def _unknown(reason, metrics=None):
        return {
            "status": "UNKNOWN",
            "risk_multiplier": CrossMarketStressEngine.UNKNOWN_RISK_MULTIPLIER,
            "reasons": [reason],
            "metrics": dict(metrics or {}),
            "mode": "PAPER_ONLY",
            "alignment": "EXACT_TIMESTAMP_ONLY",
        }

    @staticmethod
    def _candles(item, market):
        if not isinstance(item, dict) or item.get("status") != "OK":
            raise ValueError(f"{market}: verified market payload unavailable")
        if item.get("data_source") != "TOOBIT_PERPETUAL":
            raise ValueError(f"{market}: unverified futures source")
        if item.get("source_symbol") != EXPECTED_CONTRACTS[market]:
            raise ValueError(f"{market}: unexpected perpetual contract")
        raw = item.get("candles")
        data = raw.copy() if isinstance(raw, pd.DataFrame) else pd.DataFrame(raw)
        required = ("time", "open", "high", "low", "close")
        if any(column not in data.columns for column in required):
            raise ValueError(f"{market}: missing candle columns")
        data = data.loc[:, required].copy()
        for column in required:
            data[column] = pd.to_numeric(data[column], errors="coerce")
        if data.isna().any().any():
            raise ValueError(f"{market}: invalid candle values")
        if not all(math.isfinite(float(x)) for x in data.to_numpy().flatten()):
            raise ValueError(f"{market}: non-finite candle values")
        if (
            (data["time"] <= 0).any()
            or (data["close"] <= 0).any()
            or (data["low"] <= 0).any()
            or (data["high"] < data["low"]).any()
            or (data["open"] < data["low"]).any()
            or (data["open"] > data["high"]).any()
            or (data["close"] < data["low"]).any()
            or (data["close"] > data["high"]).any()
        ):
            raise ValueError(f"{market}: invalid candle structure")
        data["time"] = data["time"].astype("int64")
        data.loc[data["time"] < 100_000_000_000, "time"] *= 1000
        if (data["time"] % CrossMarketStressEngine.EXPECTED_INTERVAL_MS != 0).any():
            raise ValueError(f"{market}: candle timestamps are off the 15m UTC grid")
        if ((data["close"] < data["low"]) | (data["close"] > data["high"])).any():
            raise ValueError(f"{market}: close is outside candle high/low")
        if data["time"].duplicated().any():
            raise ValueError(f"{market}: duplicate candle timestamps")
        data = data.sort_values("time").reset_index(drop=True)
        if len(data) >= 61:
            recent_diffs = data["time"].diff().iloc[-60:]
            if not (recent_diffs == CrossMarketStressEngine.EXPECTED_INTERVAL_MS).all():
                raise ValueError(
                    f"{market}: missing or irregular 15m candle in stress window"
                )
        previous_close = data["close"].shift(1)
        true_range = pd.concat(
            [
                data["high"] - data["low"],
                (data["high"] - previous_close).abs(),
                (data["low"] - previous_close).abs(),
            ],
            axis=1,
        ).max(axis=1)
        true_range.iloc[0] = data["high"].iloc[0] - data["low"].iloc[0]
        denominator = previous_close.fillna(data["close"])
        data["range_pct"] = true_range / denominator
        return data.loc[:, ["time", "range_pct"]]

    def analyze(self, market_payloads):
        if not isinstance(market_payloads, dict):
            return self._unknown("CROSS_MARKET_PAYLOAD_UNAVAILABLE")
        try:
            btc = self._candles(market_payloads.get("BTC/USD"), "BTC/USD")
            xau = self._candles(market_payloads.get("XAU/USD"), "XAU/USD")
        except (TypeError, ValueError, OverflowError) as error:
            return self._unknown(f"CROSS_MARKET_DATA_UNVERIFIED:{error}")

        aligned = btc.merge(
            xau,
            on="time",
            how="inner",
            suffixes=("_btc", "_xau"),
            validate="one_to_one",
        )
        if int(btc["time"].iloc[-1]) != int(xau["time"].iloc[-1]):
            return self._unknown(
                "LATEST_CLOSED_CANDLE_TIMESTAMPS_NOT_SYNCHRONIZED",
                {
                    "btc_latest_time": int(btc["time"].iloc[-1]),
                    "xau_latest_time": int(xau["time"].iloc[-1]),
                    "aligned_candles": int(len(aligned)),
                },
            )
        if len(aligned) < self.MIN_ALIGNED_CANDLES:
            return self._unknown(
                "INSUFFICIENT_EXACTLY_ALIGNED_CLOSED_CANDLES",
                {"aligned_candles": int(len(aligned))},
            )

        baseline_btc = float(aligned["range_pct_btc"].iloc[-61:-1].median())
        baseline_xau = float(aligned["range_pct_xau"].iloc[-61:-1].median())
        current_btc = float(aligned["range_pct_btc"].iloc[-1])
        current_xau = float(aligned["range_pct_xau"].iloc[-1])
        baselines = (baseline_btc, baseline_xau)
        if any(not math.isfinite(value) or value <= 0 for value in baselines):
            return self._unknown(
                "INVALID_CROSS_MARKET_VOLATILITY_BASELINE",
                {"aligned_candles": int(len(aligned))},
            )

        btc_multiple = current_btc / baseline_btc
        xau_multiple = current_xau / baseline_xau
        metrics = {
            "btc_range_multiple": round(btc_multiple, 3),
            "xau_range_multiple": round(xau_multiple, 3),
            "aligned_candles": int(len(aligned)),
            "latest_common_candle_time": int(aligned["time"].iloc[-1]),
            "baseline": "median_previous_60_exactly_aligned_closed_true_range_percentages",
        }

        # A single-market anomaly is left to that market's local circuit
        # breaker. This layer only reacts to synchronized cross-market stress.
        if (
            btc_multiple >= self.HALT_RANGE_MULTIPLE
            and xau_multiple >= self.HALT_RANGE_MULTIPLE
        ):
            return {
                "status": "HALT",
                "risk_multiplier": 0.0,
                "reasons": ["SYNCHRONIZED_EXTREME_BTC_XAU_VOLATILITY"],
                "metrics": metrics,
                "mode": "PAPER_ONLY",
                "alignment": "EXACT_TIMESTAMP_ONLY",
            }
        if (
            btc_multiple >= self.WATCH_RANGE_MULTIPLE
            and xau_multiple >= self.WATCH_RANGE_MULTIPLE
        ) or (
            btc_multiple >= self.HALT_RANGE_MULTIPLE
            and xau_multiple >= self.WATCH_RANGE_MULTIPLE
        ) or (
            xau_multiple >= self.HALT_RANGE_MULTIPLE
            and btc_multiple >= self.WATCH_RANGE_MULTIPLE
        ):
            return {
                "status": "WATCH",
                "risk_multiplier": 0.5,
                "reasons": ["SYNCHRONIZED_BTC_XAU_VOLATILITY_EXPANSION"],
                "metrics": metrics,
                "mode": "PAPER_ONLY",
                "alignment": "EXACT_TIMESTAMP_ONLY",
            }

        return {
            "status": "NORMAL",
            "risk_multiplier": 1.0,
            "reasons": ["NO_SYNCHRONIZED_CROSS_MARKET_STRESS"],
            "metrics": metrics,
            "mode": "PAPER_ONLY",
            "alignment": "EXACT_TIMESTAMP_ONLY",
        }
