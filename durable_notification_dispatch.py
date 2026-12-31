import logging
from pathlib import Path

from performance_engine import PerformanceEngine
from run_cycle import (
    claim_deferred_status_notifications,
    deliver_claimed_status_notifications,
    load_report_state,
    save_report_state,
)
from paper_state_publisher import publish_encrypted_state as publish_state_snapshot
from state_store import encrypt_state
from telegram_bot import TelegramBot
from ultimate_ai import UltimateAI


logger = logging.getLogger("FANDOGH_DURABLE_DISPATCH")
STATE_FILES = (
    "performance.json.enc",
    "report_state.json.enc",
    "opportunities.json.enc",
)


def publish_encrypted_state(message):
    """Encrypt and publish the latest snapshot before any Telegram network I/O."""
    encrypt_state(".paper-state")
    return publish_state_snapshot(".paper-state", message)


def main():
    logging.basicConfig(level=logging.INFO)
    engine = PerformanceEngine()
    telegram = TelegramBot()
    bot = UltimateAI.__new__(UltimateAI)
    bot.performance = engine
    bot.telegram = telegram

    try:
        report_state_before = (
            Path("report_state.json").read_bytes()
            if Path("report_state.json").is_file()
            else b""
        )
        report_state = load_report_state()
        report_state_recovered = (
            Path("report_state.json").read_bytes() != report_state_before
        )

        claimed = bot.claim_pending_notifications(strict=True)
        claimed_status = claim_deferred_status_notifications(report_state)
        if claimed_status:
            save_report_state(report_state)

        any_claims = bool(claimed["signals"] or claimed["events"] or claimed_status)
        recovered = bool(engine._startup_recovered_notifications or report_state_recovered)

        if not any_claims:
            if recovered:
                publish_encrypted_state("Recover ambiguous Telegram delivery claims")
            logger.info("No pending Telegram notifications to deliver.")
            return

        # Critical ordering: the remote paper-state branch must contain IN_FLIGHT
        # before any Telegram request can occur.
        publish_encrypted_state("Persist Telegram delivery claims before network send")

        bot.deliver_claimed_notifications()
        status_result = deliver_claimed_status_notifications(telegram, report_state)
        engine.save()
        save_report_state(report_state)

        # If this final publish fails, the remote branch still contains IN_FLIGHT;
        # startup recovery converts it to DELIVERY_UNKNOWN and prevents duplicates.
        publish_encrypted_state("Persist Telegram delivery outcomes")
        logger.info(
            "Durable Telegram dispatch complete: signals=%s events=%s status_sent=%s status_unknown=%s",
            claimed["signals"],
            claimed["events"],
            status_result["sent"],
            status_result["unknown"],
        )
    finally:
        telegram.close()


if __name__ == "__main__":
    main()
