"""Publish encrypted PAPER state as a single-commit snapshot.

The paper-state branch is a replaceable operational snapshot, not an audit log.
Every update is guarded by an explicit force-with-lease against the exact remote
SHA observed before publishing. A concurrent writer therefore fails closed.
"""
import argparse
import logging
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
logger = logging.getLogger("FANDOGH_PAPER_STATE_PUBLISHER")


def _git(repository, *args, check=True):
    return subprocess.run(
        ["git", "-C", str(repository), *args],
        check=check,
        capture_output=True,
        text=True,
    )


def publish_encrypted_state(encrypted_dir, message, repository="."):
    """Replace paper-state with one root commit containing the latest snapshot.

    No remote history is force-pushed unless the remote ref still equals the SHA
    observed at the beginning of this operation. Existing state files must all
    be present and non-empty. The caller must serialize writers across workflows.
    """
    repository = Path(repository).resolve()
    encrypted_dir = Path(encrypted_dir).resolve()
    if not repository.is_dir():
        raise RuntimeError("Git repository directory is unavailable.")
    if not message or not message.strip():
        raise ValueError("A non-empty PAPER-state commit message is required.")

    for filename in STATE_FILES:
        path = encrypted_dir / filename
        if not path.is_file() or path.stat().st_size == 0:
            raise RuntimeError(f"Required encrypted PAPER-state file is missing or empty: {filename}")

    _git(repository, "config", "user.name", "github-actions[bot]")
    _git(repository, "config", "user.email", "41898282+github-actions[bot]@users.noreply.github.com")

    remote_result = _git(repository, "ls-remote", "--heads", "origin", f"refs/heads/{BRANCH}")
    remote_lines = [line.split() for line in remote_result.stdout.splitlines() if line.strip()]
    if len(remote_lines) > 1:
        raise RuntimeError("Remote PAPER-state branch lookup returned ambiguous refs.")
    expected_sha = remote_lines[0][0] if remote_lines else ""

    snapshot_branch = "paper-state-snapshot-" + uuid.uuid4().hex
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
                raise RuntimeError("PAPER-state branch changed during fetch; refusing to publish.")
            start_point = f"refs/remotes/origin/{BRANCH}"
        else:
            start_point = "HEAD"

        _git(repository, "worktree", "add", "--detach", str(worktree), start_point)
        try:
            _git(worktree, "switch", "--orphan", snapshot_branch)
            _git(worktree, "rm", "-rf", "--ignore-unmatch", ".")
            _git(worktree, "clean", "-fdx")

            for filename in STATE_FILES:
                shutil.copy2(encrypted_dir / filename, worktree / filename)

            _git(worktree, "add", "-f", *STATE_FILES)
            _git(worktree, "diff", "--cached", "--quiet", check=False)
            staged = _git(worktree, "diff", "--cached", "--name-only").stdout.splitlines()
            if set(staged) != set(STATE_FILES):
                raise RuntimeError("PAPER-state snapshot contains unexpected or missing staged files.")

            _git(worktree, "commit", "-m", message)
            new_sha = _git(worktree, "rev-parse", "HEAD").stdout.strip()
            lease = f"--force-with-lease=refs/heads/{BRANCH}:{expected_sha}"
            _git(worktree, "push", lease, "origin", f"HEAD:refs/heads/{BRANCH}")
            logger.info("Published single-commit encrypted PAPER-state snapshot: %s", new_sha)
            return new_sha
        finally:
            _git(repository, "worktree", "remove", "--force", str(worktree), check=False)
            _git(repository, "branch", "-D", snapshot_branch, check=False)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("encrypted_dir", help="Directory containing the three encrypted PAPER-state files")
    parser.add_argument("--message", required=True, help="Commit message")
    parser.add_argument("--repository", default=".", help="Git repository (default: current directory)")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO)
    publish_encrypted_state(args.encrypted_dir, args.message, args.repository)


if __name__ == "__main__":
    main()
