
class RiskEngine:

    def __init__(
        self,
        risk_reward_ratios=(1.0, 1.5, 2.0, 3.0),
        atr_multiplier=1.5,
        max_risk_percent=1.0
    ):
        self.ratios = risk_reward_ratios
        self.atr_multiplier = atr_multiplier
        self.max_risk_percent = max_risk_percent

    def calculate(
        self,
        direction,
        entry,
        atr,
        account_balance=1000
    ):

        if direction not in ("LONG", "SHORT"):
            raise ValueError("Direction must be LONG or SHORT")

        if entry <= 0 or atr <= 0:
            raise ValueError("Entry and ATR must be positive")

        if account_balance <= 0:
            raise ValueError("Invalid account balance")

        risk_distance = atr * self.atr_multiplier

        if direction == "LONG":
            stop_loss = entry - risk_distance
            take_profits = [
                entry + risk_distance * ratio
                for ratio in self.ratios
            ]

        else:
            stop_loss = entry + risk_distance
            take_profits = [
                entry - risk_distance * ratio
                for ratio in self.ratios
            ]

        if stop_loss <= 0:
            raise ValueError("Invalid stop loss")

        risk_amount = (
            account_balance *
            self.max_risk_percent / 100
        )

        risk_percent = self.max_risk_percent

        return {
            "direction": direction,
            "entry": round(entry, 4),
            "stop_loss": round(stop_loss, 4),
            "take_profits": [
                round(tp, 4) for tp in take_profits
            ],
            "risk_distance": round(risk_distance, 4),
            "risk_reward_ratios": list(self.ratios),
            "account_balance": account_balance,
            "risk_amount": round(risk_amount, 2),
            "risk_percent": risk_percent,
            "mode": "PAPER_ONLY"
        }
