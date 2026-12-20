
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

        if market not in ("BTC/USD", "XAU/USD"):
            raise ValueError("Unsupported market")

        required = [
            "price", "ema20", "ema50", "ema200",
            "rsi", "macd_hist", "stoch_k", "stoch_d",
            "atr", "vwap", "bb_upper", "bb_lower"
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

        if candles is None or len(candles) < 21:
            raise ValueError("Insufficient candle history")

        strategy_result = self.strategy_engine.analyze(
            indicators,
            candles
        )

        if not isinstance(strategy_result, dict):
            raise ValueError("Invalid strategy result")

        direction = strategy_result.get("signal")

        if direction not in ("LONG", "SHORT", "WAIT"):
            raise ValueError("Invalid signal direction")

        report = {
            "market": market,
            "signal": direction,
            "price": float(indicators["price"]),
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

        if not isinstance(risk_result, dict):
            raise ValueError("Invalid risk calculation")

        required_risk = [
            "entry",
            "stop_loss",
            "take_profits",
            "risk_percent"
        ]

        for key in required_risk:
            if key not in risk_result:
                raise ValueError(
                    f"Missing risk result: {key}"
                )

        targets = risk_result["take_profits"]

        if not isinstance(targets, list) or len(targets) != 4:
            raise ValueError("Four targets are required")

        report.update(risk_result)
        report["mode"] = "PAPER_ONLY"

        return report

    @staticmethod
    def format_telegram(report):

        market = report["market"]
        signal = report["signal"]
        price = report["price"]

        if signal == "WAIT":
            return (
                "💎 FANDOGH ULTIMATE AI\n"
                f"Market: {market}\n"
                "Signal: WAIT\n"
                f"Price: {price}\n"
                f"Reason: {report.get('reason', 'No confirmation')}\n"
                "Mode: PAPER ONLY\n"
                "Educational testing only."
            )

        targets = report["take_profits"]

        if len(targets) != 4:
            raise ValueError("Invalid take-profit targets")

        return (
            "💎 FANDOGH ULTIMATE AI\n"
            f"Market: {market}\n"
            f"Signal: {signal}\n"
            f"Entry: {report['entry']}\n"
            f"Stop Loss: {report['stop_loss']}\n"
            f"TP1: {targets[0]}\n"
            f"TP2: {targets[1]}\n"
            f"TP3: {targets[2]}\n"
            f"TP4: {targets[3]}\n"
            f"Risk: {report['risk_percent']}%\n"
            "Mode: PAPER ONLY\n"
            "Educational testing only."
        )
