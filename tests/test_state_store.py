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

    def test_restore_preserves_backup_when_directory_fsync_fails_during_rollback(self):
        encrypted_directory = self.root / "encrypted"
        self.encrypt_valid_state(encrypted_directory)

        original_performance = b'[{"id": 31}]'
        original_report_state = b'{"previous": "durable"}'
        Path("performance.json").write_bytes(original_performance)
        Path("report_state.json").write_bytes(original_report_state)

        with patch(
            "state_store.fsync_directory",
            side_effect=[None, OSError(5, "simulated post-replace fsync failure"),
                         OSError(5, "simulated rollback fsync failure")],
        ):
            with patch.dict(os.environ, {state_store.KEY_ENV: self.key.decode("ascii")}):
                with self.assertRaisesRegex(RuntimeError, "recovery backups were preserved"):
                    state_store.restore_state(encrypted_directory)

        self.assertEqual(Path("performance.json").read_bytes(), original_performance)
        backups = list(self.root.glob("performance.json.*.backup"))
        self.assertEqual(len(backups), 1)
        self.assertEqual(backups[0].read_bytes(), original_performance)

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

    def test_atomic_write_fsyncs_parent_directory_after_replace(self):
        destination = self.root / "state.json"

        with patch("state_store.fsync_directory") as sync_directory:
            state_store.atomic_write(destination, b"durable")

        self.assertEqual(destination.read_bytes(), b"durable")
        sync_directory.assert_called_once_with(self.root)

    def test_transactional_write_fsyncs_staging_and_replacement_directories(self):
        first = self.root / "first.json"
        second = self.root / "second.json"

        with patch("state_store.fsync_directory") as sync_directory:
            state_store.transactional_write_files({
                first: b"one",
                second: b"two",
            })

        self.assertEqual(first.read_bytes(), b"one")
        self.assertEqual(second.read_bytes(), b"two")
        self.assertEqual(sync_directory.call_count, 3)
        self.assertTrue(all(call.args == (self.root,) for call in sync_directory.call_args_list))

    def test_atomic_write_failure_preserves_existing_file_and_cleans_temp(self):
        destination = self.root / "state.json"
        destination.write_bytes(b"original")

        with patch("state_store.os.replace", side_effect=OSError("simulated failure")):
            with self.assertRaises(OSError):
                state_store.atomic_write(destination, b"replacement")

        self.assertEqual(destination.read_bytes(), b"original")
        self.assertEqual(list(self.root.iterdir()), [destination])


if __name__ == "__main__":
    unittest.main(verbosity=2)
