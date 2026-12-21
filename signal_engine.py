
class SignalEngine:

    def __init__(self):
        self.risk_reward = [1.0, 2.0, 3.0]

    def generate_signal(self, market, price, indicators, strategy):

        if price <= 0:
            return None

        ema20 = indicators.get("ema20", 0)
        ema50 = indicators.get("ema50", 0)
        ema100 = indicators.get("ema100", 0)
        ema200 = indicators.get("ema200", 0)
        rsi = indicators.get("rsi", 50)
        atr = indicators.get("atr", 0)

        if atr <= 0 or ema20 <= 0 or ema50 <= 0:
            return None

        direction = None
        reasons = []

        # Trend analysis
        if ema20 > ema50 > ema100 > ema200:
            direction = "LONG"
            reasons.append("روند صعودی")

        elif ema20 < ema50 < ema100 < ema200:
            direction = "SHORT"
            reasons.append("روند نزولی")

        # Momentum confirmation
        if direction == "LONG" and rsi >= 52:
            reasons.append("مومنتوم صعودی")

        elif direction == "SHORT" and rsi <= 48:
            reasons.append("مومنتوم نزولی")

        else:
            return None

        entry = float(price)
        stop_distance = float(atr) * 1.5

        if direction == "LONG":
            stop_loss = entry - stop_distance
            take_profits = [
                entry + stop_distance,
                entry + stop_distance * 2,
                entry + stop_distance * 3
            ]

        else:
            stop_loss = entry + stop_distance
            take_profits = [
                entry - stop_distance,
                entry - stop_distance * 2,
                entry - stop_distance * 3
            ]

        return {
            "market": market,
            "signal": direction,
            "entry": round(entry, 4),
            "stop_loss": round(stop_loss, 4),
            "tp1": round(take_profits[0], 4),
            "tp2": round(take_profits[1], 4),
            "tp3": round(take_profits[2], 4),
            "strategy": strategy,
            "reasons": reasons,
            "status": "PAPER"
        }
