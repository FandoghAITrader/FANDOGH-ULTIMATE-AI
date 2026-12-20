
import logging
import traceback
import math

from market_data import fetch_market_data
from indicators import TechnicalIndicators
from performance_engine import PerformanceEngine
from telegram_bot import TelegramBot

logging.basicConfig(level=logging.INFO)


def format_value(value):
    if value is None:
        return "Unavailable"

    try:
        value = float(value)
        if not math.isfinite(value):
            return "Unavailable"
        return f"{value:,.4f}"
    except (TypeError, ValueError):
        return "Unavailable"


def build_market_report(market, data):
    lines = [f"Market: {market}"]

    if data.get("status") != "OK":
        lines.append("Data status: ERROR")
        lines.append(f"Reason: {data.get('error', 'Unknown error')}")
        return "\n".join(lines)

    lines.append("Data status: OK")
    lines.append(f"Latest price: {format_value(data.get('price'))}")
    lines.append(
        f"Data age: {format_value(data.get('age_minutes'))} minutes"
    )

    candles = data.get("candles")

    if candles is None:
        lines.append("Indicators: Unavailable")
        return "\n".join(lines)

    try:
        indicators = TechnicalIndicators.calculate(candles)

        lines.extend([
            "",
            "Educational market indicators:",
            f"EMA 20: {format_value(indicators.get('ema20'))}",
            f"EMA 50: {format_value(indicators.get('ema50'))}",
            f"EMA 100: {format_value(indicators.get('ema100'))}",
            f"EMA 200: {format_value(indicators.get('ema200'))}",
            f"RSI 14: {format_value(indicators.get('rsi'))}",
            f"MACD: {format_value(indicators.get('macd'))}",
            f"MACD histogram: {format_value(indicators.get('macd_hist'))}",
            f"ATR 14: {format_value(indicators.get('atr'))}",
            f"VWAP: {format_value(indicators.get('vwap'))}",
        ])

    except Exception as error:
        logging.exception("Indicator calculation failed for %s", market)
        lines.append(f"Indicator calculation: ERROR ({error})")

    return "\n".join(lines)


def run_tests():
    print("=" * 50)
    print("FANDOGH ULTIMATE AI")
    print("MARKET REPORT")
    print("EDUCATIONAL PAPER MODE")
    print("=" * 50)

    bot = TelegramBot()
    results = fetch_market_data()

    if not isinstance(results, dict) or not results:
        raise ValueError("No market data received")

    sections = [
        "FANDOGH ULTIMATE AI",
        "Educational market report",
        "No trade instructions are generated.",
        ""
    ]

    for market, data in results.items():
        sections.append(build_market_report(market, data))
        sections.append("")

    engine = PerformanceEngine(filename="performance.json")
    stats = engine.statistics()

    sections.extend([
        "Report statistics:",
        f"Recorded events: {stats['total_signals']}",
        "",
        "Educational information only."
    ])

    message = "\n".join(sections)

    bot.send_status(message)

    print(message)
    print("=" * 50)
    print("TELEGRAM REPORT SENT")
    print("NO REAL TRADES WERE PERFORMED")
    print("=" * 50)


if __name__ == "__main__":
    try:
        run_tests()
    except Exception:
        logging.error(traceback.format_exc())
        raise
