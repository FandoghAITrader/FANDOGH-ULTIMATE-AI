"""Isolated, read-only shadow analysis for the experimental signal pipeline.

This module deliberately never calls UltimateAI.run(), register_and_send(), or
any Telegram send method. Its only persistent output is a local observation
JSON file and the opportunity audit inside a temporary working directory.
"""
import json
import logging
import os
import signal
import tempfile
import threading
from datetime import datetime, timezone
from unittest.mock import patch

import market_data
from market_data import fetch_market_data
from ultimate_ai import UltimateAI


logger = logging.getLogger("FANDOGH_SHADOW")
SHADOW_FETCH_DEADLINE_SECONDS = 120
SHADOW_REQUEST_TIMEOUT_SECONDS = 5


class ShadowTelegram:
    """Fail-closed Telegram stub: shadow runs must never send messages."""

    def send_signal(self, *_args, **_kwargs):
        raise RuntimeError("Telegram is disabled in shadow mode")

    def send_status(self, *_args, **_kwargs):
        raise RuntimeError("Telegram is disabled in shadow mode")

    def close(self):
        return None


def _fetch_with_deadline(fetcher):
    """Apply a hard wall-clock deadline to the complete market-data fetch."""
    if threading.current_thread() is not threading.main_thread():
        raise RuntimeError("Shadow fetch deadline requires the main thread")

    previous_handler = signal.getsignal(signal.SIGALRM)

    def deadline_handler(_signum, _frame):
        raise TimeoutError(
            f"Shadow market-data fetch exceeded "
            f"{SHADOW_FETCH_DEADLINE_SECONDS} seconds"
        )

    signal.signal(signal.SIGALRM, deadline_handler)
    signal.setitimer(signal.ITIMER_REAL, SHADOW_FETCH_DEADLINE_SECONDS)
    try:
        return fetcher()
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, previous_handler)


def run_shadow_cycle(
    fetcher=fetch_market_data,
    bot_factory=UltimateAI,
    output_path="shadow_observation.json",
):
    """Run analysis only; never create paper positions or send notifications."""
    original_cwd = os.getcwd()
    observation = {
        "mode": "SHADOW_READ_ONLY",
        "started_at": datetime.now(timezone.utc).isoformat(),
        "markets": {},
        "opportunity_audit": [],
    }
    bot = None

    try:
        with tempfile.TemporaryDirectory(prefix="fandogh-shadow-") as state_dir:
            os.chdir(state_dir)
            with patch("ultimate_ai.TelegramBot", ShadowTelegram):
                bot = bot_factory(
                    performance_filename=os.path.join(state_dir, "performance.json")
                )

            original_request = market_data._get_historical_page

            def bounded_request(params, retries=4, url=None):
                # Shadow-only: one attempt and a short socket timeout.
                return original_request(params, retries=1, url=url)

            try:
                with patch(
                    "market_data.TIMEOUT", SHADOW_REQUEST_TIMEOUT_SECONDS
                ), patch("market_data._get_historical_page", bounded_request):
                    market_results = _fetch_with_deadline(fetcher)
                if not isinstance(market_results, dict):
                    raise RuntimeError("Market data response must be a dictionary")
            except Exception as error:
                logger.exception("Shadow market-data fetch failed")
                market_results = {
                    market: {
                        "status": "ERROR",
                        "error": f"SHADOW_FETCH_ERROR:{type(error).__name__}:{error}",
                    }
                    for market in bot.MARKETS
                }

            for market in bot.MARKETS:
                item = market_results.get(market)
                market_result = {
                    "data_status": (
                        item.get("status", "UNKNOWN")
                        if isinstance(item, dict) else "MISSING"
                    ),
                    "data_age_minutes": (
                        item.get("age_minutes")
                        if isinstance(item, dict) else None
                    ),
                    "data_source": (
                        item.get("data_source")
                        if isinstance(item, dict) else None
                    ),
                    "source_symbol": (
                        item.get("source_symbol")
                        if isinstance(item, dict) else None
                    ),
                    "analysis_status": "SKIPPED",
                    "candidate_signal": False,
                    "direction": None,
                }

                if not isinstance(item, dict) or item.get("status") != "OK":
                    market_result["reason"] = (
                        item.get("error", "Market data unavailable")
                        if isinstance(item, dict) else "Market data unavailable"
                    )
                    observation["markets"][market] = market_result
                    continue

                try:
                    payload = bot.analyze_market(market, item)
                    market_result["analysis_status"] = "OK"
                    market_result["candidate_signal"] = payload is not None
                    if isinstance(payload, dict):
                        signal_value = payload.get("signal")
                        if isinstance(signal_value, dict):
                            market_result["direction"] = signal_value.get("signal")
                        elif isinstance(signal_value, str):
                            market_result["direction"] = signal_value
                        market_result["quality_score"] = payload.get("quality_score")
                except Exception as error:
                    logger.exception("%s shadow analysis failed", market)
                    market_result["analysis_status"] = "ERROR"
                    market_result["reason"] = type(error).__name__

                observation["markets"][market] = market_result

            audit_path = os.path.join(state_dir, "opportunities.json")
            if os.path.exists(audit_path):
                with open(audit_path, "r", encoding="utf-8") as handle:
                    audit = json.load(handle)
                if isinstance(audit, list):
                    observation["opportunity_audit"] = audit

    finally:
        try:
            if bot is not None:
                telegram = getattr(bot, "telegram", None)
                close = getattr(telegram, "close", None)
                if callable(close):
                    close()
        except Exception:
            logger.exception("Shadow Telegram stub cleanup failed")
        finally:
            os.chdir(original_cwd)

    observation["completed_at"] = datetime.now(timezone.utc).isoformat()
    destination = os.path.abspath(output_path)
    os.makedirs(os.path.dirname(destination), exist_ok=True)
    temporary = destination + ".tmp"
    with open(temporary, "w", encoding="utf-8") as handle:
        json.dump(observation, handle, ensure_ascii=False, indent=2, allow_nan=False)
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(temporary, destination)

    print(json.dumps({
        "mode": observation["mode"],
        "markets": observation["markets"],
        "opportunity_count": len(observation["opportunity_audit"]),
        "output": destination,
    }, ensure_ascii=False, indent=2))
    return observation


if __name__ == "__main__":
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
    )
    run_shadow_cycle()
