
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

        for field in required_fields:
            if field not in signal:
                return False

        direction = signal["signal"]

        if direction not in ["LONG", "SHORT"]:
            return False

        entry = signal["entry"]
        stop = signal["stop_loss"]

        targets = [
            signal["tp1"],
            signal["tp2"],
            signal["tp3"]
        ]

        if entry <= 0 or stop <= 0:
            return False

        if direction == "LONG":

            if stop >= entry:
                return False

            if not (targets[0] < targets[1] < targets[2]):
                return False

            if targets[0] <= entry:
                return False

        if direction == "SHORT":

            if stop <= entry:
                return False

            if not (targets[0] > targets[1] > targets[2]):
                return False

            if targets[0] >= entry:
                return False

        if signal["status"] != "PAPER":
            return False

        return True
