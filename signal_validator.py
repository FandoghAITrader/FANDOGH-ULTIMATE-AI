
import math


class SignalValidator:

    def validate(self, signal):

        if not isinstance(signal, dict):
            return False

        required_fields = [
            "market",
            "signal",
            "entry",
            "stop_loss",
            "tp1",
            "tp2",
            "tp3",
            "strategy",
            "reasons",
            "status"
        ]

        if not all(field in signal for field in required_fields):
            return False

        if signal["signal"] not in ("LONG", "SHORT"):
            return False

        if signal["status"] not in ("PAPER", "PAPER ONLY"):
            return False

        if not isinstance(signal["market"], str) or not signal["market"].strip():
            return False

        if not isinstance(signal["reasons"], list):
            return False

        if not isinstance(signal["strategy"], str):
            return False

        try:
            entry = float(signal["entry"])
            stop = float(signal["stop_loss"])
            targets = [
                float(signal["tp1"]),
                float(signal["tp2"]),
                float(signal["tp3"])
            ]
        except (TypeError, ValueError):
            return False

        numbers = [entry, stop] + targets

        if not all(math.isfinite(x) and x > 0 for x in numbers):
            return False

        if signal["signal"] == "LONG":
            if stop >= entry:
                return False

            if not (entry < targets[0] < targets[1] < targets[2]):
                return False

        else:
            if stop <= entry:
                return False

            if not (entry > targets[0] > targets[1] > targets[2]):
                return False

        return True
