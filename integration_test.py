
import logging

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

    print("=" * 40)
    print("FANDOGH ULTIMATE AI")
    print("INTEGRATION TEST")
    print("=" * 40)

    checks = [
        ("Indicators", TechnicalIndicators),
        ("Strategy", StrategyEngine),
        ("Risk Engine", RiskEngine),
        ("Signal Engine", SignalEngine),
        ("Signal Validator", SignalValidator),
    ]

    for name, component in checks:
        try:
            component()
            print(name, "OK")
        except Exception as error:
            print(name, "FAILED:", str(error))

    try:
        results = fetch_market_data()

        for market, data in results.items():
            print(
                market,
                data.get("status"),
                data.get("error", "")
            )

    except Exception as error:
        print("Market Data FAILED:", str(error))

    try:
        engine = PerformanceEngine(
            filename="test_performance.json"
        )
        print("Performance Engine OK", engine.statistics())

    except Exception as error:
        print("Performance Engine FAILED:", str(error))

    try:
        bot = TelegramBot()

        bot.send_status(
            "Telegram connection test successful.\n"
            "FANDOGH ULTIMATE AI\n"
            "PAPER TEST ONLY"
        )

        print("Telegram delivery OK")

    except Exception as error:
        print("Telegram delivery FAILED:", str(error))

    print("=" * 40)
    print("TEST FINISHED")
    print("No real trades were performed.")


if __name__ == "__main__":
    run_tests()
