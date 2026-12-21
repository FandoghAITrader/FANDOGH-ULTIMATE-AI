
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
        f"📊 Market: {market}",
        ""
    ]

    if not isinstance(data, dict) or data.get("status") != "OK":
        lines.append("Data status: ERROR")
        return "\n".join(lines)

    candles = data.get("candles")

    if candles is None:
        return f"Market: {market}\nCandles unavailable."

    try:
        indicators = TechnicalIndicators.calculate(candles)

        strategy_engine = StrategyEngine()

        strategy = strategy_engine.analyze(
            indicators, candles
        )

        validator = SignalValidator()
        signal_engine = SignalEngine()

        valid = validator.validate(
            market, indicators, strategy
        )

        analysis = (
            signal_engine.analyze(indicators, strategy)
            if valid else {
                "signal": "WAIT",
                "status": "VALIDATION_FAILED"
            }
        )

        # MARKET STRUCTURE INTELLIGENCE
        intelligence_engine = MarketIntelligence()

        structure = intelligence_engine.analyze(candles)

        lines.extend([
            "Data status: OK",
            f"Price: {format_value(indicators.get('price'))}",
            f"Data age: {format_value(data.get('age_minutes'), 1)} minutes",
            "",
            "TREND",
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
            f"Strategy: {strategy.get('signal', 'WAIT')}",
            f"Analysis: {analysis.get('status', 'Unavailable')}",
            f"Classification: {analysis.get('signal', 'WAIT')}",
            f"Long score: {strategy.get('long_score', 0)}",
            f"Short score: {strategy.get('short_score', 0)}",
            "",
            "MARKET STRUCTURE INTELLIGENCE",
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

        for reason in structure.get("reasons", []):
            lines.append(f"- {reason}")

        lines.extend([
            "",
            "VALIDATION",
            "PASSED" if valid else "FAILED"
        ])

    except Exception:
        logger.exception("Market test failed: %s", market)
        lines.append("Market test: FAILED")
        lines.append("Check GitHub Actions logs.")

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
    print("PAPER ONLY")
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

            reports.append(
                build_market_report(
                    market,
                    results.get(market, {})
                )
            )

            reports.append("")

        message = "\n".join(reports)

        sent = bot.send_status(message)

        if not sent:
            raise RuntimeError("Telegram delivery failed")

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
