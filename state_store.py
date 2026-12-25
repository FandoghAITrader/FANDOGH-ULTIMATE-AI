
import argparse
import json
import os
import tempfile
from pathlib import Path

from cryptography.fernet import Fernet, InvalidToken


STATE_FILES = {
    "performance.json": "performance.json.enc",
    "report_state.json": "report_state.json.enc",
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

    finally:
        if temporary_path and temporary_path.exists():
            temporary_path.unlink()


def restore_state(encrypted_dir):
    encrypted_dir = Path(encrypted_dir)

    if not encrypted_dir.is_dir():
        print("No encrypted state branch found; migration mode.")
        return

    cipher = get_cipher()

    expected_types = {
        "performance.json": list,
        "report_state.json": dict,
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

    if missing:
        raise RuntimeError(
            "Encrypted state is incomplete; refusing to reset data: "
            + ", ".join(missing)
        )

    restored = {}

    for name, encrypted_path in encrypted_paths.items():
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

    for name, plaintext in restored.items():
        atomic_write(name, plaintext)

    print("Encrypted paper state restored successfully.")


def encrypt_state(output_dir):
    output_dir = Path(output_dir)
    cipher = get_cipher()

    expected_types = {
        "performance.json": list,
        "report_state.json": dict,
    }

    encrypted_payloads = {}

    for name, encrypted_name in STATE_FILES.items():
        validate_state_file(name, expected_types[name])

        plaintext = Path(name).read_bytes()
        encrypted_payloads[encrypted_name] = cipher.encrypt(
            plaintext
        )

    output_dir.mkdir(parents=True, exist_ok=True)

    for encrypted_name, encrypted in encrypted_payloads.items():
        atomic_write(
            output_dir / encrypted_name,
            encrypted,
        )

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
