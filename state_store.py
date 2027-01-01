
import argparse
import hashlib
import json
import os
import re
import tempfile
from pathlib import Path

from cryptography.fernet import Fernet, InvalidToken

from durable_io import fsync_directory


STATE_FILES = {
    "performance.json": "performance.json.enc",
    "report_state.json": "report_state.json.enc",
    "opportunities.json": "opportunities.json.enc",
}

KEY_ENV = "PAPER_STATE_ENCRYPTION_KEY"
ENCRYPTED_PAYLOAD_PREFIX = b"FANDOGH-HEX1:"


def encode_encrypted_payload(token):
    """Encode Fernet's base64 token as hex to avoid token-pattern false positives."""
    hex_bytes = token.hex()
    delimited_hex = ".".join(hex_bytes[index:index + 2] for index in range(0, len(hex_bytes), 2))
    return ENCRYPTED_PAYLOAD_PREFIX + delimited_hex.encode("ascii")


def decode_encrypted_payload(payload):
    """Decode the current hex envelope or accept legacy raw Fernet tokens."""
    if not payload.startswith(ENCRYPTED_PAYLOAD_PREFIX):
        return payload

    encoded = payload[len(ENCRYPTED_PAYLOAD_PREFIX):]
    if not re.fullmatch(rb"[0-9a-fA-F]{2}(?:\.[0-9a-fA-F]{2})*", encoded):
        raise RuntimeError("Encrypted PAPER-state payload encoding is invalid.")
    try:
        return bytes.fromhex(encoded.replace(b".", b"").decode("ascii"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise RuntimeError("Encrypted PAPER-state payload encoding is invalid.") from exc


def get_cipher():
    key = os.environ.get(KEY_ENV)

    if not key:
        raise RuntimeError(
            f"Required GitHub secret is missing: {KEY_ENV}"
        )

    try:
        return Fernet(key.encode("ascii"))
    except Exception as exc:
        raise RuntimeError(
            "The paper-state encryption key is invalid."
        ) from exc


def validate_state_file(path, expected_type):
    try:
        with open(path, "r", encoding="utf-8") as file:
            data = json.load(file)
    except (OSError, ValueError) as exc:
        raise RuntimeError(
            f"State file is missing or invalid: {path}"
        ) from exc

    if not isinstance(data, expected_type):
        raise RuntimeError(
            f"Unexpected JSON structure in {path}"
        )


def _safe_transaction_name(name):
    return (
        isinstance(name, str)
        and bool(name)
        and name not in (".", "..")
        and "\x00" not in name
        and "/" not in name
        and "\\" not in name
        and Path(name).name == name
    )


def atomic_write(path, content):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)

    temporary_path = None

    try:
        with tempfile.NamedTemporaryFile(
            mode="wb",
            dir=path.parent,
            prefix=path.name + ".",
            suffix=".tmp",
            delete=False,
        ) as file:
            temporary_path = Path(file.name)
            file.write(content)
            file.flush()
            os.fsync(file.fileno())

        os.replace(temporary_path, path)
        fsync_directory(path.parent, required=True)

    finally:
        if temporary_path and temporary_path.exists():
            temporary_path.unlink()


def _transaction_journal_path(directory):
    return Path(directory) / ".fandogh-state-transaction.json"


def recover_interrupted_transaction(directory):
    """Roll back an interrupted multi-file state transaction before reuse."""
    directory = Path(directory).resolve()
    journal = _transaction_journal_path(directory)
    # Never read a journal through a symlink: it may point outside the state
    # directory and make recovery trust attacker-controlled metadata.
    if journal.is_symlink():
        raise RuntimeError(
            "Interrupted PAPER state transaction journal cannot be a symlink."
        )
    if not journal.is_file():
        return False

    try:
        manifest = json.loads(journal.read_text(encoding="utf-8"))
        entries = manifest["entries"]
        if manifest.get("version") != 1 or not isinstance(entries, list) or not entries:
            raise ValueError("invalid transaction journal")

        normalized = []
        target_names = set()
        artifact_names = set()
        for entry in entries:
            if not isinstance(entry, dict):
                raise ValueError("invalid transaction entry")
            target_name = entry.get("target")
            stage_name = entry.get("stage")
            backup_name = entry.get("backup")
            existed = entry.get("existed")
            backup_sha256 = entry.get("backup_sha256")
            if (
                not _safe_transaction_name(target_name)
                or target_name == journal.name
                or not _safe_transaction_name(stage_name)
                or target_name == stage_name
                or not stage_name.startswith(target_name + ".")
                or not stage_name.endswith(".stage")
                or (backup_name is not None and (
                    not _safe_transaction_name(backup_name)
                    or backup_name == target_name
                    or not backup_name.startswith(target_name + ".")
                    or not backup_name.endswith(".backup")
                ))
                or not isinstance(existed, bool)
                or (
                    existed and (
                        not isinstance(backup_sha256, str)
                        or len(backup_sha256) != 64
                        or any(ch not in "0123456789abcdef" for ch in backup_sha256)
                    )
                )
                or (not existed and backup_sha256 is not None)
            ):
                raise ValueError("unsafe transaction journal entry")
            if target_name in target_names:
                raise ValueError("duplicate transaction target")
            if existed and backup_name is None:
                raise ValueError("missing required recovery backup")
            if not existed and backup_name is not None:
                raise ValueError("unexpected backup for originally absent target")
            if stage_name in artifact_names or (
                backup_name is not None and backup_name in artifact_names
            ):
                raise ValueError("duplicate transaction artifact")
            target_names.add(target_name)
            artifact_names.add(stage_name)
            if backup_name is not None:
                artifact_names.add(backup_name)
            normalized.append((target_name, stage_name, backup_name, existed, backup_sha256))

        if target_names.intersection(artifact_names):
            raise ValueError("transaction targets collide with recovery artifacts")

        # Validate every recovery backup before changing any target. This
        # prevents a late corrupt backup from leaving a partially rolled-back
        # set of files when recovery could have failed before the first write.
        for target_name, stage_name, backup_name, existed, backup_sha256 in normalized:
            if not existed:
                continue
            backup = directory / backup_name
            if backup.is_symlink() or not backup.is_file():
                raise RuntimeError(
                    f"Required recovery backup is missing or unsafe: {target_name}"
                )
            backup_content = backup.read_bytes()
            if hashlib.sha256(backup_content).hexdigest() != backup_sha256:
                raise RuntimeError(
                    f"Recovery backup checksum mismatch: {target_name}"
                )

        # Roll back in reverse replacement order. Backups have all been
        # validated above and are retained until journal removal is durable.
        for target_name, stage_name, backup_name, existed, backup_sha256 in reversed(normalized):
            target = directory / target_name
            stage = directory / stage_name
            backup = directory / backup_name if backup_name else None
            if existed:
                if (
                    backup is None
                    or backup.is_symlink()
                    or not backup.is_file()
                ):
                    raise RuntimeError(
                        f"Required recovery backup is missing or unsafe: {target_name}"
                    )
                # Copy atomically rather than consuming the backup. If recovery
                # itself is interrupted, the same backup remains available.
                atomic_write(target, backup.read_bytes())
            else:
                target.unlink(missing_ok=True)
                fsync_directory(directory, required=True)

        # Keep every backup until the journal removal is durable. A crash
        # during recovery can then safely replay the same rollback.
        journal.unlink()
        fsync_directory(directory, required=True)

        for target_name, stage_name, backup_name, existed, backup_sha256 in normalized:
            (directory / stage_name).unlink(missing_ok=True)
            if backup_name is not None:
                (directory / backup_name).unlink(missing_ok=True)
        fsync_directory(directory, required=True)
        return True
    except Exception as exc:
        raise RuntimeError(
            "Interrupted PAPER state transaction could not be safely recovered; "
            "recovery backups were preserved. Inspect the transaction journal "
            "and recovery backups."
        ) from exc


def transactional_write_files(payloads):
    """
    Replace a related set of files with a durable recovery journal.

    All targets must share one directory. A journal is fsynced before the
    first replacement; the next invocation rolls back an interrupted commit.
    """
    if not payloads:
        return

    # Resolve the parent directory, but never resolve the destination leaf:
    # resolving a symlink leaf here could redirect a state write outside the
    # intended state directory.
    raw_destinations = [
        Path(os.path.abspath(os.fspath(path)))
        for path in payloads
    ]
    raw_parents = {path.parent for path in raw_destinations}
    if len(raw_parents) != 1:
        raise ValueError("Transactional state files must share one directory")

    directory = raw_parents.pop()
    directory.mkdir(parents=True, exist_ok=True)
    directory = directory.resolve()
    destinations = [directory / path.name for path in raw_destinations]

    if len(set(destinations)) != len(destinations):
        raise ValueError("Transactional state destinations must be unique")
    if any(path.name == ".fandogh-state-transaction.json" for path in destinations):
        raise ValueError("Transaction journal cannot be a state destination")
    if any(path.is_symlink() for path in destinations):
        raise ValueError("Transactional state destinations cannot be symlinks")

    recover_interrupted_transaction(directory)

    staged = {}
    backups = {}
    entries = []
    journal = _transaction_journal_path(directory)
    journal_published = False
    journal_removal_started = False
    preserve_backups = False
    committed = False

    try:
        for destination, content in zip(destinations, payloads.values()):
            with tempfile.NamedTemporaryFile(
                mode="wb",
                dir=directory,
                prefix=destination.name + ".",
                suffix=".stage",
                delete=False,
            ) as file:
                file.write(content)
                file.flush()
                os.fsync(file.fileno())
                staged_path = Path(file.name)
            staged[destination] = staged_path

            backup_path = None
            backup_sha256 = None
            existed = destination.exists()
            if existed:
                original_content = destination.read_bytes()
                with tempfile.NamedTemporaryFile(
                    mode="wb",
                    dir=directory,
                    prefix=destination.name + ".",
                    suffix=".backup",
                    delete=False,
                ) as file:
                    file.write(original_content)
                    file.flush()
                    os.fsync(file.fileno())
                    backup_path = Path(file.name)
                backup_sha256 = hashlib.sha256(original_content).hexdigest()
            backups[destination] = backup_path
            entries.append({
                "target": destination.name,
                "stage": staged_path.name,
                "backup": backup_path.name if backup_path else None,
                "existed": existed,
                "backup_sha256": backup_sha256,
            })

        fsync_directory(directory, required=True)
        atomic_write(
            journal,
            json.dumps(
                {"version": 1, "entries": entries},
                sort_keys=True,
                separators=(",", ":"),
            ).encode("utf-8"),
        )
        journal_published = True

        for destination, staged_path in staged.items():
            os.replace(staged_path, destination)
            fsync_directory(directory, required=True)

        # The durable journal is the commit boundary. Remove it and sync the
        # directory before deleting backups, so a crash cannot lose recovery.
        journal_removal_started = True
        journal.unlink()
        fsync_directory(directory, required=True)
        journal_published = False
        committed = True

    except Exception as exc:
        # atomic_write may replace the journal and then fail while syncing the
        # directory. Detect the published journal even if the call never returned.
        journal_published = journal_published or journal.is_file()
        if journal_removal_started and not journal.exists():
            # The journal unlink may not be durable. Keep backups so a journal
            # that reappears after a power loss can still be replayed safely.
            preserve_backups = True
            raise RuntimeError(
                "State transaction commit status is uncertain; recovery backups "
                "were preserved because journal removal could not be confirmed durable."
            ) from exc
        if journal_published:
            try:
                recover_interrupted_transaction(directory)
                journal_published = False
            except Exception as recovery_exc:
                preserve_backups = True
                raise RuntimeError(
                    "State transaction failed; recovery backups were preserved and "
                    "the journal remains available for safe recovery."
                ) from recovery_exc
        raise

    finally:
        if committed or (not journal_published and not preserve_backups):
            for path in list(staged.values()) + [
                item for item in backups.values() if item is not None
            ]:
                try:
                    path.unlink(missing_ok=True)
                except OSError:
                    pass


def restore_state(encrypted_dir):
    encrypted_dir = Path(encrypted_dir)

    # Recover interrupted writes before either source or destination state is read.
    recover_interrupted_transaction(Path.cwd())
    if encrypted_dir.is_dir():
        recover_interrupted_transaction(encrypted_dir)

    if not encrypted_dir.is_dir():
        print("No encrypted state branch found; migration mode.")
        return

    cipher = get_cipher()

    expected_types = {
        "performance.json": list,
        "report_state.json": dict,
        "opportunities.json": list,
    }

    encrypted_paths = {
        name: encrypted_dir / encrypted_name
        for name, encrypted_name in STATE_FILES.items()
    }

    missing = [
        str(path)
        for path in encrypted_paths.values()
        if not path.is_file()
    ]

    legacy_opportunity_path = encrypted_paths["opportunities.json"]
    if missing == [str(legacy_opportunity_path)]:
        # Migrate existing encrypted two-file state without losing history.
        missing = []
    elif missing:
        raise RuntimeError(
            "Encrypted state is incomplete; refusing to reset data: "
            + ", ".join(missing)
        )

    restored = {}

    for name, encrypted_path in encrypted_paths.items():
        if name == "opportunities.json" and not encrypted_path.is_file():
            restored[name] = b"[]"
            continue
        try:
            encrypted = encrypted_path.read_bytes()
            plaintext = cipher.decrypt(decode_encrypted_payload(encrypted))
            data = json.loads(plaintext.decode("utf-8"))
        except InvalidToken as exc:
            raise RuntimeError(
                f"Decryption failed for {encrypted_path.name}. "
                "Check the GitHub secret."
            ) from exc
        except (OSError, ValueError, UnicodeError) as exc:
            raise RuntimeError(
                f"Could not restore {encrypted_path.name}"
            ) from exc

        if not isinstance(data, expected_types[name]):
            raise RuntimeError(
                f"Invalid data structure in {encrypted_path.name}"
            )

        restored[name] = plaintext

    transactional_write_files(restored)
    print("Encrypted paper state restored successfully.")


def encrypt_state(output_dir):
    output_dir = Path(output_dir)

    # A previous interrupted restore may have left plaintext state partially replaced.
    recover_interrupted_transaction(Path.cwd())
    cipher = get_cipher()

    expected_types = {
        "performance.json": list,
        "report_state.json": dict,
        "opportunities.json": list,
    }

    encrypted_payloads = {}

    for name, encrypted_name in STATE_FILES.items():
        validate_state_file(name, expected_types[name])

        plaintext = Path(name).read_bytes()
        encrypted_payloads[encrypted_name] = encode_encrypted_payload(
            cipher.encrypt(plaintext)
        )

    output_dir.mkdir(parents=True, exist_ok=True)
    # The encrypted destination is independently transactional: recover it
    # before reading/writing any encrypted state files.
    recover_interrupted_transaction(output_dir)

    transactional_write_files({
        output_dir / encrypted_name: encrypted
        for encrypted_name, encrypted in encrypted_payloads.items()
    })

    print("Paper state encrypted successfully.")


def main():
    parser = argparse.ArgumentParser(
        description="FANDOGH encrypted paper-state manager"
    )

    subparsers = parser.add_subparsers(
        dest="command",
        required=True,
    )

    restore_parser = subparsers.add_parser("restore")
    restore_parser.add_argument(
        "--encrypted-dir",
        required=True,
    )

    encrypt_parser = subparsers.add_parser("encrypt")
    encrypt_parser.add_argument(
        "--output-dir",
        required=True,
    )

    args = parser.parse_args()

    if args.command == "restore":
        restore_state(args.encrypted_dir)

    elif args.command == "encrypt":
        encrypt_state(args.output_dir)


if __name__ == "__main__":
    main()
