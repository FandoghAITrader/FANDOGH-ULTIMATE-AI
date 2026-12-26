"""Daily realized-loss guard for PAPER-only signal generation.

The guard uses closed PAPER records from the current UTC day. When explicit
fee/slippage inputs are available it prefers net PnL; otherwise it uses the
recorded gross R multiple and estimated stop-loss amount. Unknown same-day
closed-trade PnL fails closed so the bot cannot silently bypass the limit.
"""
from datetime import datetime, timezone

from paper_metrics import PaperMetrics


class DailyPaperLossGuard:
    @staticmethod
    def _timestamp(value):
        if value is None or isinstance(value, bool):
            return None
        try:
            numeric = float(value)
            if abs(numeric) >= 100_000_000_000:
                numeric /= 1000
            return datetime.fromtimestamp(numeric, tz=timezone.utc)
        except (TypeError, ValueError, OverflowError, OSError):
            pass
        try:
            parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=timezone.utc)
            return parsed.astimezone(timezone.utc)
        except (TypeError, ValueError, OverflowError):
            return None

    @staticmethod
    def _number(value):
        if isinstance(value, bool) or value is None:
            return None
        try:
            number = float(value)
        except (TypeError, ValueError, OverflowError):
            return None
        return number if number == number and abs(number) != float("inf") else None

    @classmethod
    def evaluate(cls, records, account_balance, limit_percent=2.0, now=None):
        now = now or datetime.now(timezone.utc)
        if now.tzinfo is None:
            now = now.replace(tzinfo=timezone.utc)
        now = now.astimezone(timezone.utc)

        balance = cls._number(account_balance)
        percent = cls._number(limit_percent)
        if balance is None or balance <= 0 or percent is None or not 0 < percent <= 10:
            raise ValueError("Invalid daily loss guard configuration")

        limit_amount = balance * percent / 100.0
        if not isinstance(records, (list, tuple)):
            return {
                "blocked": True,
                "reason": "INVALID_PERFORMANCE_RECORDS",
                "daily_pnl": None,
                "limit_amount": limit_amount,
                "unmeasured_trades": 0,
            }

        daily_pnl = 0.0
        unmeasured = 0
        measured = 0
        for record in records:
            if not isinstance(record, dict):
                continue
            if record.get("mode") != "PAPER_ONLY" or record.get("status") != "CLOSED":
                continue

            closed_at = cls._timestamp(record.get("closed_at"))
            if closed_at is None:
                # A closed PAPER trade with an unknown close date cannot be
                # safely excluded from today's loss calculation.
                unmeasured += 1
                continue
            if closed_at.date() != now.date():
                continue

            net = PaperMetrics.trade_net_metrics(record)
            if net is not None:
                pnl = cls._number(net.get("net_pnl"))
            else:
                r_multiple = PaperMetrics.trade_r_multiple(record)
                position = record.get("position_size")
                risk_amount = (
                    cls._number(position.get("estimated_stop_loss"))
                    if isinstance(position, dict) else None
                )
                pnl = (
                    r_multiple * risk_amount
                    if r_multiple is not None and risk_amount is not None and risk_amount > 0
                    else None
                )

            if pnl is None:
                unmeasured += 1
                continue
            daily_pnl += pnl
            measured += 1

        blocked = unmeasured > 0 or daily_pnl <= -limit_amount
        reason = (
            "UNMEASURED_SAME_DAY_CLOSED_TRADE"
            if unmeasured > 0
            else "DAILY_REALIZED_LOSS_LIMIT_REACHED"
            if daily_pnl <= -limit_amount
            else None
        )
        return {
            "blocked": blocked,
            "reason": reason,
            "daily_pnl": round(daily_pnl, 8),
            "limit_amount": round(limit_amount, 8),
            "limit_percent": percent,
            "measured_trades": measured,
            "unmeasured_trades": unmeasured,
            "date_utc": now.date().isoformat(),
        }
