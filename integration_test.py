
import logging
import traceback
import math

from market_data import fetch_market_data
from indicators import TechnicalIndicators
from strategy_engine import StrategyEngine
from signal_engine import SignalEngine
from signal_validator import SignalValidator
from telegram_bot import TelegramBot
from market_intelligence import MarketIntelligence


logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(message)s"
)

logger = logging.getLogger("FANDOGH_TEST")


def format_value(value, decimals=4):
    try:
        number = float(value)

        if not math.isfinite(number):
            return "Unavailable"

        return f"{number:,.{decimals}f}"

    except (TypeError, ValueError, OverflowError):
        return "Unavailable"


def safe_dict(value):
    return value if isinstance(value, dict) else {}


def safe_list(value):
    return value if isinstance(value, list) else []


def build_market_report(market, data):

    lines = [
        f"📊 MARKET: {market}",
        ""
    ]

    try:

        if not isinstance(data, dict):
            raise ValueError("Invalid market data response")

        if data.get("status") != "OK":
            raise ValueError(
                str(data.get("error", "Market data unavailable"))
            )

        candles = data.get("candles")

        if candles is None:
            raise ValueError("Candle data unavailable")

        # Technical indicators
        indicators = safe_dict(
            TechnicalIndicators.calculate(candles)
        )

        if not indicators:
            raise ValueError("Indicators calculation returned no data")

        # Strategy analysis
        strategy_engine = StrategyEngine()

        strategy = safe_dict(
            strategy_engine.analyze(
                indicators,
                candles
            )
        )

        if not strategy:
            raise ValueError("Strategy engine returned no result")

        # Signal validation
        validator = SignalValidator()

        validation_result = validator.validate_with_reasons(
            market,
            indicators,
            strategy
        )

        if (
            not isinstance(validation_result, tuple)
            or len(validation_result) != 2
        ):
            raise ValueError("Invalid validation response")

        valid, validation_errors = validation_result
        validation_errors = safe_list(validation_errors)

        # Signal engine
        signal_engine = SignalEngine()

        if valid:
            analysis = safe_dict(
                signal_engine.analyze(
                    indicators,
                    strategy
                )
            )
        else:
            analysis = {
                "signal": "WAIT",
                "status": "VALIDATION_FAILED"
            }

        # Market intelligence
        intelligence_engine = MarketIntelligence()

        structure = safe_dict(
            intelligence_engine.analyze(candles)
        )

        # Report
        lines.extend([
            "DATA STATUS: OK",
            f"Price: {format_value(indicators.get('price'))}",
            f"Data age: {format_value(data.get('age_minutes'), 1)} minutes",
            "",
            "TREND ANALYSIS",
            f"EMA20: {format_value(indicators.get('ema20'))}",
            f"EMA50: {format_value(indicators.get('ema50'))}",
            f"EMA100: {format_value(indicators.get('ema100'))}",
            f"EMA200: {format_value(indicators.get('ema200'))}",
            f"ADX: {format_value(indicators.get('adx'), 2)}",
            "",
            "MOMENTUM",
            f"RSI: {format_value(indicators.get('rsi'), 2)}",
            f"MACD: {format_value(indicators.get('macd'))}",
            f"MACD Histogram: {format_value(indicators.get('macd_hist'))}",
            f"CCI: {format_value(indicators.get('cci'), 2)}",
            f"ROC: {format_value(indicators.get('roc'), 2)}",
            "",
            "VOLATILITY",
            f"ATR: {format_value(indicators.get('atr'))}",
            f"VWAP: {format_value(indicators.get('vwap'))}",
            "",
            "STRATEGY ENGINE",
            f"Strategy direction: {strategy.get('signal', 'WAIT')}",
            f"Analysis status: {analysis.get('status', 'Unavailable')}",
            f"Final classification: {analysis.get('signal', 'WAIT')}",
            f"Long score: {strategy.get('long_score', 0)}",
            f"Short score: {strategy.get('short_score', 0)}",
            f"Long votes: {strategy.get('long_votes', 0)}",
            f"Short votes: {strategy.get('short_votes', 0)}",
            "",
            "MARKET STRUCTURE",
            f"Structure status: {structure.get('status', 'Unavailable')}",
            f"Market trend: {structure.get('trend', 'Unavailable')}",
            f"Structure: {structure.get('structure', 'Unavailable')}",
            f"Swing high: {format_value(structure.get('swing_high'))}",
            f"Swing low: {format_value(structure.get('swing_low'))}",
            f"Liquidity sweep: {structure.get('liquidity_sweep', 'Unavailable')}",
            f"Equal highs: {structure.get('equal_highs', 'Unavailable')}",
            f"Equal lows: {structure.get('equal_lows', 'Unavailable')}",
            f"Fair Value Gap: {structure.get('fvg', 'Unavailable')}",
            "",
            "STRUCTURE REASONS"
        ])

        reasons = safe_list(structure.get("reasons"))

        if reasons:
            for reason in reasons[:8]:
                lines.append(f"• {str(reason)[:250]}")
        else:
            lines.append("No additional structure information.")

        lines.extend([
            "",
            "VALIDATION",
            "PASSED" if valid else "FAILED"
        ])

        if not valid:
            lines.extend([
                "",
                "VALIDATION ERRORS:"
            ])

            if validation_errors:
                for error in validation_errors[:12]:
                    lines.append(f"• {str(error)[:250]}")
            else:
                lines.append("No validation details provided.")

            lines.extend([
                "",
                "Final signal withheld because validation failed."
            ])

    except Exception as exc:

        logger.exception(
            "Market test failed: %s",
            market
        )

        lines.extend([
            "MARKET TEST: FAILED",
            f"Error type: {type(exc).__name__}",
            f"Error: {str(exc)[:500]}",
            "Check GitHub Actions logs."
        ])

    # Always append paper-mode notice.
    lines.extend([
        "",
        "EDUCATIONAL PAPER TEST ONLY",
        "No real orders. No automatic trading."
    ])

    return "\n".join(lines)


def run_tests():

    print("=" * 45)
    print("FANDOGH ULTIMATE AI")
    print("INTEGRATION TEST")
    print("EDUCATIONAL PAPER ONLY")
    print("=" * 45)

    bot = TelegramBot()

    try:

        results = fetch_market_data()

        if not isinstance(results, dict) or not results:
            raise ValueError("No market data received")

        reports = [
            "💎 FANDOGH ULTIMATE AI",
            "INTEGRATION TEST REPORT",
            "EDUCATIONAL PAPER MODE",
            ""
        ]

        for market in ("BTC/USD", "XAU/USD"):

            report = build_market_report(
                market,
                results.get(market, {})
            )

            reports.append(report)
            reports.append("")

        message = "\n".join(reports)

        print(message)

        sent = bot.send_status(message)

        if not sent:
            raise RuntimeError(
                "Telegram report delivery failed"
            )

        print("=" * 45)
        print("INTEGRATION TEST COMPLETED")
        print("NO REAL TRADES PERFORMED")
        print("=" * 45)

    finally:
        bot.close()


if __name__ == "__main__":

    try:
        run_tests()

    except Exception:
        logger.error(traceback.format_exc())
        raise
