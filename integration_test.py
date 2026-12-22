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


logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("FANDOGH_TEST")


def format_value(value, decimals=4):
    try:
        number = float(value)
        if not math.isfinite(number):
            return "Unavailable"
        return f"{number:,.{decimals}f}"
    except (TypeError, ValueError, OverflowError):
        return "Unavailable"


def build_market_report(market, data):

    lines = [
        f"📊 MARKET: {market}",
        ""
    ]

    if not isinstance(data, dict):
        lines.extend([
            "DATA STATUS: ERROR",
            "Invalid market data response."
        ])
        return "\n".join(lines)

    if data.get("status") != "OK":
        lines.extend([
            "DATA STATUS: ERROR",
            f"Reason: {data.get('error', 'Unknown data error')}"
        ])
        return "\n".join(lines)

    candles = data.get("candles")

    if candles is None:
        return (
            f"📊 MARKET: {market}\n"
            "CANDLE DATA UNAVAILABLE"
        )

    try:
        indicators = TechnicalIndicators.calculate(candles)

        strategy_engine = StrategyEngine()
        strategy = strategy_engine.analyze(
            indicators,
            candles
        )

        validator = SignalValidator()

        valid, validation_errors = (
            validator.validate_with_reasons(
                market,
                indicators,
                strategy
            )
        )

        signal_engine = SignalEngine()

        analysis = (
            signal_engine.analyze(indicators, strategy)
            if valid
            else {
                "signal": "WAIT",
                "status": "VALIDATION_FAILED"
            }
        )

        intelligence_engine = MarketIntelligence()
        structure = intelligence_engine.analyze(candles)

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
            f"Structure status: {structure.get('status')}",
            f"Market trend: {structure.get('trend')}",
            f"Structure: {structure.get('structure')}",
            f"Swing high: {format_value(structure.get('swing_high'))}",
            f"Swing low: {format_value(structure.get('swing_low'))}",
            f"Liquidity sweep: {structure.get('liquidity_sweep')}",
            f"Equal highs: {structure.get('equal_highs')}",
            f"Equal lows: {structure.get('equal_lows')}",
            f"Fair Value Gap: {structure.get('fvg')}",
            "",
            "STRUCTURE REASONS"
        ])

        reasons = structure.get("reasons", [])

        if isinstance(reasons, list) and reasons:
            for reason in reasons[:8]:
                lines.append(f"• {reason}")
        else:
            lines.append("No additional structure information.")

        lines.extend([
            "",
            "VALIDATION",
            "PASSED" if valid else "FAILED"
        ])

        if not valid:
            lines.append("")
            lines.append("VALIDATION ERRORS:")

            for error in validation_errors[:12]:
                lines.append(f"• {error}")

            lines.extend([
                "",
                "Final signal withheld for safety."
            ])

        return "\n".join(lines)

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

        return "\n".join(lines)

    finally:
        lines.extend([
            "",
            "EDUCATIONAL PAPER TEST ONLY",
            "No real orders. No automatic trading."
        ])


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

        sent = bot.send_status(message)

        if not sent:
            raise RuntimeError(
                "Telegram report delivery failed"
            )

        print(message)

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
