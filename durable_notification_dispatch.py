import logging
import shutil
import subprocess
from pathlib import Path

from performance_engine import PerformanceEngine
from run_cycle import (
    claim_deferred_status_notifications,
    deliver_claimed_status_notifications,
    load_report_state,
    save_report_state,
)
from state_store import encrypt_state
from telegram_bot import TelegramBot
from ultimate_ai import UltimateAI


logger = logging.getLogger("FANDOGH_DURABLE_DISPATCH")
STATE_FILES = (
    "performance.json.enc",
    "report_state.json.enc",
    "opportunities.json.enc",
)


def run_git(args, check=True):
    return subprocess.run(
        ["git", *args],
        check=check,
        capture_output=True,
        text=True,
    )


def publish_encrypted_state(message):
    """Commit encrypted state to paper-state; caller must do this before network I/O."""
    encrypt_state(".paper-state")
    run_git(["config", "user.name", "github-actions[bot]"])
    run_git(["config", "user.email", "41898282+github-actions[bot]@users.noreply.github.com"])

    worktree = Path("../paper-state")
    if worktree.exists():
        run_git(["worktree", "remove", "--force", str(worktree)], check=False)

    remote = run_git(
        ["ls-remote", "--heads", "origin", "refs/heads/paper-state"],
        check=True,
    ).stdout.strip()

    if remote:
        run_git(["fetch", "--depth=1", "origin", "+refs/heads/paper-state:refs/remotes/origin/paper-state"])
        run_git(["worktree", "add", "--detach", str(worktree), "origin/paper-state"])
        run_git(["-C", str(worktree), "switch", "-C", "paper-state", "--no-track", "origin/paper-state"])
    else:
        run_git(["worktree", "add", "--detach", str(worktree), "HEAD"])
        run_git(["-C", str(worktree), "switch", "--orphan", "paper-state"])
        run_git(["-C", str(worktree), "rm", "-rf", "--ignore-unmatch", "."])

    try:
        for filename in STATE_FILES:
            shutil.copy2(Path(".paper-state") / filename, worktree / filename)
        run_git(["-C", str(worktree), "add", "-f", *STATE_FILES])
        changed = run_git(["-C", str(worktree), "diff", "--cached", "--quiet"], check=False)
        if changed.returncode == 0:
            logger.info("Encrypted PAPER state is unchanged; no branch update needed.")
            return False
        run_git(["-C", str(worktree), "commit", "-m", message])
        # A failed push aborts dispatch; no Telegram message is sent before this succeeds.
        run_git(["-C", str(worktree), "push", "origin", "paper-state"])
        logger.info("Published encrypted PAPER state checkpoint: %s", message)
        return True
    finally:
        run_git(["worktree", "remove", "--force", str(worktree)], check=False)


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
