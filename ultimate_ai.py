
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
    REQUIRED_OHLCV = ["open", "high", "low", "close", "volume"]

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

        # Educational simulation only.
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

            return result

        except Exception:
            logger.exception("%s analysis failed", name)

            return {
                "status": "ERROR",
                "reasons": ["Analysis unavailable"]
            }

    def normalize_candles(self, candles):
        """
        Accept DataFrame, list, or tuple candle collections.
        Return a validated DataFrame for the analysis engines.
        """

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
                        "timestamp",
                        "open",
                        "high",
                        "low",
                        "close",
                        "volume"
                    ]
                )

        else:
            raise ValueError(
                "Invalid candle collection type: "
                + type(candles).__name__
            )

        frame.columns = [
            str(column).strip().lower()
            for column in frame.columns
        ]

        missing = [
            column
            for column in self.REQUIRED_OHLCV
            if column not in frame.columns
        ]

        if missing:
            raise ValueError(
                "Missing OHLCV columns: "
                + ", ".join(missing)
            )

        if len(frame) < 250:
            raise ValueError(
                f"Insufficient candle history: {len(frame)}"
            )

        for column in self.REQUIRED_OHLCV:
            frame[column] = pd.to_numeric(
                frame[column],
                errors="coerce"
            )

        if frame[self.REQUIRED_OHLCV].isnull().any().any():
            raise ValueError("Candle data contains missing values")

        if not all(
            math.isfinite(float(value))
            for value in frame[self.REQUIRED_OHLCV].to_numpy().flatten()
        ):
            raise ValueError("Candle data contains invalid numbers")

        if (frame["close"] <= 0).any():
            raise ValueError("Invalid close prices")

        if (frame["high"] < frame["low"]).any():
            raise ValueError("Invalid high/low relationship")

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
        try:
            records = self.performance.open_signals()

            for record in records:
                if (
                    isinstance(record, dict)
                    and record.get("market") == market
                ):
                    return record

        except Exception:
            logger.exception("Open signal lookup failed")

        return None

    def analyze_market(
        self,
        market,
        candles,
        age_minutes,
        timeframe_data=None
    ):

        # -------------------------------------------------
        # 0. CANDLE VALIDATION AND NORMALIZATION
        # -------------------------------------------------

        candles = self.normalize_candles(candles)

        if not self.valid_number(age_minutes):
            raise ValueError("Invalid market data age")

        age_minutes = float(age_minutes)

        if age_minutes < 0:
            raise ValueError("Negative market data age")

        if age_minutes > self.MAX_DATA_AGE_MINUTES:
            raise ValueError("Market data is too old")

        # -------------------------------------------------
        # 1. INDICATORS
        # -------------------------------------------------

        values = TechnicalIndicators.calculate(candles)

        if not isinstance(values, dict):
            raise ValueError("Invalid indicator calculation")

        # -------------------------------------------------
        # 2. STRATEGY
        # -------------------------------------------------

        strategy = self.strategy_engine.analyze(
            values,
            candles
        )

        if not isinstance(strategy, dict):
            raise ValueError("Invalid strategy result")

        # -------------------------------------------------
        # 3. INPUT VALIDATION
        # -------------------------------------------------

        valid_data = self.validator.validate(
            market,
            values,
            strategy
        )

        if not valid_data:
            return (
                "💎 FANDOGH ULTIMATE AI PRO\n\n"
                f"Market: {market}\n"
                "Input validation: FAILED\n"
                "Analysis withheld.\n\n"
                "EDUCATIONAL PAPER ANALYSIS ONLY"
            )

        # -------------------------------------------------
        # 4. SIGNAL ENGINE
        # -------------------------------------------------

        analysis = self.signal_engine.analyze(
            values,
            strategy
        )

        if not isinstance(analysis, dict):
            raise ValueError("Invalid signal engine result")

        # -------------------------------------------------
        # 5. MARKET INTELLIGENCE
        # -------------------------------------------------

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

        # -------------------------------------------------
        # 6. MULTI-TIMEFRAME
        # -------------------------------------------------

        if not isinstance(timeframe_data, dict):
            timeframe_data = {}

        try:
            mtf = self.multi_timeframe.analyze(
                timeframe_data
            )

            if not isinstance(mtf, dict):
                raise ValueError("Invalid MTF result")

        except Exception:
            logger.exception("MTF analysis failed")

            mtf = {
                "status": "ERROR",
                "alignment": "UNAVAILABLE",
                "overall_trend": "UNAVAILABLE",
                "timeframes": {},
                "bullish_timeframes": 0,
                "bearish_timeframes": 0,
                "neutral_timeframes": 0
            }

        # -------------------------------------------------
        # 7. DECISION INDICATORS
        # -------------------------------------------------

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
                "plus_di",
                values.get("plusDI")
            ),

            "minus_di": values.get(
                "minus_di",
                values.get("minusDI")
            )
        }

        required_fields = (
            "price",
            "adx",
            "ema20",
            "ema50",
            "ema200",
            "rsi",
            "macd_histogram",
            "atr",
            "plus_di",
            "minus_di"
        )

        missing_fields = [
            key
            for key in required_fields
            if not self.valid_number(
                decision_indicators.get(key)
            )
        ]

        if missing_fields:
            logger.warning(
                "%s missing decision indicators: %s",
                market,
                ", ".join(missing_fields)
            )

        decision_structure = dict(structure)

        decision_structure["market_trend"] = structure.get(
            "trend",
            "UNKNOWN"
        )

        # -------------------------------------------------
        # 8. DECISION ENGINE
        # -------------------------------------------------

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
                "long_score": 0,
                "short_score": 0,
                "score_difference": 0,
                "confidence": 0,
                "reasons": ["Decision engine unavailable"],
                "status": "ERROR"
            }

        # -------------------------------------------------
        # 9. ENGINE AGREEMENT
        # -------------------------------------------------

        decision_direction = str(
            decision.get("direction", "NONE")
        ).upper()

        signal_direction = str(
            analysis.get("signal", "WAIT")
        ).upper()

        final_direction = "NONE"

        if (
            decision_direction in ("LONG", "SHORT")
            and signal_direction == decision_direction
            and not missing_fields
            and decision.get("status") != "ERROR"
        ):
            final_direction = decision_direction

        else:
            logger.info(
                "%s remains WAIT: decision=%s signal=%s",
                market,
                decision_direction,
                signal_direction
            )

        # -------------------------------------------------
        # 10. REPORT PREPARATION
        # -------------------------------------------------

        adx = values.get("adx")

        trend_strength = self.get_trend_strength(adx)

        market_direction = self.get_market_direction(
            structure,
            mtf
        )

        def metric(key, decimals=4):
            return self.format_number(
                values.get(key),
                decimals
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

        # -------------------------------------------------
        # 11. MARKET STRUCTURE
        # -------------------------------------------------

        report.extend([
            "",
            "🏛 MARKET STRUCTURE INTELLIGENCE",
            f"Status: {structure.get('status', 'Unavailable')}",
            f"Market trend: {structure.get('trend', 'UNKNOWN')}",
            f"Structure: {structure.get('structure', 'UNKNOWN')}",
            f"Structure event: {structure.get('structure_event', 'NONE')}",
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

        # -------------------------------------------------
        # 12. LIQUIDITY
        # -------------------------------------------------

        report.extend([
            "",
            "💧 LIQUIDITY ENGINE",
            f"Status: {liquidity.get('status', 'Unavailable')}",
            f"Buy-side levels: {liquidity.get('buy_side_levels', liquidity.get('buy_sweep_levels', []))}",
            f"Sell-side levels: {liquidity.get('sell_side_levels', liquidity.get('sell_sweep_levels', []))}",
            f"Equal highs: {liquidity.get('equal_highs', False)}",
            f"Equal lows: {liquidity.get('equal_lows', False)}",
            f"Buy-side sweep: {liquidity.get('buy_side_sweep', False)}",
            f"Sell-side sweep: {liquidity.get('sell_side_sweep', False)}",
            f"Volume expansion: {liquidity.get('volume_expansion', False)}",
            "",
            "Liquidity observations:"
        ])

        report.extend(
            f"• {reason}"
            for reason in self.get_reasons(liquidity)
        )

        # -------------------------------------------------
        # 13. ORDER BLOCKS
        # -------------------------------------------------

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
            "Nearest demand: " + (
                f"{self.format_number(demand.get('low'))} - "
                f"{self.format_number(demand.get('high'))}"
                if isinstance(demand, dict)
                else "Unavailable"
            ),
            "Nearest supply: " + (
                f"{self.format_number(supply.get('low'))} - "
                f"{self.format_number(supply.get('high'))}"
                if isinstance(supply, dict)
                else "Unavailable"
            ),
            "",
            "Order block observations:"
        ])

        report.extend(
            f"• {reason}"
            for reason in self.get_reasons(order_blocks)
        )

        # -------------------------------------------------
        # 14. MULTI-TIMEFRAME REPORT
        # -------------------------------------------------

        report.extend([
            "",
            "🕒 MULTI-TIMEFRAME ANALYSIS",
            f"Overall trend: {mtf.get('overall_trend', 'UNAVAILABLE')}",
            f"Alignment: {mtf.get('alignment', 'UNAVAILABLE')}",
            f"Bullish timeframes: {mtf.get('bullish_timeframes', 0)}",
            f"Bearish timeframes: {mtf.get('bearish_timeframes', 0)}",
            f"Neutral timeframes: {mtf.get('neutral_timeframes', 0)}"
        ])

        timeframe_results = mtf.get("timeframes", {})

        if isinstance(timeframe_results, dict):
            for timeframe, result in timeframe_results.items():
                if isinstance(result, dict):
                    report.append(
                        f"{timeframe}: "
                        f"{result.get('trend', 'UNKNOWN')}"
                    )

        if not timeframe_data:
            report.append(
                "⚠️ Independent timeframe data unavailable."
            )

        # -------------------------------------------------
        # 15. FINAL DECISION
        # -------------------------------------------------

        report.extend([
            "",
            "🤖 AI DECISION ENGINE",
            f"Decision: {decision.get('decision', 'WAIT')}",
            f"Analytical direction: {final_direction}",
            f"Long score: {decision.get('long_score', 0)}",
            f"Short score: {decision.get('short_score', 0)}",
            f"Score difference: {decision.get('score_difference', 0)}"
        ])

        if final_direction in ("LONG", "SHORT"):
            report.append(
                "Confirmation score: "
                f"{decision.get('confidence', 0)}%"
            )
        else:
            report.append(
                "Confirmation score: Not applicable"
            )

        report.append("")
        report.append("Decision reasons:")

        report.extend(
            f"• {reason}"
            for reason in self.get_reasons(decision)
        )

        if missing_fields:
            report.extend([
                "",
                "Missing decision indicators: "
                + ", ".join(missing_fields)
            ])

        # -------------------------------------------------
        # 16. PAPER SIGNAL
        # -------------------------------------------------

        if final_direction in ("LONG", "SHORT"):

            try:
                price = values.get("price")
                atr = values.get("atr")

                if (
                    not self.valid_number(price)
                    or not self.valid_number(atr)
                    or float(price) <= 0
                    or float(atr) <= 0
                ):
                    raise ValueError("Invalid price or ATR")

                existing = self.get_existing_open_signal(market)

                if existing:
                    report.extend([
                        "",
                        "⏸ PAPER SIGNAL NOT REGISTERED",
                        "An open paper record already exists",
                        f"Existing record ID: {existing.get('id')}",
                        f"Existing direction: {existing.get('direction')}",
                        "Duplicate market record prevented."
                    ])

                else:
                    risk = self.risk_engine.calculate(
                        direction=final_direction,
                        entry=price,
                        atr=atr,
                        account_balance=self.paper_balance
                    )

                    if not isinstance(risk, dict):
                        raise ValueError("Invalid paper risk result")

                    required_keys = (
                        "entry",
                        "stop_loss",
                        "take_profits",
                        "risk_amount",
                        "risk_percent"
                    )

                    if any(key not in risk for key in required_keys):
                        raise ValueError("Incomplete paper risk result")

                    take_profits = risk["take_profits"]

                    if (
                        not isinstance(take_profits, (list, tuple))
                        or len(take_profits) != 3
                    ):
                        raise ValueError("Exactly three targets required")

                    record = {
                        "market": market,
                        "signal": final_direction,
                        "strategy": "AI_DECISION_ENGINE",
                        "entry": risk["entry"],
                        "stop_loss": risk["stop_loss"],
                        "take_profits": take_profits,
                        "risk": risk,
                        "quality_score": decision.get("confidence", 0),
                        "timeframe": "5m"
                    }

                    signal_id = self.performance.register_signal(record)

                    report.extend([
                        "",
                        "🎯 PAPER SIGNAL LEVELS",
                        f"Direction: {final_direction}",
                        f"Entry: {self.format_number(risk['entry'])}",
                        f"Stop Loss: {self.format_number(risk['stop_loss'])}",
                        f"TP1: {self.format_number(take_profits[0])}",
                        f"TP2: {self.format_number(take_profits[1])}",
                        f"TP3: {self.format_number(take_profits[2])}",
                        f"Risk Amount (paper): {risk['risk_amount']}",
                        f"Risk Percentage: {risk['risk_percent']}%",
                        f"Paper signal recorded: #{signal_id}",
                        "No real order was placed."
                    ])

            except Exception:
                logger.exception("Paper signal creation failed")

                report.extend([
                    "",
                    "⚠️ No paper signal recorded.",
                    "Risk calculation or registration failed."
                ])

        else:
            report.extend([
                "",
                "⏸ NO CONFIRMED DIRECTION",
                "Waiting for stronger agreement.",
                "No paper signal was registered."
            ])

        # -------------------------------------------------
        # 17. PERFORMANCE
        # -------------------------------------------------

        try:
            stats = self.performance.statistics()

            total_signals = stats.get("total_signals", 0)
            open_signals = stats.get("open_signals", 0)
            closed_signals = stats.get("closed_signals", 0)

        except Exception:
            logger.exception("Performance statistics failed")

            total_signals = "Unavailable"
            open_signals = "Unavailable"
            closed_signals = "Unavailable"

        report.extend([
            "",
            "📚 PAPER PERFORMANCE",
            f"Recorded signals: {total_signals}",
            f"Open records: {open_signals}",
            f"Closed records: {closed_signals}",
            "",
            "Input validation: PASSED",
            f"Decision readiness: {'BLOCKED' if missing_fields else 'INDICATORS AVAILABLE'}",
            f"Data age: {self.format_number(age_minutes, 1)} minutes",
            f"UTC: {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M')}",
            "",
            "EDUCATIONAL PAPER ANALYSIS ONLY",
            "No real orders. No live trading.",
            "Confirmation score is not a probability.",
            "Indicators are not guarantees."
        ])

        if market == "XAU/USD":
            report.extend([
                "",
                "Gold volume may represent tick volume,",
                "not centralized exchange trading volume."
            ])

        return "\n".join(report)

    # -----------------------------------------------------
    # MAIN RUNNER
    # -----------------------------------------------------

    def run(self):

        try:
            self.telegram.send_status(
                "FANDOGH ULTIMATE AI PRO\n"
                "Educational analysis started.\n"
                "PAPER ONLY."
            )

        except Exception:
            logger.exception("Telegram start status failed")

        try:
            markets = fetch_market_data()

        except Exception:
            logger.exception("Market data collection failed")

            self.telegram.send_message(
                "Market data collection failed."
            )
            return

        if not isinstance(markets, dict):
            self.telegram.send_message(
                "Invalid market data response."
            )
            return

        for market in self.markets:

            item = markets.get(market)

            if (
                not isinstance(item, dict)
                or item.get("status") != "OK"
            ):
                self.telegram.send_message(
                    f"{market}\nMarket data unavailable."
                )
                continue

            try:
                report = self.analyze_market(
                    market=market,
                    candles=item.get("candles"),
                    age_minutes=item.get("age_minutes"),
                    timeframe_data=item.get("timeframes", {})
                )

                self.telegram.send_message(report)

            except Exception:
                logger.exception(
                    "%s analysis failed",
                    market
                )

                self.telegram.send_message(
                    f"{market}\n"
                    "Analysis failed. Check GitHub Actions logs."
                )

        try:
            self.telegram.send_status(
                "FANDOGH ULTIMATE AI PRO\n"
                "Analysis cycle completed.\n"
                "PAPER ONLY."
            )

        except Exception:
            logger.exception(
                "Telegram completion status failed"
            )


if __name__ == "__main__":
    UltimateAI().run()
