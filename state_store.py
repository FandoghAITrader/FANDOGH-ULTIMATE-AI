
import argparse
import json
import os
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
        fsync_directory(path.parent)

    finally:
        if temporary_path and temporary_path.exists():
            temporary_path.unlink()


def transactional_write_files(payloads):
    """
    Replace a related set of files with rollback on ordinary write errors.

    This protects against partial updates when an operation raises an
    exception. It is not a crash-atomic multi-file transaction: an abrupt
    process or machine failure between replacements can still interrupt it.
    """
    staged = {}
    backups = {}
    replaced = []
    preserved_backups = set()

    try:
        for destination, content in payloads.items():
            destination = Path(destination)
            destination.parent.mkdir(parents=True, exist_ok=True)

            with tempfile.NamedTemporaryFile(
                mode="wb",
                dir=destination.parent,
                prefix=destination.name + ".",
                suffix=".stage",
                delete=False,
            ) as file:
                file.write(content)
                file.flush()
                os.fsync(file.fileno())
                staged[destination] = Path(file.name)

            if destination.exists():
                with tempfile.NamedTemporaryFile(
                    mode="wb",
                    dir=destination.parent,
                    prefix=destination.name + ".",
                    suffix=".backup",
                    delete=False,
                ) as file:
                    file.write(destination.read_bytes())
                    file.flush()
                    os.fsync(file.fileno())
                    backups[destination] = Path(file.name)
            else:
                backups[destination] = None

        # Persist staged and recovery-backup directory entries before any
        # destination is replaced, so rollback material survives a crash.
        for directory in {path.parent for path in staged}:
            fsync_directory(directory)

        for destination, staged_path in staged.items():
            os.replace(staged_path, destination)
            replaced.append(destination)
            fsync_directory(destination.parent)

    except Exception as exc:
        rollback_errors = []
        for destination in reversed(replaced):
            backup = backups[destination]
            try:
                if backup is None:
                    destination.unlink(missing_ok=True)
                else:
                    # Restore from a copy so the recovery backup remains
                    # available if the replacement or directory fsync fails.
                    atomic_write(destination, backup.read_bytes())
                    backup.unlink(missing_ok=True)
                    backups[destination] = None
            except OSError as rollback_exc:
                rollback_errors.append(
                    f"{destination}: {rollback_exc.__class__.__name__}"
                )

        if rollback_errors:
            preserved_backups = {
                backups[destination]
                for destination in replaced
                if backups[destination] is not None
                and any(
                    item.startswith(f"{destination}:")
                    for item in rollback_errors
                )
            }
            raise RuntimeError(
                "State restore failed and rollback was incomplete; "
                "recovery backups were preserved: "
                + ", ".join(rollback_errors)
            ) from exc
        raise

    finally:
        temporary_paths = list(staged.values()) + [
            path for path in backups.values()
            if path is not None and path not in preserved_backups
        ]
        for temporary_path in temporary_paths:
            try:
                temporary_path.unlink(missing_ok=True)
            except OSError:
                pass


def restore_state(encrypted_dir):
    encrypted_dir = Path(encrypted_dir)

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
            plaintext = cipher.decrypt(encrypted)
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
        encrypted_payloads[encrypted_name] = cipher.encrypt(
            plaintext
        )

    output_dir.mkdir(parents=True, exist_ok=True)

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
