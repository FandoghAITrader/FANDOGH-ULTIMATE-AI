import subprocess
import tempfile
import unittest
from pathlib import Path


class ShallowPaperStateWorktreeTests(unittest.TestCase):
    def git(self, cwd, *args):
        result = subprocess.run(
            ["git", *args],
            cwd=cwd,
            check=True,
            capture_output=True,
            text=True,
        )
        return result.stdout.strip()

    def test_shallow_fetch_can_restore_and_publish_state_without_full_history(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            remote = root / "remote.git"
            seed = root / "seed"
            clone = root / "shallow"
            worktree = root / "paper-state"

            self.git(root, "init", "--bare", str(remote))
            self.git(root, "init", "-b", "main", str(seed))
            self.git(seed, "config", "user.name", "FANDOGH test")
            self.git(seed, "config", "user.email", "fandogh-test@example.invalid")
            (seed / "code.txt").write_text("code\n", encoding="utf-8")
            self.git(seed, "add", "code.txt")
            self.git(seed, "commit", "-m", "main")
            self.git(seed, "remote", "add", "origin", str(remote))
            self.git(seed, "push", "origin", "main")

            self.git(seed, "switch", "--orphan", "paper-state")
            self.git(seed, "rm", "-rf", "--ignore-unmatch", ".")
            (seed / "state.enc").write_text("state-v1\n", encoding="utf-8")
            self.git(seed, "add", "state.enc")
            self.git(seed, "commit", "-m", "state v1")
            self.git(seed, "push", "origin", "paper-state")
            (seed / "state.enc").write_text("state-v2\n", encoding="utf-8")
            self.git(seed, "commit", "-am", "state v2")
            self.git(seed, "push", "origin", "paper-state")

            self.git(
                root,
                "clone",
                "--depth=1",
                "--branch",
                "main",
                f"file://{remote}",
                str(clone),
            )
            self.assertEqual(
                self.git(clone, "rev-parse", "--is-shallow-repository"),
                "true",
            )
            self.git(
                clone,
                "fetch",
                "--depth=1",
                "origin",
                "+refs/heads/paper-state:refs/remotes/origin/paper-state",
            )
            self.assertEqual(
                self.git(clone, "show", "origin/paper-state:state.enc"),
                "state-v2",
            )
            self.assertEqual(
                self.git(clone, "rev-list", "--count", "origin/paper-state"),
                "1",
            )

            self.git(clone, "worktree", "add", "--detach", str(worktree), "origin/paper-state")
            self.git(
                worktree,
                "switch",
                "-C",
                "paper-state",
                "--no-track",
                "origin/paper-state",
            )
            self.git(worktree, "config", "user.name", "FANDOGH test")
            self.git(worktree, "config", "user.email", "fandogh-test@example.invalid")
            (worktree / "state.enc").write_text("state-v3\n", encoding="utf-8")
            self.git(worktree, "add", "state.enc")
            self.git(worktree, "commit", "-m", "state v3")
            self.git(worktree, "push", "origin", "paper-state")

            self.assertEqual(
                self.git(remote, "show", "refs/heads/paper-state:state.enc"),
                "state-v3",
            )
            self.assertEqual(
                self.git(remote, "rev-list", "--count", "refs/heads/paper-state"),
                "3",
            )


if __name__ == "__main__":
    unittest.main()
