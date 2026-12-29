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

    def test_interrupted_multi_file_write_is_rolled_back_on_next_recovery(self):
        original_performance = b'[{"id": 41}]'
        original_report = b'{"previous": "safe"}'
        Path("performance.json").write_bytes(original_performance)
        Path("report_state.json").write_bytes(original_report)

        real_replace = os.replace
        calls = {"count": 0}

        def interrupt_during_replacement(source, destination):
            calls["count"] += 1
            # 1: publish journal; 2: replace first state file.
            if calls["count"] == 3:
                raise SystemExit("simulated abrupt process termination")
            return real_replace(source, destination)

        with patch("state_store.os.replace", side_effect=interrupt_during_replacement):
            with self.assertRaisesRegex(SystemExit, "simulated abrupt"):
                state_store.transactional_write_files({
                    Path("performance.json"): b'[{"id": 99}]',
                    Path("report_state.json"): b'{"new": "state"}',
                })

        journal = Path(".fandogh-state-transaction.json")
        self.assertTrue(journal.is_file())
        self.assertNotEqual(Path("performance.json").read_bytes(), original_performance)

        self.assertTrue(state_store.recover_interrupted_transaction(self.root))
        self.assertEqual(Path("performance.json").read_bytes(), original_performance)
        self.assertEqual(Path("report_state.json").read_bytes(), original_report)
        self.assertFalse(journal.exists())
        self.assertEqual(list(self.root.glob("*.backup")), [])

    def test_transaction_recovery_fails_closed_when_required_backup_is_missing(self):
        Path("performance.json").write_bytes(b"[]")
        backup = Path("performance.json.test.backup")
        backup.write_bytes(b"[]")
        stage = Path("performance.json.test.stage")
        stage.write_bytes(b'[{"id": 2}]')
        journal = Path(".fandogh-state-transaction.json")
        journal.write_text(json.dumps({
            "version": 1,
            "entries": [{
                "target": "performance.json",
                "stage": stage.name,
                "backup": backup.name,
                "existed": True,
            }],
        }), encoding="utf-8")
        backup.unlink()

        with self.assertRaisesRegex(RuntimeError, "could not be safely recovered"):
            state_store.recover_interrupted_transaction(self.root)

        self.assertTrue(journal.exists())
        self.assertEqual(Path("performance.json").read_bytes(), b"[]")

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

    def test_atomic_write_failure_preserves_existing_file_and_cleans_temp(self):
        destination = self.root / "state.json"
        destination.write_bytes(b"original")

        with patch("state_store.os.replace", side_effect=OSError("simulated failure")):
            with self.assertRaises(OSError):
                state_store.atomic_write(destination, b"replacement")

        self.assertEqual(destination.read_bytes(), b"original")
        self.assertEqual(list(self.root.iterdir()), [destination])


    def test_atomic_write_syncs_parent_directory_after_replace(self):
        destination = self.root / "durable-state.json"

        with patch("state_store.fsync_directory") as sync_directory:
            state_store.atomic_write(destination, b'{"durable": true}')

        self.assertEqual(destination.read_bytes(), b'{"durable": true}')
        sync_directory.assert_called_once_with(self.root)

    def test_directory_sync_opens_and_closes_directory_descriptor(self):
        with patch("state_store.os.open", return_value=123) as open_directory:
            with patch("state_store.os.fsync") as sync_descriptor:
                with patch("state_store.os.close") as close_descriptor:
                    state_store.fsync_directory(self.root)

        open_directory.assert_called_once()
        sync_descriptor.assert_called_once_with(123)
        close_descriptor.assert_called_once_with(123)


    def test_encrypt_recovers_interrupted_plaintext_before_reading_it(self):
        original_performance = b'[{"id": 51}]'
        original_report = b'{"stable": true}'
        original_opportunities = b'[{"id": 52}]'
        Path("performance.json").write_bytes(original_performance)
        Path("report_state.json").write_bytes(original_report)
        Path("opportunities.json").write_bytes(original_opportunities)

        real_replace = os.replace
        calls = {"count": 0}

        def interrupt_after_first_target(source, destination):
            calls["count"] += 1
            if calls["count"] == 3:
                raise SystemExit("simulated interrupted plaintext restore")
            return real_replace(source, destination)

        with patch("state_store.os.replace", side_effect=interrupt_after_first_target):
            with self.assertRaises(SystemExit):
                state_store.transactional_write_files({
                    Path("performance.json"): b'[{"id": 999}]',
                    Path("report_state.json"): b'{"new": true}',
                })

        encrypted_directory = self.root / "encrypted"
        with patch.dict(os.environ, {state_store.KEY_ENV: self.key.decode("ascii")}):
            state_store.encrypt_state(encrypted_directory)

        restored = self.cipher.decrypt(
            (encrypted_directory / "performance.json.enc").read_bytes()
        )
        self.assertEqual(restored, original_performance)
        self.assertFalse(Path(".fandogh-state-transaction.json").exists())

    def test_restore_recovers_interrupted_encrypted_source_before_reading_it(self):
        encrypted_directory = self.root / "encrypted"
        self.encrypt_valid_state(encrypted_directory)
        original = (encrypted_directory / "performance.json.enc").read_bytes()
        replacement = self.cipher.encrypt(b'[{"id": 777}]')

        real_replace = os.replace
        calls = {"count": 0}

        def interrupt_after_first_target(source, destination):
            calls["count"] += 1
            if calls["count"] == 3:
                raise SystemExit("simulated interrupted encrypted write")
            return real_replace(source, destination)

        with patch("state_store.os.replace", side_effect=interrupt_after_first_target):
            with self.assertRaises(SystemExit):
                state_store.transactional_write_files({
                    encrypted_directory / "performance.json.enc": replacement,
                    encrypted_directory / "report_state.json.enc": b"new-report",
                })

        with patch.dict(os.environ, {state_store.KEY_ENV: self.key.decode("ascii")}):
            state_store.restore_state(encrypted_directory)

        self.assertEqual(Path("performance.json").read_bytes(), b'[{"id": 1, "mode": "PAPER_ONLY"}]')
        self.assertFalse((encrypted_directory / ".fandogh-state-transaction.json").exists())

    def test_journal_publish_directory_sync_failure_rolls_back_and_cleans(self):
        original = b'[{"id": 61}]'
        Path("performance.json").write_bytes(original)
        Path("report_state.json").write_bytes(b'{"stable": true}')

        real_sync = state_store.fsync_directory
        calls = {"count": 0}

        def fail_journal_publish_sync(directory):
            calls["count"] += 1
            if calls["count"] == 2:
                raise OSError("journal directory sync failed")
            return real_sync(directory)

        with patch("state_store.fsync_directory", side_effect=fail_journal_publish_sync):
            with self.assertRaisesRegex(OSError, "journal directory sync failed"):
                state_store.transactional_write_files({
                    Path("performance.json"): b'[{"id": 999}]',
                    Path("report_state.json"): b'{"new": true}',
                })

        self.assertEqual(Path("performance.json").read_bytes(), original)
        self.assertEqual(list(self.root.glob("*.backup")), [])
        self.assertFalse(Path(".fandogh-state-transaction.json").exists())

    def test_uncertain_journal_removal_preserves_recovery_backups(self):
        Path("performance.json").write_bytes(b'[{"id": 71}]')
        Path("report_state.json").write_bytes(b'{"stable": true}')

        real_sync = state_store.fsync_directory
        calls = {"count": 0}

        def fail_after_journal_unlink(directory):
            calls["count"] += 1
            if calls["count"] == 5:
                raise OSError("journal removal sync failed")
            return real_sync(directory)

        with patch("state_store.fsync_directory", side_effect=fail_after_journal_unlink):
            with self.assertRaisesRegex(RuntimeError, "commit status is uncertain"):
                state_store.transactional_write_files({
                    Path("performance.json"): b'[{"id": 999}]',
                    Path("report_state.json"): b'{"new": true}',
                })

        self.assertFalse(Path(".fandogh-state-transaction.json").exists())
        self.assertEqual(len(list(self.root.glob("*.backup"))), 2)


    def test_recovery_rejects_duplicate_targets_without_mutating_state(self):
        target = Path("performance.json")
        original = b'[{"id": 81}]'
        target.write_bytes(original)
        entries = []
        for index in (1, 2):
            stage = f"performance.json.{index}.stage"
            backup = f"performance.json.{index}.backup"
            Path(stage).write_bytes(b"staged")
            Path(backup).write_bytes(original)
            entries.append({
                "target": "performance.json",
                "stage": stage,
                "backup": backup,
                "existed": True,
            })
        journal = Path(".fandogh-state-transaction.json")
        journal.write_text(
            json.dumps({"version": 1, "entries": entries}),
            encoding="utf-8",
        )

        with self.assertRaisesRegex(RuntimeError, "could not be safely recovered"):
            state_store.recover_interrupted_transaction(self.root)

        self.assertEqual(target.read_bytes(), original)
        self.assertTrue(journal.is_file())
        self.assertTrue(Path("performance.json.1.backup").is_file())
        self.assertTrue(Path("performance.json.2.backup").is_file())

    def test_recovery_rejects_backup_symlink_without_following_it(self):
        target = Path("performance.json")
        original = b'[{"id": 82}]'
        target.write_bytes(original)
        outside = self.root / "outside-state.json"
        outside.write_bytes(b"must-not-be-read-or-modified")
        stage = Path("performance.json.pending.stage")
        stage.write_bytes(b"staged")
        backup = Path("performance.json.pending.backup")
        backup.symlink_to(outside)
        journal = Path(".fandogh-state-transaction.json")
        journal.write_text(json.dumps({
            "version": 1,
            "entries": [{
                "target": target.name,
                "stage": stage.name,
                "backup": backup.name,
                "existed": True,
            }],
        }), encoding="utf-8")

        with self.assertRaisesRegex(RuntimeError, "could not be safely recovered"):
            state_store.recover_interrupted_transaction(self.root)

        self.assertEqual(outside.read_bytes(), b"must-not-be-read-or-modified")
        self.assertEqual(target.read_bytes(), original)
        self.assertTrue(journal.is_file())
        self.assertTrue(backup.is_symlink())

    def test_transactional_write_rejects_duplicate_resolved_destinations(self):
        with self.assertRaisesRegex(ValueError, "destinations must be unique"):
            state_store.transactional_write_files({
                Path("duplicate.json"): b"first",
                self.root / "duplicate.json": b"second",
            })

        self.assertFalse(Path("duplicate.json").exists())
        self.assertFalse(Path(".fandogh-state-transaction.json").exists())

    def test_transactional_write_rejects_journal_as_destination(self):
        with self.assertRaisesRegex(ValueError, "journal cannot be a state destination"):
            state_store.transactional_write_files({
                self.root / ".fandogh-state-transaction.json": b"not-a-journal",
            })

        self.assertFalse(Path(".fandogh-state-transaction.json").exists())


    def test_recovery_can_be_replayed_after_recovery_itself_is_interrupted(self):
        original_performance = b'[{"id": 91}]'
        original_report = b'{"stable": "before"}'
        Path("performance.json").write_bytes(original_performance)
        Path("report_state.json").write_bytes(original_report)

        real_replace = os.replace
        replacements = {"count": 0}

        def interrupt_transaction_after_first_replace(source, destination):
            replacements["count"] += 1
            if replacements["count"] == 3:
                raise SystemExit("simulated crash during transaction")
            return real_replace(source, destination)

        with patch("state_store.os.replace", side_effect=interrupt_transaction_after_first_replace):
            with self.assertRaises(SystemExit):
                state_store.transactional_write_files({
                    Path("performance.json"): b'[{"id": 999}]',
                    Path("report_state.json"): b'{"stable": "after"}',
                })

        real_atomic_write = state_store.atomic_write
        recovery_writes = {"count": 0}

        def interrupt_recovery_after_one_restore(path, content):
            recovery_writes["count"] += 1
            if recovery_writes["count"] == 2:
                raise SystemExit("simulated crash during recovery")
            return real_atomic_write(path, content)

        with patch("state_store.atomic_write", side_effect=interrupt_recovery_after_one_restore):
            with self.assertRaises(SystemExit):
                state_store.recover_interrupted_transaction(self.root)

        journal = Path(".fandogh-state-transaction.json")
        self.assertTrue(journal.is_file())
        self.assertTrue(list(self.root.glob("*.backup")))

        self.assertTrue(state_store.recover_interrupted_transaction(self.root))
        self.assertEqual(Path("performance.json").read_bytes(), original_performance)
        self.assertEqual(Path("report_state.json").read_bytes(), original_report)
        self.assertFalse(journal.exists())
        self.assertEqual(list(self.root.glob("*.backup")), [])

    def test_recovery_removes_target_that_was_originally_absent(self):
        target = Path("new-state.json")
        real_replace = os.replace
        replacements = {"count": 0}

        def crash_after_new_target_is_published(source, destination):
            replacements["count"] += 1
            result = real_replace(source, destination)
            if replacements["count"] == 2:
                raise SystemExit("simulated crash after new target publish")
            return result

        with patch("state_store.os.replace", side_effect=crash_after_new_target_is_published):
            with self.assertRaises(SystemExit):
                state_store.transactional_write_files({target: b'{"new": true}'})

        self.assertEqual(target.read_bytes(), b'{"new": true}')
        self.assertTrue(Path(".fandogh-state-transaction.json").is_file())

        self.assertTrue(state_store.recover_interrupted_transaction(self.root))
        self.assertFalse(target.exists())
        self.assertFalse(Path(".fandogh-state-transaction.json").exists())

    def test_recovery_rejects_path_traversal_in_journal_artifact(self):
        outside = self.root.parent / (self.root.name + "-outside.stage")
        outside.write_bytes(b"outside-must-remain-untouched")
        target = Path("performance.json")
        target.write_bytes(b"original")
        journal = Path(".fandogh-state-transaction.json")
        journal.write_text(json.dumps({
            "version": 1,
            "entries": [{
                "target": target.name,
                "stage": "../" + outside.name,
                "backup": "performance.json.valid.backup",
                "existed": True,
            }],
        }), encoding="utf-8")
        Path("performance.json.valid.backup").write_bytes(b"original")

        try:
            with self.assertRaisesRegex(RuntimeError, "could not be safely recovered"):
                state_store.recover_interrupted_transaction(self.root)
            self.assertEqual(outside.read_bytes(), b"outside-must-remain-untouched")
            self.assertEqual(target.read_bytes(), b"original")
            self.assertTrue(journal.is_file())
        finally:
            outside.unlink(missing_ok=True)


    def test_transactional_write_rejects_symlink_destination_without_touching_target(self):
        outside = self.root.parent / (self.root.name + "-external-state.json")
        outside.write_bytes(b"external-state-must-remain-unchanged")
        link = self.root / "performance.json"
        try:
            link.symlink_to(outside)
        except (OSError, NotImplementedError):
            outside.unlink(missing_ok=True)
            self.skipTest("symlink creation is unavailable on this platform")

        try:
            with self.assertRaisesRegex(ValueError, "cannot be symlinks"):
                state_store.transactional_write_files({
                    link: b"attacker-controlled-replacement",
                })

            self.assertTrue(link.is_symlink())
            self.assertEqual(
                outside.read_bytes(),
                b"external-state-must-remain-unchanged",
            )
            self.assertFalse(Path(".fandogh-state-transaction.json").exists())
        finally:
            link.unlink(missing_ok=True)
            outside.unlink(missing_ok=True)


    def test_recovery_rejects_symlinked_journal_without_reading_external_file(self):
        target = Path("performance.json")
        original = b'[{"id": 101}]'
        target.write_bytes(original)
        outside = self.root.parent / (self.root.name + "-external-journal.json")
        external_manifest = json.dumps({
            "version": 1,
            "entries": [{
                "target": "performance.json",
                "stage": "performance.json.external.stage",
                "backup": "performance.json.external.backup",
                "existed": True,
            }],
        }).encode("utf-8")
        outside.write_bytes(external_manifest)
        journal = Path(".fandogh-state-transaction.json")
        try:
            journal.symlink_to(outside)
        except (OSError, NotImplementedError):
            outside.unlink(missing_ok=True)
            self.skipTest("symlink creation is unavailable on this platform")

        try:
            with self.assertRaisesRegex(RuntimeError, "journal cannot be a symlink"):
                state_store.recover_interrupted_transaction(self.root)

            self.assertTrue(journal.is_symlink())
            self.assertEqual(outside.read_bytes(), external_manifest)
            self.assertEqual(target.read_bytes(), original)
        finally:
            journal.unlink(missing_ok=True)
            outside.unlink(missing_ok=True)


if __name__ == "__main__":
    unittest.main(verbosity=2)
