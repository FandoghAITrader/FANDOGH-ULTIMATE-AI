"""Publish encrypted PAPER state with backup-gated history compaction.

Until an operator verifies an external backup and sets
PAPER_STATE_HISTORY_BACKUP_SHA to the exact backed-up paper-state SHA, updates
remain fast-forward commits. That approval is one-shot: it only applies while
the remote branch still equals the backed-up SHA. Every push uses
force-with-lease against the exact remote SHA observed before publishing.
"""
import argparse
import logging
import os
import re
import shutil
import subprocess
import tempfile
import uuid
from pathlib import Path

STATE_FILES = (
    "performance.json.enc",
    "report_state.json.enc",
    "opportunities.json.enc",
)
BRANCH = "paper-state"
BACKUP_SHA_APPROVAL_ENV = "PAPER_STATE_HISTORY_BACKUP_SHA"
logger = logging.getLogger("FANDOGH_PAPER_STATE_PUBLISHER")


def _redact_git_diagnostics(value):
    """Remove credentials before exposing Git's stderr in Actions logs."""
    diagnostic = str(value or "")
    for name in (
        "GITHUB_TOKEN",
        "GH_TOKEN",
        "BOT_TOKEN",
        "CHAT_ID",
        "PAPER_STATE_ENCRYPTION_KEY",
        "ACTIONS_RUNTIME_TOKEN",
    ):
        secret = os.environ.get(name)
        if secret:
            diagnostic = diagnostic.replace(secret, "[REDACTED]")
    diagnostic = re.sub(
        r"(?i)(authorization:\s*bearer\s+)[^\s]+",
        r"\1[REDACTED]",
        diagnostic,
    )
    diagnostic = re.sub(
        r"https://[^/\s@]+@github\.com",
        "https://github.com",
        diagnostic,
        flags=re.IGNORECASE,
    )
    return diagnostic[:3000]


def _git(repository, *args, check=True):
    command = ["git", "-C", str(repository), *args]
    try:
        result = subprocess.run(
            command,
            check=False,
            capture_output=True,
            text=True,
        )
    except OSError as exc:
        raise RuntimeError(f"Unable to execute Git command: {exc}") from exc

    if check and result.returncode:
        detail = _redact_git_diagnostics(result.stderr or result.stdout)
        if not detail:
            detail = "Git returned no diagnostic output."
        safe_command = _redact_git_diagnostics(" ".join(str(part) for part in command))
        logger.error(
            "Git command failed (exit=%s): %s; stderr=%s",
            result.returncode,
            safe_command,
            detail,
        )
        raise RuntimeError(
            f"Git command failed with exit code {result.returncode}: "
            f"{safe_command}; {detail}"
        )
    return result


def publish_encrypted_state(encrypted_dir, message, repository="."):
    """Publish a complete encrypted snapshot, compacting only after explicit approval."""
    repository = Path(repository).resolve()
    encrypted_dir = Path(encrypted_dir).resolve()
    if not repository.is_dir():
        raise RuntimeError("Git repository directory is unavailable.")
    if not message or not message.strip():
        raise ValueError("A non-empty PAPER-state commit message is required.")

    for filename in STATE_FILES:
        path = encrypted_dir / filename
        if not path.is_file() or path.stat().st_size == 0:
            raise RuntimeError(
                f"Required encrypted PAPER-state file is missing or empty: {filename}"
            )

    approved_backup_sha = os.environ.get(BACKUP_SHA_APPROVAL_ENV, "").strip().lower()
    _git(repository, "config", "user.name", "github-actions[bot]")
    _git(
        repository,
        "config",
        "user.email",
        "41898282+github-actions[bot]@users.noreply.github.com",
    )

    remote_result = _git(
        repository, "ls-remote", "--heads", "origin", f"refs/heads/{BRANCH}"
    )
    remote_lines = [
        line.split() for line in remote_result.stdout.splitlines() if line.strip()
    ]
    if len(remote_lines) > 1:
        raise RuntimeError("Remote PAPER-state branch lookup returned ambiguous refs.")
    expected_sha = remote_lines[0][0] if remote_lines else ""

    with tempfile.TemporaryDirectory(prefix="fandogh-paper-state-") as temp:
        worktree = Path(temp) / "worktree"
        if expected_sha:
            _git(
                repository,
                "fetch",
                "--depth=1",
                "origin",
                f"+refs/heads/{BRANCH}:refs/remotes/origin/{BRANCH}",
            )
            fetched_sha = _git(
                repository, "rev-parse", f"refs/remotes/origin/{BRANCH}"
            ).stdout.strip()
            if fetched_sha != expected_sha:
                raise RuntimeError(
                    "PAPER-state branch changed during fetch; refusing to publish."
                )
            start_point = f"refs/remotes/origin/{BRANCH}"
        else:
            start_point = "HEAD"

        _git(repository, "worktree", "add", "--detach", str(worktree), start_point)
        snapshot_branch = "paper-state-snapshot-" + uuid.uuid4().hex
        try:
            # Never silently discard unrecognized state-branch files.
            existing_paths = set(
                _git(
                    worktree, "ls-tree", "-r", "--name-only", "HEAD"
                ).stdout.splitlines()
            )
            if expected_sha and existing_paths != set(STATE_FILES):
                raise RuntimeError(
                    "PAPER-state branch contains unexpected files; refusing snapshot replacement."
                )

            # First publication must create a state-only orphan branch. Existing
            # history is compacted only after a separately verified backup is approved.
            compact_approved = bool(expected_sha) and bool(approved_backup_sha) and expected_sha.lower() == approved_backup_sha
            rewrite_history = (not expected_sha) or compact_approved
            if rewrite_history:
                _git(worktree, "switch", "--orphan", snapshot_branch)
                _git(worktree, "rm", "-rf", "--ignore-unmatch", ".")
                _git(worktree, "clean", "-fdx")

            for filename in STATE_FILES:
                shutil.copy2(encrypted_dir / filename, worktree / filename)

            _git(worktree, "add", "-f", *STATE_FILES)
            staged = set(
                _git(worktree, "diff", "--cached", "--name-only").stdout.splitlines()
            )
            if not staged:
                logger.info("Encrypted PAPER-state snapshot is unchanged.")
                return expected_sha
            if not staged.issubset(set(STATE_FILES)):
                raise RuntimeError(
                    "PAPER-state snapshot contains unexpected staged files."
                )

            _git(worktree, "commit", "-m", message)
            new_sha = _git(worktree, "rev-parse", "HEAD").stdout.strip()
            lease = f"--force-with-lease=refs/heads/{BRANCH}:{expected_sha}"
            _git(
                worktree,
                "push",
                lease,
                "origin",
                f"HEAD:refs/heads/{BRANCH}",
            )
            if rewrite_history and expected_sha:
                logger.warning(
                    "Compacted PAPER-state history after explicit backup approval."
                )
            elif expected_sha:
                if approved_backup_sha and not compact_approved:
                    logger.warning(
                        "Backup approval SHA does not match the current remote branch; "
                        "refusing to compact and publishing a fast-forward update."
                    )
                else:
                    logger.info(
                        "Published fast-forward PAPER-state update; no matching one-shot backup approval."
                    )
            else:
                logger.info("Initialized encrypted PAPER-state branch.")
            logger.info("Published encrypted PAPER-state snapshot: %s", new_sha)
            return new_sha
        finally:
            _git(
                repository,
                "worktree",
                "remove",
                "--force",
                str(worktree),
                check=False,
            )
            _git(repository, "branch", "-D", snapshot_branch, check=False)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "encrypted_dir",
        help="Directory containing the three encrypted PAPER-state files",
    )
    parser.add_argument("--message", required=True, help="Commit message")
    parser.add_argument(
        "--repository", default=".", help="Git repository (default: current directory)"
    )
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO)
    publish_encrypted_state(args.encrypted_dir, args.message, args.repository)


if __name__ == "__main__":
    main()
