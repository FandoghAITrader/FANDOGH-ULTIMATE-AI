import logging
import traceback

from market_data import fetch_market_data
from indicators import TechnicalIndicators
from strategy_engine import StrategyEngine
from risk_engine import RiskEngine
from signal_engine import SignalEngine
from signal_validator import SignalValidator
from performance_engine import PerformanceEngine
from telegram_bot import TelegramBot

logging.basicConfig(level=logging.INFO)

def run_tests():

    print("=" * 50)
    print("FANDOGH ULTIMATE AI")
    print("ADVANCED INTEGRATION TEST")
    print("PAPER TEST ONLY")
    print("=" * 50)

    passed = 0
    failed = 0

    def check(name, function):
        nonlocal passed, failed

        try:
            result = function()
            print(f"[OK] {name}: {result}")
            passed += 1

        except Exception as error:
            print(f"[FAILED] {name}: {error}")
            logging.error(traceback.format_exc())
            failed += 1

    checks = [
        ("Indicators", TechnicalIndicators),
        ("Strategy Engine", StrategyEngine),
        ("Risk Engine", RiskEngine),
        ("Signal Engine", SignalEngine),
        ("Signal Validator", SignalValidator),
    ]

    for name, component in checks:
        check(name, lambda c=component: type(c()).__name__)

    market_results = {}

    def test_market_data():
        nonlocal market_results

        market_results = fetch_market_data()

        if not isinstance(market_results, dict):
            raise ValueError("Invalid market data response")

        for market, data in market_results.items():
            print(f"{market}: {data.get('status')}")

        if not market_results:
            raise ValueError("No market data received")

        return "Market data received"

    check("Market Data", test_market_data)

    def test_performance():
        engine = PerformanceEngine(
            filename="test_performance.json"
        )
        return engine.statistics()

    check("Performance Engine", test_performance)

    def test_telegram():
        bot = TelegramBot()

        bot.send_status(
            "FANDOGH ULTIMATE AI\n"
            "ADVANCED INTEGRATION TEST\n"
            "PAPER TEST ONLY\n"
            "NO REAL TRADES"
        )

        return "Telegram message sent"

    check("Telegram Connection", test_telegram)

    print("=" * 50)
    print("FINAL REPORT")
    print("PASSED:", passed)
    print("FAILED:", failed)

    if failed == 0:
        print("SYSTEM CHECKS PASSED")
    else:
        print("SYSTEM NEEDS FIXES")

    print("NO REAL TRADES WERE PERFORMED")
    print("=" * 50)


if __name__ == "__main__":
    run_tests()
