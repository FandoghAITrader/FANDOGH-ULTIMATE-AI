
import logging

from market_data import fetch_market_data
from indicators import TechnicalIndicators
from strategy_engine import StrategyEngine
from risk_engine import RiskEngine
from signal_engine import SignalEngine
from signal_validator import SignalValidator
from performance_engine import PerformanceEngine

logging.basicConfig(level=logging.INFO)

def run_tests():

    print("=" * 40)
    print("FANDOGH ULTIMATE AI")
    print("INTEGRATION TEST")
    print("=" * 40)

    checks = [
        ("Market Data", fetch_market_data),
        ("Indicators", TechnicalIndicators),
        ("Strategy", StrategyEngine),
        ("Risk Engine", RiskEngine),
        ("Signal Engine", SignalEngine),
        ("Signal Validator", SignalValidator),
        ("Performance Engine", PerformanceEngine)
    ]

    for name, component in checks:
        try:
            if name == "Market Data":
                result = component()
                print(name, "IMPORT OK")
                for market, data in result.items():
                    print(
                        market,
                        data.get("status"),
                        data.get("error", "")
                    )
            elif name == "Performance Engine":
                engine = component(
                    filename="test_performance.json"
                )
                print(name, "OK", engine.statistics())
            else:
                instance = component()
                print(name, "OK")

        except Exception as error:
            print(name, "FAILED:", str(error))

    print("=" * 40)
    print("TEST FINISHED")
    print("No real trades were performed.")

if __name__ == "__main__":
    run_tests()
