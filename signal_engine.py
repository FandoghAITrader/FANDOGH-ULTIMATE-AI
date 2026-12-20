
import math

from strategy_engine import StrategyEngine
from risk_engine import RiskEngine


class SignalEngine:

    def __init__(self):
        self.strategy_engine = StrategyEngine()
        self.risk_engine = RiskEngine()

    def generate_signal(
        self,
        market,
        indicators,
        candles,
        account_balance=1000
    ):

        required = [
            "price",
            "ema20",
            "ema50",
            "ema200",
            "rsi",
            "macd_hist",
            "stoch_k",
            "stoch_d",
            "atr",
            "vwap",
            "bb_upper",
            "bb_lower"
        ]

        if not isinstance(indicators, dict):
            raise ValueError("Invalid indicators")

        missing = [
            key for key in required
            if key not in indicators
        ]

        if missing:
            raise ValueError(
                f"Missing indicators: {missing}"
            )

        for key in required:
            value = indicators[key]

            if not isinstance(value, (int, float)):
                raise ValueError(f"Invalid value: {key}")

            if not math.isfinite(value):
                raise ValueError(f"Non-finite value: {key}")

        if indicators["price"] <= 0:
            raise ValueError("Invalid market price")

        if indicators["atr"] <= 0:
            raise ValueError("Invalid ATR")

        if not isinstance(candles, type(None)) and len(candles) < 21:
            raise ValueError("Insufficient candle history")

        if candles is None:
            raise ValueError("Candle data unavailable")

        strategy_result = self.strategy_engine.analyze(
            indicators,
            candles
        )

        direction = strategy_result["signal"]

        report = {
            "market": market,
            "signal": direction,
            "price": indicators["price"],
            "strategies": strategy_result,
            "mode": "PAPER_ONLY"
        }

        if direction == "WAIT":
            report["reason"] = (
                "Insufficient strategy agreement"
            )
            return report

        risk_result = self.risk_engine.calculate(
            direction=direction,
            entry=indicators["price"],
            atr=indicators["atr"],
            account_balance=account_balance
        )

        report.update(risk_result)

        report["market"] = market
        report["signal"] = direction
        report["mode"] = "PAPER_ONLY"

        return report

    @staticmethod
    def format_telegram(report):

        market = report["market"]
        signal = report["signal"]
        price = report["price"]

        if signal == "WAIT":
            return (
                f"💎 FANDOGH ULTIMATE AI\n"
                f"Market: {market}\n"
                f"Signal: WAIT\n"
                f"Price: {price}\n"
                f"Reason: {report.get('reason')}\n"
                f"Mode: PAPER"
            )

        targets = report["take_profits"]

        return (
            f"💎 FANDOGH ULTIMATE AI\n"
            f"Market: {market}\n"
            f"Signal: {signal}\n"
            f"Entry: {report['entry']}\n"
            f"Stop Loss: {report['stop_loss']}\n"
            f"TP1: {targets[0]}\n"
            f"TP2: {targets[1]}\n"
            f"TP3: {targets[2]}\n"
            f"TP4: {targets[3]}\n"
            f"Risk: {report['risk_percent']}%\n"
            f"Mode: PAPER ONLY"
        )
