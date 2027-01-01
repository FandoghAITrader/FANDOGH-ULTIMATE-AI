import json
import subprocess
import tempfile
import unittest
from pathlib import Path

from cryptography.fernet import Fernet

from scripts.scan_encrypted_paper_state_history import scan_history


ENCRYPTED_PAYLOAD_PREFIX = b"FANDOGH-HEX1:"


class EncryptedPaperStateHistoryScanTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.repo = self.root / "paper-state"
        self.repo.mkdir()
        subprocess.run(["git", "init", "-q", str(self.repo)], check=True)
        subprocess.run(
            ["git", "-C", str(self.repo), "config", "user.name", "Test"],
            check=True,
        )
        subprocess.run(
            ["git", "-C", str(self.repo), "config", "user.email", "test@example.invalid"],
            check=True,
        )
        self.key = Fernet.generate_key().decode("ascii")
        self.cipher = Fernet(self.key.encode("ascii"))
        self.output = self.root / "decrypted"

    def commit_state(self, opportunities, invalid=False, legacy=False):
        payloads = {
            "performance.json.enc": json.dumps([]).encode(),
            "report_state.json.enc": json.dumps({}).encode(),
            "opportunities.json.enc": json.dumps(opportunities).encode(),
        }
        for name, plaintext in payloads.items():
            path = self.repo / name
            if name != "opportunities.json.enc" and path.exists():
                continue
            encrypted = self.cipher.encrypt(plaintext)
            if not legacy:
                hex_bytes = encrypted.hex()
                delimited_hex = ".".join(hex_bytes[index:index + 2] for index in range(0, len(hex_bytes), 2))
                encrypted = ENCRYPTED_PAYLOAD_PREFIX + delimited_hex.encode("ascii")
            if invalid and name == "opportunities.json.enc":
                encrypted = b"not-a-valid-fernet-token"
            path.write_bytes(encrypted)
        subprocess.run(["git", "-C", str(self.repo), "add", "."], check=True)
        subprocess.run(
            ["git", "-C", str(self.repo), "commit", "-qm", "state update"],
            check=True,
        )

    def test_scans_each_unique_blob_across_all_historical_commits(self):
        self.commit_state([{"event": "old"}])
        self.commit_state([{"event": "new"}])

        count = scan_history(self.repo, self.output, self.key)

        self.assertEqual(count, 4)
        files = list(self.output.iterdir())
        self.assertEqual(len(files), 4)
        decoded = [json.loads(path.read_text(encoding="utf-8")) for path in files]
        self.assertIn([{"event": "old"}], decoded)
        self.assertIn([{"event": "new"}], decoded)

    def test_scans_legacy_and_hex_wrapped_ciphertext_together(self):
        self.commit_state([{"event": "legacy"}], legacy=True)
        self.commit_state([{"event": "hex"}])

        count = scan_history(self.repo, self.output, self.key)

        self.assertEqual(count, 4)
        decoded = [json.loads(path.read_text(encoding="utf-8")) for path in self.output.iterdir()]
        self.assertIn([{"event": "legacy"}], decoded)
        self.assertIn([{"event": "hex"}], decoded)

    def test_fails_closed_when_any_historical_blob_cannot_be_decrypted(self):
        self.commit_state([{"event": "valid"}])
        self.commit_state([{"event": "invalid"}], invalid=True)

        with self.assertRaisesRegex(RuntimeError, "decryption failed"):
            scan_history(self.repo, self.output, self.key)

    def test_fails_closed_when_key_is_missing(self):
        self.commit_state([])

        with self.assertRaisesRegex(RuntimeError, "secret is missing"):
            scan_history(self.repo, self.output, "")


if __name__ == "__main__":
    unittest.main()
