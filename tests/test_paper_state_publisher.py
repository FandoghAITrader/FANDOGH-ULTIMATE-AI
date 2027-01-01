import os
import subprocess
import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path

from paper_state_publisher import STATE_FILES, _git, publish_encrypted_state


class PaperStatePublisherTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.remote = self.root / "remote.git"
        self.repo = self.root / "repo"
        self.state = self.root / "encrypted"
        self.state.mkdir()
        subprocess.run(["git", "init", "--bare", str(self.remote)], check=True, capture_output=True)
        subprocess.run(["git", "init", "-b", "main", str(self.repo)], check=True, capture_output=True)
        self.git(self.repo, "config", "user.name", "FANDOGH test")
        self.git(self.repo, "config", "user.email", "test@example.invalid")
        (self.repo / "source.txt").write_text("source\n", encoding="utf-8")
        self.git(self.repo, "add", "source.txt")
        self.git(self.repo, "commit", "-m", "initial source")
        self.git(self.repo, "remote", "add", "origin", str(self.remote))
        self.git(self.repo, "push", "origin", "main")
        for name in STATE_FILES:
            (self.state / name).write_bytes((name + "-v1").encode())

    def git(self, cwd, *args, check=True):
        return subprocess.run(
            ["git", "-C", str(cwd), *args],
            check=check,
            capture_output=True,
            text=True,
        ).stdout.strip()

    def remote_count(self):
        return self.git(self.remote, "rev-list", "--count", "refs/heads/paper-state")

    def test_history_is_preserved_until_backup_approval_then_compacted(self):
        first = publish_encrypted_state(self.state, "snapshot one", self.repo)
        self.assertEqual(self.remote_count(), "1")
        self.assertEqual(
            self.git(self.remote, "show", "refs/heads/paper-state:performance.json.enc"),
            "performance.json.enc-v1",
        )

        for name in STATE_FILES:
            (self.state / name).write_bytes((name + "-v2").encode())
        second = publish_encrypted_state(self.state, "snapshot two", self.repo)

        self.assertNotEqual(first, second)
        self.assertEqual(self.remote_count(), "2")
        self.assertEqual(
            self.git(self.remote, "show", "refs/heads/paper-state:performance.json.enc"),
            "performance.json.enc-v2",
        )

        for name in STATE_FILES:
            (self.state / name).write_bytes((name + "-v3").encode())
        with patch.dict(os.environ, {"PAPER_STATE_HISTORY_BACKUP_SHA": second}):
            third = publish_encrypted_state(self.state, "verified compacted snapshot", self.repo)

        self.assertNotEqual(second, third)
        self.assertEqual(self.remote_count(), "1")
        self.assertEqual(
            self.git(self.remote, "show", "refs/heads/paper-state:performance.json.enc"),
            "performance.json.enc-v3",
        )
        self.assertEqual(
            self.git(self.repo, "show", "HEAD:source.txt"),
            "source",
        )

    def test_stale_backup_sha_never_compacts_current_branch(self):
        publish_encrypted_state(self.state, "snapshot one", self.repo)
        for name in STATE_FILES:
            (self.state / name).write_bytes((name + "-v2").encode())
        with patch.dict(os.environ, {"PAPER_STATE_HISTORY_BACKUP_SHA": "0" * 40}):
            publish_encrypted_state(self.state, "snapshot with stale approval", self.repo)
        self.assertEqual(self.remote_count(), "2")

    def test_missing_or_empty_state_fails_before_remote_update(self):
        (self.state / "opportunities.json.enc").write_bytes(b"")
        with self.assertRaisesRegex(RuntimeError, "missing or empty"):
            publish_encrypted_state(self.state, "invalid snapshot", self.repo)
        self.assertEqual(
            self.git(self.remote, "branch", "--list", "paper-state"),
            "",
        )

    def test_paper_state_is_exactly_three_files(self):
        publish_encrypted_state(self.state, "snapshot", self.repo)
        names = set(self.git(self.remote, "ls-tree", "--name-only", "-r", "refs/heads/paper-state").splitlines())
        self.assertEqual(names, set(STATE_FILES))


    def test_git_failure_reports_redacted_stderr(self):
        completed = subprocess.CompletedProcess(
            args=["git"],
            returncode=1,
            stdout="",
            stderr="remote rejected request using secret-token-value",
        )
        with (
            patch.dict(os.environ, {"GITHUB_TOKEN": "secret-token-value"}),
            patch("paper_state_publisher.subprocess.run", return_value=completed),
        ):
            with self.assertRaisesRegex(RuntimeError, "remote rejected") as raised:
                _git(self.repo, "push", "origin", "paper-state")

        self.assertNotIn("secret-token-value", str(raised.exception))
        self.assertIn("[REDACTED]", str(raised.exception))


if __name__ == "__main__":
    unittest.main()
