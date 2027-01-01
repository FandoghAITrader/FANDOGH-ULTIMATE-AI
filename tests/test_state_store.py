import errno
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from cryptography.fernet import Fernet

import state_store


class EncryptedStateRegressionTests(unittest.TestCase):
    def setUp(self):
        self.temporary_directory = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary_directory.name)
        self.previous_directory = Path.cwd()
        os.chdir(self.root)
        self.key = Fernet.generate_key()
        self.cipher = Fernet(self.key)

    def tearDown(self):
        os.chdir(self.previous_directory)
        self.temporary_directory.cleanup()

    def write_valid_plaintext(self):
        Path("performance.json").write_text(
            json.dumps([{"id": 1, "mode": "PAPER_ONLY"}]),
            encoding="utf-8",
        )
        Path("report_state.json").write_text(
            json.dumps({"last_report_bucket": "bucket-1"}),
            encoding="utf-8",
        )
        Path("opportunities.json").write_text("[]", encoding="utf-8")

    def encrypt_valid_state(self, encrypted_directory):
        self.write_valid_plaintext()
        with patch.dict(os.environ, {state_store.KEY_ENV: self.key.decode("ascii")}):
            state_store.encrypt_state(encrypted_directory)

    def test_encrypt_fails_closed_when_encryption_key_is_missing(self):
        self.write_valid_plaintext()
        encrypted_directory = self.root / "encrypted"

        with patch.dict(os.environ, {}, clear=True):
            with self.assertRaisesRegex(RuntimeError, state_store.KEY_ENV):
                state_store.encrypt_state(encrypted_directory)

        self.assertFalse(encrypted_directory.exists())

    def test_restore_fails_closed_when_encryption_key_is_missing(self):
        encrypted_directory = self.root / "encrypted"
        self.encrypt_valid_state(encrypted_directory)
        original_performance = b'[{"keep": true}]'
        original_report_state = b'{"keep": true}'
        Path("performance.json").write_bytes(original_performance)
        Path("report_state.json").write_bytes(original_report_state)

        with patch.dict(os.environ, {}, clear=True):
            with self.assertRaisesRegex(RuntimeError, state_store.KEY_ENV):
                state_store.restore_state(encrypted_directory)

        self.assertEqual(Path("performance.json").read_bytes(), original_performance)
        self.assertEqual(Path("report_state.json").read_bytes(), original_report_state)

    def test_invalid_encryption_key_is_not_echoed_in_error(self):
        self.write_valid_plaintext()
        secret_like_value = "definitely-not-a-valid-fernet-key"

        with patch.dict(
            os.environ,
            {state_store.KEY_ENV: secret_like_value},
            clear=True,
        ):
            with self.assertRaisesRegex(RuntimeError, "key is invalid") as context:
                state_store.encrypt_state(self.root / "encrypted")

        self.assertNotIn(secret_like_value, str(context.exception))

    def test_encrypt_and_restore_round_trip(self):
        encrypted_directory = self.root / "encrypted"
        self.encrypt_valid_state(encrypted_directory)

        for encrypted_name in state_store.STATE_FILES.values():
            payload = (encrypted_directory / encrypted_name).read_bytes()
            self.assertTrue(payload.startswith(state_store.ENCRYPTED_PAYLOAD_PREFIX))
            encoded = payload[len(state_store.ENCRYPTED_PAYLOAD_PREFIX):]
            self.assertRegex(encoded.decode("ascii"), r"^[0-9a-f]{2}(?:\\.[0-9a-f]{2})*$")


        Path("performance.json").write_text("[]", encoding="utf-8")
        Path("report_state.json").write_text("{}", encoding="utf-8")
        Path("opportunities.json").write_text('[{"market": "BTC/USD"}]', encoding="utf-8")

        with patch.dict(os.environ, {state_store.KEY_ENV: self.key.decode("ascii")}):
            state_store.restore_state(encrypted_directory)

        self.assertEqual(
            json.loads(Path("performance.json").read_text(encoding="utf-8")),
            [{"id": 1, "mode": "PAPER_ONLY"}],
        )
        self.assertEqual(
            json.loads(Path("report_state.json").read_text(encoding="utf-8")),
            {"last_report_bucket": "bucket-1"},
        )
        self.assertEqual(
            json.loads(Path("opportunities.json").read_text(encoding="utf-8")),
            [],
        )

    def test_restore_accepts_legacy_raw_fernet_tokens(self):
        encrypted_directory = self.root / "encrypted"
        encrypted_directory.mkdir()
        legacy_payloads = {
            "performance.json.enc": b'[{"legacy": true}]',
            "report_state.json.enc": b'{"legacy": true}',
            "opportunities.json.enc": b'[{"legacy": "opportunity"}]',
        }
        for name, plaintext in legacy_payloads.items():
            (encrypted_directory / name).write_bytes(self.cipher.encrypt(plaintext))

        with patch.dict(os.environ, {state_store.KEY_ENV: self.key.decode("ascii")}):
            state_store.restore_state(encrypted_directory)

        self.assertEqual(json.loads(Path("performance.json").read_text()), [{"legacy": True}])
        self.assertEqual(json.loads(Path("report_state.json").read_text()), {"legacy": True})
        self.assertEqual(json.loads(Path("opportunities.json").read_text()), [{"legacy": "opportunity"}])

    def test_restore_rejects_malformed_hex_envelope_without_modifying_plaintext(self):
        encrypted_directory = self.root / "encrypted"
        encrypted_directory.mkdir()
        (encrypted_directory / "performance.json.enc").write_bytes(
            state_store.ENCRYPTED_PAYLOAD_PREFIX + b"not-hex"
        )
        (encrypted_directory / "report_state.json.enc").write_bytes(
            self.cipher.encrypt(b"{}")
        )
        original = b'[{"keep": true}]'
        Path("performance.json").write_bytes(original)

        with patch.dict(os.environ, {state_store.KEY_ENV: self.key.decode("ascii")}):
            with self.assertRaisesRegex(RuntimeError, "encoding is invalid"):
                state_store.restore_state(encrypted_directory)

        self.assertEqual(Path("performance.json").read_bytes(), original)

    def test_invalid_second_encrypted_file_does_not_modify_plaintext(self):
        encrypted_directory = self.root / "encrypted"
        encrypted_directory.mkdir()
        encrypted_directory.joinpath("performance.json.enc").write_bytes(
            self.cipher.encrypt(b'[{"id": 2}]')
        )
        encrypted_directory.joinpath("report_state.json.enc").write_bytes(
            b"not-a-valid-fernet-token"
        )

        original_performance = b'[{"id": 1}]'
        original_report_state = b'{"last_report_bucket": "original"}'
        Path("performance.json").write_bytes(original_performance)
        Path("report_state.json").write_bytes(original_report_state)

        with patch.dict(os.environ, {state_store.KEY_ENV: self.key.decode("ascii")}):
            with self.assertRaisesRegex(RuntimeError, "Decryption failed"):
                state_store.restore_state(encrypted_directory)

        self.assertEqual(Path("performance.json").read_bytes(), original_performance)
        self.assertEqual(Path("report_state.json").read_bytes(), original_report_state)

    def test_missing_encrypted_file_fails_without_modifying_plaintext(self):
        encrypted_directory = self.root / "encrypted"
        encrypted_directory.mkdir()
        original_performance = b'[{"id": 1}]'
        Path("performance.json").write_bytes(original_performance)

        with patch.dict(os.environ, {state_store.KEY_ENV: self.key.decode("ascii")}):
            with self.assertRaisesRegex(RuntimeError, "incomplete"):
                state_store.restore_state(encrypted_directory)

        self.assertEqual(Path("performance.json").read_bytes(), original_performance)

    def test_encrypt_validates_all_plaintext_before_writing_outputs(self):
        Path("performance.json").write_text("[]", encoding="utf-8")
        Path("report_state.json").write_text("[]", encoding="utf-8")
        encrypted_directory = self.root / "encrypted"

        with patch.dict(os.environ, {state_store.KEY_ENV: self.key.decode("ascii")}):
            with self.assertRaisesRegex(RuntimeError, "Unexpected JSON structure"):
                state_store.encrypt_state(encrypted_directory)

        self.assertFalse(encrypted_directory.exists())

    def test_restore_rolls_back_first_file_if_second_replace_fails(self):
        encrypted_directory = self.root / "encrypted"
        self.encrypt_valid_state(encrypted_directory)

        original_performance = b'[{"id": 10}]'
        original_report_state = b'{"previous": true}'
        Path("performance.json").write_bytes(original_performance)
        Path("report_state.json").write_bytes(original_report_state)

        real_replace = os.replace
        replace_calls = {"count": 0}

        def fail_second_replace(source, destination):
            replace_calls["count"] += 1
            if replace_calls["count"] == 2:
                raise OSError("simulated second-file replacement failure")
            return real_replace(source, destination)

        with patch.dict(os.environ, {state_store.KEY_ENV: self.key.decode("ascii")}):
            with patch("state_store.os.replace", side_effect=fail_second_replace):
                with self.assertRaisesRegex(OSError, "second-file"):
                    state_store.restore_state(encrypted_directory)

        self.assertEqual(Path("performance.json").read_bytes(), original_performance)
        self.assertEqual(Path("report_state.json").read_bytes(), original_report_state)
        self.assertEqual(
            sorted(path.name for path in self.root.iterdir()),
            ["encrypted", "opportunities.json", "performance.json", "report_state.json"],
        )

    def test_restore_preserves_backup_when_rollback_fails(self):
        encrypted_directory = self.root / "encrypted"
        self.encrypt_valid_state(encrypted_directory)

        original_performance = b'[{"id": 20}]'
        original_report_state = b'{"previous": "keep"}'
        Path("performance.json").write_bytes(original_performance)
        Path("report_state.json").write_bytes(original_report_state)

        real_replace = os.replace
        replace_calls = {"count": 0}

        def fail_second_and_rollback(source, destination):
            replace_calls["count"] += 1
            if replace_calls["count"] in (2, 3):
                message = (
                    "simulated second replacement failure"
                    if replace_calls["count"] == 2
                    else "simulated rollback failure"
                )
                raise OSError(message)
            return real_replace(source, destination)

        with patch.dict(os.environ, {state_store.KEY_ENV: self.key.decode("ascii")}):
            with patch("state_store.os.replace", side_effect=fail_second_and_rollback):
                with self.assertRaisesRegex(RuntimeError, "recovery backups were preserved"):
                    state_store.restore_state(encrypted_directory)

        self.assertEqual(
            Path("report_state.json").read_bytes(),
            original_report_state,
        )
        backup_files = list(self.root.glob("performance.json.*.backup"))
        self.assertEqual(len(backup_files), 1)
        self.assertEqual(backup_files[0].read_bytes(), original_performance)

    def test_encrypt_rolls_back_first_output_if_second_replace_fails(self):
        encrypted_directory = self.root / "encrypted"
        encrypted_directory.mkdir()
        original_performance = b"old-performance-encrypted"
        original_report_state = b"old-report-encrypted"
        (encrypted_directory / "performance.json.enc").write_bytes(original_performance)
        (encrypted_directory / "report_state.json.enc").write_bytes(original_report_state)
        self.write_valid_plaintext()

        real_replace = os.replace
        replace_calls = {"count": 0}

        def fail_second_replace(source, destination):
            replace_calls["count"] += 1
            if replace_calls["count"] == 2:
                raise OSError("simulated second encrypted-output replacement failure")
            return real_replace(source, destination)

        with patch.dict(os.environ, {state_store.KEY_ENV: self.key.decode("ascii")}):
            with patch("state_store.os.replace", side_effect=fail_second_replace):
                with self.assertRaisesRegex(OSError, "second encrypted-output"):
                    state_store.encrypt_state(encrypted_directory)

        self.assertEqual(
            (encrypted_directory / "performance.json.enc").read_bytes(),
            original_performance,
        )
        self.assertEqual(
            (encrypted_directory / "report_state.json.enc").read_bytes(),
            original_report_state,
        )
        self.assertEqual(
            sorted(path.name for path in encrypted_directory.iterdir()),
            ["performance.json.enc", "report_state.json.enc"],
        )

    def test_directory_fsync_fails_closed_on_windows(self):
        with patch("state_store.os.name", "nt"):
            with self.assertRaisesRegex(OSError, "unavailable on Windows"):
                state_store.fsync_directory(self.root, required=True)

    def test_directory_fsync_fails_closed_when_filesystem_rejects_it(self):
        with patch("state_store.os.open", side_effect=OSError(errno.EINVAL, "unsupported")):
            with self.assertRaisesRegex(OSError, "Directory fsync is unsupported"):
                state_store.fsync_directory(self.root, required=True)

    def test_atomic_write_failure_preserves_existing_file_and_cleans_temp(self):
        destination = self.root / "state.json"
        destination.write_bytes(b"original")

        with patch("state_store.os.replace", side_effect=OSError("simulated failure")):
            with self.assertRaises(OSError):
                state_store.atomic_write(destination, b"replacement")

        self.assertEqual(destination.read_bytes(), b"original")
        self.assertEqual(list(self.root.iterdir()), [destination])


    def test_encrypt_recovers_interrupted_encrypted_destination_before_rewriting(self):
        encrypted_directory = self.root / "encrypted"
        self.encrypt_valid_state(encrypted_directory)

        # Leave a durable journal after the first encrypted target was replaced.
        real_replace = os.replace
        replacements = {"count": 0}

        def interrupt_after_first_encrypted_replace(source, destination):
            replacements["count"] += 1
            if replacements["count"] == 3:
                raise SystemExit("simulated crash in encrypted destination")
            return real_replace(source, destination)

        with patch("state_store.os.replace", side_effect=interrupt_after_first_encrypted_replace):
            with self.assertRaisesRegex(SystemExit, "encrypted destination"):
                state_store.transactional_write_files({
                    encrypted_directory / "performance.json.enc": self.cipher.encrypt(b'[{"id": 999}]'),
                    encrypted_directory / "report_state.json.enc": self.cipher.encrypt(b'{"partial": true}'),
                })

        self.assertTrue((encrypted_directory / ".fandogh-state-transaction.json").is_file())

        # A normal encrypt operation must recover that output directory first.
        Path("performance.json").write_text('[{"id": 222}]', encoding="utf-8")
        Path("report_state.json").write_text('{"current": true}', encoding="utf-8")
        Path("opportunities.json").write_text("[]", encoding="utf-8")
        with patch.dict(os.environ, {state_store.KEY_ENV: self.key.decode("ascii")}):
            state_store.encrypt_state(encrypted_directory)

        self.assertFalse((encrypted_directory / ".fandogh-state-transaction.json").exists())
        self.assertEqual(
            json.loads(self.cipher.decrypt(state_store.decode_encrypted_payload((encrypted_directory / "performance.json.enc").read_bytes()))),
            [{"id": 222}],
        )
        self.assertEqual(
            json.loads(self.cipher.decrypt(state_store.decode_encrypted_payload((encrypted_directory / "report_state.json.enc").read_bytes()))),
            {"current": True},
        )
        self.assertEqual(list(encrypted_directory.glob("*.backup")), [])

    def test_recovery_rejects_corrupted_backup_checksum_without_overwriting_target(self):
        target = self.root / "performance.json"
        original = b'{"known_good": true}'
        target.write_bytes(original)

        real_replace = os.replace
        replacements = {"count": 0}

        def interrupt_after_target_publish(source, destination):
            replacements["count"] += 1
            if replacements["count"] == 3:
                raise SystemExit("simulated interrupted commit")
            return real_replace(source, destination)

        with patch("state_store.os.replace", side_effect=interrupt_after_target_publish):
            with self.assertRaises(SystemExit):
                state_store.transactional_write_files({
                    target: b'{"new": true}',
                    self.root / "report_state.json": b'{"new": true}',
                })

        journal = self.root / ".fandogh-state-transaction.json"
        manifest = json.loads(journal.read_text(encoding="utf-8"))
        self.assertEqual(len(manifest["entries"][0]["backup_sha256"]), 64)

        backup_name = manifest["entries"][0]["backup"]
        backup = self.root / backup_name
        backup.write_bytes(b"corrupted backup bytes")

        with self.assertRaisesRegex(RuntimeError, "could not be safely recovered"):
            state_store.recover_interrupted_transaction(self.root)

        self.assertEqual(target.read_bytes(), b'{"new": true}')
        self.assertTrue(journal.is_file())
        self.assertTrue(backup.is_file())

    def test_recovery_preflights_all_backup_checksums_before_any_restore(self):
        journal = self.root / ".fandogh-state-transaction.json"
        entries = []
        targets = {
            "performance.json": (b"old-performance", b"new-performance"),
            "report_state.json": (b"old-report", b"new-report"),
        }
        for name, (original, current) in targets.items():
            target = self.root / name
            target.write_bytes(current)
            backup = self.root / f"{name}.recovery.backup"
            backup.write_bytes(original)
            stage = self.root / f"{name}.recovery.stage"
            stage.write_bytes(b"staged")
            digest = __import__("hashlib").sha256(original).hexdigest()
            entries.append({
                "target": name,
                "stage": stage.name,
                "backup": backup.name,
                "existed": True,
                "backup_sha256": digest,
            })

        # Corrupt only the second backup. The first valid backup must not be
        # applied before the full manifest has passed integrity validation.
        (self.root / entries[1]["backup"]).write_bytes(b"tampered")
        journal.write_text(
            json.dumps({"version": 1, "entries": entries}),
            encoding="utf-8",
        )

        with self.assertRaisesRegex(RuntimeError, "could not be safely recovered"):
            state_store.recover_interrupted_transaction(self.root)

        self.assertEqual(
            (self.root / "performance.json").read_bytes(),
            b"new-performance",
        )
        self.assertEqual(
            (self.root / "report_state.json").read_bytes(),
            b"new-report",
        )
        self.assertTrue(journal.is_file())
        self.assertTrue((self.root / entries[0]["backup"]).is_file())

    def test_transaction_journal_rejects_windows_path_separator(self):
        journal = self.root / ".fandogh-state-transaction.json"
        journal.write_text(json.dumps({
            "version": 1,
            "entries": [{
                "target": "performance.json",
                "stage": r"performance.json.\\outside.stage",
                "backup": None,
                "backup_sha256": None,
                "existed": False,
            }],
        }), encoding="utf-8")

        with self.assertRaisesRegex(RuntimeError, "could not be safely recovered"):
            state_store.recover_interrupted_transaction(self.root)

        self.assertTrue(journal.is_file())
        self.assertFalse((self.root.parent / "outside.stage").exists())

if __name__ == "__main__":
    unittest.main(verbosity=2)
