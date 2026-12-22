import logging
import math
from datetime import datetime, timezone

import pandas as pd

from market_data import fetch_market_data
from indicators import TechnicalIndicators
from strategy_engine import StrategyEngine
from signal_engine import SignalEngine
from signal_validator import SignalValidator
from market_intelligence import MarketIntelligence
from liquidity_engine import LiquidityEngine
from order_block_engine import OrderBlockEngine
from multi_timeframe import MultiTimeframeAnalyzer
from risk_engine import RiskEngine
from performance_engine import PerformanceEngine
from decision_engine import DecisionEngine
from telegram_bot import TelegramBot

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("FANDOGH_ULTIMATE_AI")

class UltimateAI:

    MAX_DATA_AGE_MINUTES = 20
    PAPER_INTERVAL_MS = 300000

    REQUIRED_OHLCV = [
        "open", "high", "low", "close", "volume"
    ]

    def __init__(self):

        self.telegram = TelegramBot()

        self.strategy_engine = StrategyEngine()
        self.signal_engine = SignalEngine()
        self.validator = SignalValidator()

        self.market_intelligence = MarketIntelligence()
        self.liquidity_engine = LiquidityEngine()
        self.order_block_engine = OrderBlockEngine()
        self.multi_timeframe = MultiTimeframeAnalyzer()

        self.risk_engine = RiskEngine()
        self.decision_engine = DecisionEngine()
        self.performance = PerformanceEngine()

        self.markets = ["BTC/USD", "XAU/USD"]
        self.paper_balance = 1000.0

    @staticmethod
    def valid_number(value):

        if isinstance(value, bool) or value is None:
            return False

        try:
            return math.isfinite(float(value))
        except (TypeError, ValueError, OverflowError):
            return False

    @staticmethod
    def format_number(value, decimals=4):

        try:
            number = float(value)

            if not math.isfinite(number):
                return "Unavailable"

            return f"{number:,.{decimals}f}"

        except (TypeError, ValueError, OverflowError):
            return "Unavailable"

    @staticmethod
    def get_reasons(data):

        if not isinstance(data, dict):
            return []

        reasons = data.get("reasons", [])

        if not isinstance(reasons, list):
            return []

        return [str(item) for item in reasons[:10]]

    @staticmethod
    def safe_analyze(engine, candles, name):

        try:
            result = engine.analyze(candles)

            if not isinstance(result, dict):
                raise ValueError("Invalid analysis result")

            if result.get("status") == "ERROR":
                raise ValueError("Analysis returned ERROR")

            return result

        except Exception:

            logger.exception("%s analysis failed", name)

            return {
                "status": "ERROR",
                "reasons": ["Analysis unavailable"]
            }

    def normalize_candles(self, candles):

        if isinstance(candles, pd.DataFrame):
            frame = candles.copy()

        elif isinstance(candles, (list, tuple)):

            if not candles:
                raise ValueError("Empty candle collection")

            if isinstance(candles[0], dict):
                frame = pd.DataFrame(candles)
            else:
                frame = pd.DataFrame(
                    candles,
                    columns=[
                        "timestamp", "open", "high",
                        "low", "close", "volume"
                    ]
                )

        else:
            raise ValueError("Invalid candle collection type")

        frame.columns = [
            str(column).strip().lower()
            for column in frame.columns
        ]

        missing = [
            column for column in self.REQUIRED_OHLCV
            if column not in frame.columns
        ]

        if missing:
            raise ValueError(
                "Missing OHLCV columns: " + ", ".join(missing)
            )

        if len(frame) < 250:
            raise ValueError("Insufficient candle history")

        for column in self.REQUIRED_OHLCV:
            frame[column] = pd.to_numeric(
                frame[column], errors="coerce"
            )

        if frame[self.REQUIRED_OHLCV].isnull().any().any():
            raise ValueError("Candle data contains missing values")

        if not all(
            math.isfinite(float(value))
            for value in frame[
                self.REQUIRED_OHLCV
            ].to_numpy().flatten()
        ):
            raise ValueError("Invalid candle numbers")

        if (frame["close"] <= 0).any():
            raise ValueError("Invalid close prices")

        if (frame["open"] <= 0).any():
            raise ValueError("Invalid open prices")

        if (frame["low"] <= 0).any():
            raise ValueError("Invalid low prices")

        if (frame["high"] < frame["low"]).any():
            raise ValueError("Invalid high/low relationship")

        if (
            (frame["high"] < frame["open"]).any()
            or (frame["high"] < frame["close"]).any()
        ):
            raise ValueError("Invalid candle high")

        if (
            (frame["low"] > frame["open"]).any()
            or (frame["low"] > frame["close"]).any()
        ):
            raise ValueError("Invalid candle low")

        if (frame["volume"] < 0).any():
            raise ValueError("Invalid volume")

        return frame.reset_index(drop=True)

    def format_blocks(self, blocks):

        if not isinstance(blocks, list) or not blocks:
            return ["No candidate zones available."]

        lines = []

        for index, block in enumerate(blocks[-3:], 1):

            if not isinstance(block, dict):
                continue

            lines.append(
                f"{index}. Low: "
                f"{self.format_number(block.get('low'))} | "
                f"High: "
                f"{self.format_number(block.get('high'))}"
            )

        return lines or ["No valid candidate zones available."]

    @staticmethod
    def get_market_direction(structure, mtf):

        trend = str(
            structure.get("trend", "UNKNOWN")
        ).upper()

        alignment = str(
            mtf.get("alignment", "UNKNOWN")
        ).upper()

        if trend == "BEARISH" and "BEARISH" in alignment:
            return "BEARISH"

        if trend == "BULLISH" and "BULLISH" in alignment:
            return "BULLISH"

        if trend == "RANGING":
            return "RANGING"

        return "MIXED"

    @staticmethod
    def get_trend_strength(adx):

        try:
            adx = float(adx)

            if not math.isfinite(adx):
                return "UNAVAILABLE"

        except (TypeError, ValueError, OverflowError):
            return "UNAVAILABLE"

        if adx < 15:
            return "WEAK"

        if adx < 25:
            return "MODERATE"

        return "STRONG"

    def get_existing_open_signal(self, market):

        records = self.performance.open_signals()

        for record in records:

            if (
                isinstance(record, dict)
                and record.get("market") == market
            ):
                return record

        return None

    def analyze_market(
        self,
        market,
        candles,
        age_minutes,
        timeframe_data=None
    ):

        candles = self.normalize_candles(candles)

        if not self.valid_number(age_minutes):
            raise ValueError("Invalid market data age")

        age_minutes = float(age_minutes)

        if age_minutes < 0:
            raise ValueError("Negative market data age")

        if age_minutes > self.MAX_DATA_AGE_MINUTES:
            raise ValueError("Market data is too old")

        values = TechnicalIndicators.calculate(candles)

        if not isinstance(values, dict):
            raise ValueError("Invalid indicator calculation")

        strategy = self.strategy_engine.analyze(
            values, candles
        )

        if not isinstance(strategy, dict):
            raise ValueError("Invalid strategy result")

        valid_data, validation_errors = (
            self.validator.validate_with_reasons(
                market, values, strategy
            )
        )

        if not valid_data:

            error_lines = [
                f"• {error}"
                for error in validation_errors[:10]
            ]

            if not error_lines:
                error_lines = [
                    "Unknown validation error"
                ]

            return "\n".join([
                "💎 FANDOGH ULTIMATE AI PRO",
                "",
                f"📊 Market: {market}",
                "❌ Input validation: FAILED",
                "",
                "🔍 VALIDATION ERRORS:",
                *error_lines,
                "",
                "Analysis withheld.",
                "No paper signal was registered.",
                "",
                "EDUCATIONAL PAPER ANALYSIS ONLY"
            ])

        analysis = self.signal_engine.analyze(
            values, strategy
        )

        if not isinstance(analysis, dict):
            raise ValueError("Invalid signal engine result")

        structure = self.safe_analyze(
            self.market_intelligence,
            candles,
            "Market Intelligence"
        )

        liquidity = self.safe_analyze(
            self.liquidity_engine,
            candles,
            "Liquidity Engine"
        )

        order_blocks = self.safe_analyze(
            self.order_block_engine,
            candles,
            "Order Block Engine"
        )

        if not isinstance(timeframe_data, dict):
            timeframe_data = {}

        try:

            mtf = self.multi_timeframe.analyze(
                timeframe_data
            )

            if not isinstance(mtf, dict):
                raise ValueError("Invalid MTF result")

            if mtf.get("status") == "ERROR":
                raise ValueError("MTF returned ERROR")

        except Exception:

            logger.exception("MTF analysis failed")

            mtf = {
                "status": "ERROR",
                "alignment": "UNAVAILABLE",
                "overall_trend": "UNAVAILABLE",
                "timeframes": {},
                "bullish_timeframes": 0,
                "bearish_timeframes": 0,
                "neutral_timeframes": 0,
                "valid_timeframes": 0
            }

        valid_timeframes = mtf.get("valid_timeframes", 0)

        if (
            isinstance(valid_timeframes, bool)
            or not isinstance(valid_timeframes, int)
        ):
            valid_timeframes = 0

        analysis_components_ok = (
            structure.get("status") == "OK"
            and liquidity.get("status") == "OK"
            and order_blocks.get("status") == "OK"
            and mtf.get("status") in ("OK", "PARTIAL")
            and valid_timeframes >= 1
        )

        decision_indicators = {
            "price": values.get("price"),
            "adx": values.get("adx"),
            "ema20": values.get("ema20"),
            "ema50": values.get("ema50"),
            "ema100": values.get("ema100"),
            "ema200": values.get("ema200"),
            "rsi": values.get("rsi"),
            "macd_histogram": values.get(
                "macd_histogram",
                values.get("macd_hist")
            ),
            "atr": values.get("atr"),
            "plus_di": values.get(
                "plus_di", values.get("plusDI")
            ),
            "minus_di": values.get(
                "minus_di", values.get("minusDI")
            )
        }

        required_fields = (
            "price", "adx", "ema20", "ema50",
            "ema200", "rsi", "macd_histogram",
            "atr", "plus_di", "minus_di"
        )

        missing_fields = [
            key for key in required_fields
            if not self.valid_number(
                decision_indicators.get(key)
            )
        ]

        if missing_fields:
            logger.warning(
                "%s missing decision indicators: %s",
                market, ", ".join(missing_fields)
            )

        decision_structure = dict(structure)

        decision_structure["market_trend"] = structure.get(
            "trend", "UNKNOWN"
        )

        try:

            decision = self.decision_engine.analyze(
                indicators=decision_indicators,
                strategy=strategy,
                market_structure=decision_structure,
                liquidity=liquidity,
                order_blocks=order_blocks,
                multi_timeframe=mtf
            )

            if not isinstance(decision, dict):
                raise ValueError("Invalid decision result")

        except Exception:

            logger.exception("Decision engine failed")

            decision = {
                "decision": "WAIT",
                "direction": "NONE",
                "analytical_direction": "NONE",
                "long_score": 0,
                "short_score": 0,
                "score_difference": 0,
                "confidence": 0,
                "reasons": ["Decision engine unavailable"],
                "status": "ERROR"
            }

        decision_direction = str(
            decision.get("direction", "NONE")
        ).upper()

        analytical_direction = str(
            decision.get("analytical_direction", "NONE")
        ).upper()

        if analytical_direction not in ("LONG", "SHORT"):
            analytical_direction = "NONE"

        signal_direction = str(
            analysis.get("signal", "WAIT")
        ).upper()

        final_direction = "NONE"

        if (
            decision_direction in ("LONG", "SHORT")
            and signal_direction == decision_direction
            and not missing_fields
            and analysis_components_ok
            and decision.get("status") != "ERROR"
        ):
            final_direction = decision_direction

        else:
            logger.info(
                "%s remains WAIT: decision=%s signal=%s components_ok=%s",
                market,
                decision_direction,
                signal_direction,
                analysis_components_ok
            )

        trend_strength = self.get_trend_strength(
            values.get("adx")
        )

        market_direction = self.get_market_direction(
            structure, mtf
        )

        def metric(key, decimals=4):
            return self.format_number(
                values.get(key), decimals
            )

        report = [
            "💎 FANDOGH ULTIMATE AI PRO",
            "",
            f"📊 Market: {market}",
            f"💰 Price: {metric('price')}",
            "",
            "📈 TREND ANALYSIS",
            f"EMA20: {metric('ema20')}",
            f"EMA50: {metric('ema50')}",
            f"EMA100: {metric('ema100')}",
            f"EMA200: {metric('ema200')}",
            f"ADX14: {metric('adx', 2)}",
            f"+DI: {metric('plus_di', 2)}",
            f"-DI: {metric('minus_di', 2)}",
            f"Market direction: {market_direction}",
            f"Trend strength: {trend_strength}",
            "",
            "⚡ MOMENTUM ANALYSIS",
            f"RSI14: {metric('rsi', 2)}",
            f"MACD Histogram: {metric('macd_hist', 5)}",
            f"Stochastic K: {metric('stoch_k', 2)}",
            f"Stochastic D: {metric('stoch_d', 2)}",
            f"CCI20: {metric('cci', 2)}",
            f"ROC10: {metric('roc', 2)}%",
            "",
            "📊 VOLATILITY & VOLUME",
            f"ATR14: {metric('atr')}",
            f"VWAP: {metric('vwap')}",
            f"OBV: {metric('obv', 2)}",
            f"BB Upper: {metric('bb_upper')}",
            f"BB Middle: {metric('bb_middle')}",
            f"BB Lower: {metric('bb_lower')}",
            "",
            "🧠 STRATEGY ENGINE",
            f"Strategy result: {strategy.get('signal', 'WAIT')}",
            f"Analysis status: {analysis.get('status', 'Unavailable')}",
            f"Signal engine direction: {signal_direction}",
            f"Long score: {strategy.get('long_score', 0)}",
            f"Short score: {strategy.get('short_score', 0)}",
            f"Long votes: {strategy.get('long_votes', 0)}",
            f"Short votes: {strategy.get('short_votes', 0)}",
            "",
            "🔍 STRATEGY DETAILS"
        ]

        strategies = strategy.get("strategies", [])

        if isinstance(strategies, list):

            for item in strategies:

                if not isinstance(item, dict):
                    continue

                report.append(
                    f"{item.get('name', 'Strategy')}: "
                    f"{item.get('direction', 'N/A')} "
                    f"(score: {item.get('score', 0)})"
                )

                for reason in self.get_reasons(item):
                    report.append(f"  • {reason}")

        structure_event = structure.get(
            "structure_event",
            structure.get("event", "NONE")
        )

        report.extend([
            "",
            "🏛 MARKET STRUCTURE INTELLIGENCE",
            f"Status: {structure.get('status', 'Unavailable')}",
            f"Market trend: {structure.get('trend', 'UNKNOWN')}",
            f"Structure: {structure.get('structure', 'UNKNOWN')}",
            f"Structure event: {structure_event}",
            f"Swing high: {self.format_number(structure.get('swing_high'))}",
            f"Swing low: {self.format_number(structure.get('swing_low'))}",
            f"Liquidity sweep: {structure.get('liquidity_sweep', 'NONE')}",
            f"Equal highs: {structure.get('equal_highs', False)}",
            f"Equal lows: {structure.get('equal_lows', False)}",
            f"Fair Value Gap: {structure.get('fvg', 'NONE')}",
            f"FVG size: {self.format_number(structure.get('fvg_size'))}",
            "",
            "Structure observations:"
        ])

        report.extend(
            f"• {reason}"
            for reason in self.get_reasons(structure)
        )

        buy_levels = liquidity.get(
            "buy_side_liquidity", []
        )

        sell_levels = liquidity.get(
            "sell_side_liquidity", []
        )

        if not isinstance(buy_levels, (list, tuple)):
            buy_levels = []

        if not isinstance(sell_levels, (list, tuple)):
            sell_levels = []

        report.extend([
            "",
            "💧 LIQUIDITY ENGINE",
            f"Status: {liquidity.get('status', 'Unavailable')}",
            f"Buy-side levels: {buy_levels}",
            f"Sell-side levels: {sell_levels}",
            f"Equal highs: {liquidity.get('equal_highs', False)}",
            f"Equal lows: {liquidity.get('equal_lows', False)}",
            f"Buy-side sweep: {liquidity.get('buy_side_sweep', False)}",
            f"Sell-side sweep: {liquidity.get('sell_side_sweep', False)}",
            f"Liquidity sweep: {liquidity.get('liquidity_sweep', 'NONE')}",
            f"Volume expansion: {liquidity.get('volume_expansion', False)}",
            "",
            "Liquidity observations:"
        ])

        report.extend(
            f"• {reason}"
            for reason in self.get_reasons(liquidity)
        )

        report.extend([
            "",
            "📦 ORDER BLOCK ENGINE",
            f"Status: {order_blocks.get('status', 'Unavailable')}",
            "Bullish order blocks:"
        ])

        report.extend(
            self.format_blocks(
                order_blocks.get("bullish_order_blocks", [])
            )
        )

        report.append("Bearish order blocks:")

        report.extend(
            self.format_blocks(
                order_blocks.get("bearish_order_blocks", [])
            )
        )

        demand = order_blocks.get("nearest_demand")
        supply = order_blocks.get("nearest_supply")

        report.extend([
            "",
            "
:::
