import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from cryptography.fernet import Fernet

from scripts.scan_encrypted_state_history import decrypt_history


class EncryptedStateHistoryScanTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.repo = self.root / "repo"
        self.repo.mkdir()
        subprocess.run(["git", "init", "-q", str(self.repo)], check=True)
        subprocess.run(
            ["git", "-C", str(self.repo), "config", "user.email", "test@example.invalid"],
            check=True,
        )
        subprocess.run(
            ["git", "-C", str(self.repo), "config", "user.name", "Test"],
            check=True,
        )
        self.key = Fernet.generate_key()
        self.cipher = Fernet(self.key)

    def tearDown(self):
        self.temp.cleanup()

    def commit_state(self, opportunity_payload):
        values = {
            "opportunities.json.enc": opportunity_payload,
            "performance.json.enc": json.dumps([{"mode": "PAPER_ONLY"}]).encode(),
            "report_state.json.enc": json.dumps({"bucket": "test"}).encode(),
        }
        for filename, plaintext in values.items():
            (self.repo / filename).write_bytes(self.cipher.encrypt(plaintext))
        subprocess.run(["git", "-C", str(self.repo), "add", "."], check=True)
        subprocess.run(
            ["git", "-C", str(self.repo), "commit", "-q", "-m", "state snapshot"],
            check=True,
        )

    def test_decrypts_every_distinct_historical_blob_and_keeps_plaintext_out_of_logs(self):
        first = json.dumps([{"note": "old state"}]).encode()
        second = json.dumps([{"note": "new state"}]).encode()
        self.commit_state(first)
        self.commit_state(second)
        output = self.root / "decrypted"

        count = decrypt_history(self.repo, output, self.key.decode("ascii"))

        self.assertEqual(count, 4)
        contents = [path.read_bytes() for path in output.iterdir()]
        self.assertIn(first, contents)
        self.assertIn(second, contents)
        self.assertEqual(len(contents), 4)

    def test_fails_closed_when_any_historical_blob_cannot_be_authenticated(self):
        self.commit_state(json.dumps([]).encode())
        bad = self.repo / "opportunities.json.enc"
        bad.write_bytes(b"not-a-valid-fernet-token")
        subprocess.run(["git", "-C", str(self.repo), "add", "."], check=True)
        subprocess.run(
            ["git", "-C", str(self.repo), "commit", "-q", "-m", "corrupt state"],
            check=True,
        )

        with self.assertRaisesRegex(RuntimeError, "authentication failed"):
            decrypt_history(
                self.repo,
                self.root / "decrypted",
                self.key.decode("ascii"),
            )

    def test_fails_closed_for_wrong_key(self):
        self.commit_state(json.dumps([]).encode())
        wrong_key = Fernet.generate_key().decode("ascii")

        with self.assertRaisesRegex(RuntimeError, "authentication failed"):
            decrypt_history(self.repo, self.root / "decrypted", wrong_key)

    def test_requires_an_empty_output_directory(self):
        self.commit_state(json.dumps([]).encode())
        output = self.root / "decrypted"
        output.mkdir()
        (output / "unexpected.txt").write_text("do not overwrite", encoding="utf-8")

        with self.assertRaisesRegex(RuntimeError, "must be empty"):
            decrypt_history(self.repo, output, self.key.decode("ascii"))

    def test_rejects_wrong_decrypted_json_structure(self):
        self.commit_state(json.dumps({"not": "a list"}).encode())

        with self.assertRaisesRegex(RuntimeError, "invalid JSON structure"):
            decrypt_history(self.repo, self.root / "decrypted", self.key.decode("ascii"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
