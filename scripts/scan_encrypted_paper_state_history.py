"""Decrypt every distinct historical PAPER-state blob for a fail-closed secret audit.

Plaintext is written only to a caller-provided ephemeral directory. This module
never logs decrypted data or the encryption key.
"""
import argparse
import json
import os
import re
import subprocess
from pathlib import Path

from cryptography.fernet import Fernet, InvalidToken


STATE_FILES = {
    "performance.json.enc": list,
    "report_state.json.enc": dict,
    "opportunities.json.enc": list,
}
KEY_ENV = "PAPER_STATE_ENCRYPTION_KEY"
ENCRYPTED_PAYLOAD_PREFIX = b"FANDOGH-HEX1:"


def decode_encrypted_payload(payload):
    """Decode hex-wrapped Fernet tokens while retaining legacy compatibility."""
    if not payload.startswith(ENCRYPTED_PAYLOAD_PREFIX):
        return payload
    encoded = payload[len(ENCRYPTED_PAYLOAD_PREFIX):]
    if not re.fullmatch(rb"[0-9a-fA-F]{2}(?:\.[0-9a-fA-F]{2})*", encoded):
        raise RuntimeError("Historical PAPER-state payload encoding is invalid.")
    try:
        return bytes.fromhex(encoded.replace(b".", b"").decode("ascii"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise RuntimeError("Historical PAPER-state payload encoding is invalid.") from exc


def _git(repository, *args):
    return subprocess.run(
        ["git", "-C", str(repository), *args],
        check=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=False,
    ).stdout


def scan_history(repository, output_dir, key):
    """Decrypt and materialize each unique historical state blob exactly once."""
    repository = Path(repository).resolve()
    output_dir = Path(output_dir).resolve()
    if not repository.is_dir() or not (repository / ".git").exists():
        raise RuntimeError("PAPER-state history checkout is unavailable.")
    if not key:
        raise RuntimeError(f"Required GitHub secret is missing: {KEY_ENV}")
    try:
        cipher = Fernet(key.encode("ascii"))
    except Exception as exc:
        raise RuntimeError("The PAPER-state encryption key is invalid.") from exc

    existing = list(output_dir.iterdir()) if output_dir.exists() else []
    if existing:
        raise RuntimeError("The ephemeral PAPER-state scan directory is not empty.")
    output_dir.mkdir(parents=True, exist_ok=True)

    paths = tuple(STATE_FILES)
    commits = _git(
        repository, "rev-list", "--all", "--", *paths
    ).decode("ascii").splitlines()
    if not commits:
        raise RuntimeError("No historical encrypted PAPER-state commits were found.")

    seen = set()
    materialized = 0
    for commit in commits:
        entries = _git(
            repository, "ls-tree", "-r", "--full-tree", commit, "--", *paths
        ).decode("utf-8").splitlines()
        for entry in entries:
            metadata, path = entry.split("\t", 1)
            mode, object_type, blob_sha = metadata.split()
            if object_type != "blob" or path not in STATE_FILES:
                continue
            identity = (blob_sha, path)
            if identity in seen:
                continue
            seen.add(identity)

            encrypted = _git(repository, "cat-file", "blob", blob_sha)
            try:
                plaintext = cipher.decrypt(decode_encrypted_payload(encrypted))
                parsed = json.loads(plaintext.decode("utf-8"))
            except InvalidToken as exc:
                raise RuntimeError(
                    f"Historical PAPER-state decryption failed for {path}."
                ) from exc
            except (UnicodeError, ValueError) as exc:
                raise RuntimeError(
                    f"Historical PAPER-state payload is invalid for {path}."
                ) from exc

            if not isinstance(parsed, STATE_FILES[path]):
                raise RuntimeError(
                    f"Historical PAPER-state structure is invalid for {path}."
                )

            destination = output_dir / f"{blob_sha}-{Path(path).name[:-4]}"
            destination.write_bytes(plaintext)
            materialized += 1

    if materialized == 0:
        raise RuntimeError("No decryptable historical PAPER-state blobs were found.")
    return materialized


def main():
    parser = argparse.ArgumentParser(
        description="Decrypt unique historical PAPER-state blobs for secret scanning."
    )
    parser.add_argument("--repository", required=True)
    parser.add_argument("--output-dir", required=True)
    args = parser.parse_args()
    count = scan_history(
        args.repository,
        args.output_dir,
        os.environ.get(KEY_ENV, ""),
    )
    print(f"Decrypted and staged {count} unique historical PAPER-state blobs.")


if __name__ == "__main__":
    main()
