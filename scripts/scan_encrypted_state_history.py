"""Decrypt every historical PAPER-state blob for a separate secret scan.

The encrypted files are excluded only from the ciphertext Git-history scan.
Every distinct historical blob is authenticated/decrypted with the repository
Fernet key, JSON-validated, and written to a temporary directory that is then
scanned by Gitleaks with its complete default ruleset.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
from pathlib import Path

from cryptography.fernet import Fernet, InvalidToken


KEY_ENV = "PAPER_STATE_ENCRYPTION_KEY"
STATE_FILES = {
    "opportunities.json.enc": list,
    "performance.json.enc": list,
    "report_state.json.enc": dict,
}


def _git(repo: Path, *args: str, check: bool = True) -> bytes:
    result = subprocess.run(
        ["git", *args],
        cwd=repo,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        check=False,
    )
    if check and result.returncode:
        raise RuntimeError("Unable to enumerate historical PAPER state safely.")
    return result.stdout


def decrypt_history(repo: Path, output_dir: Path, key_value: str) -> int:
    """Write all unique, authenticated historical state versions to output_dir."""
    try:
        cipher = Fernet(key_value.encode("ascii"))
    except Exception as exc:
        raise RuntimeError("PAPER state encryption key is missing or invalid.") from exc

    repo = repo.resolve()
    output_dir = output_dir.resolve()
    if output_dir.exists() and any(output_dir.iterdir()):
        raise RuntimeError("Decrypted-state output directory must be empty.")
    output_dir.mkdir(parents=True, exist_ok=True)

    written = 0
    seen: set[tuple[str, str]] = set()

    for filename, expected_type in STATE_FILES.items():
        commits = _git(repo, "log", "--all", "--format=%H", "--", filename)
        commit_ids = list(dict.fromkeys(
            line.decode("ascii").strip()
            for line in commits.splitlines()
            if line.strip()
        ))

        for commit in commit_ids:
            object_spec = f"{commit}:{filename}"
            exists = subprocess.run(
                ["git", "cat-file", "-e", object_spec],
                cwd=repo,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                check=False,
            )
            if exists.returncode:
                continue

            encrypted = _git(repo, "show", object_spec)
            digest = hashlib.sha256(encrypted).hexdigest()
            identity = (filename, digest)
            if identity in seen:
                continue
            seen.add(identity)

            try:
                plaintext = cipher.decrypt(encrypted)
            except InvalidToken as exc:
                raise RuntimeError(
                    f"Historical PAPER state authentication failed: {filename} "
                    f"at commit {commit[:12]}."
                ) from exc

            try:
                parsed = json.loads(plaintext.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                raise RuntimeError(
                    f"Historical PAPER state is not valid UTF-8 JSON: {filename} "
                    f"at commit {commit[:12]}."
                ) from exc

            if not isinstance(parsed, expected_type):
                raise RuntimeError(
                    f"Historical PAPER state has an invalid JSON structure: {filename} "
                    f"at commit {commit[:12]}."
                )

            destination = output_dir / f"{filename}.{digest[:16]}.json"
            destination.write_bytes(plaintext)
            written += 1

    if written == 0:
        raise RuntimeError(
            "No encrypted PAPER state blobs were found across fetched Git refs."
        )
    return written


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Decrypt historical PAPER state for an independent Gitleaks scan."
    )
    parser.add_argument("--repo", type=Path, default=Path("."))
    parser.add_argument("--output-dir", type=Path, required=True)
    args = parser.parse_args()

    key_value = os.environ.get(KEY_ENV)
    if not key_value:
        raise RuntimeError(f"Required GitHub secret is missing: {KEY_ENV}")

    count = decrypt_history(args.repo, args.output_dir, key_value)
    print(f"Authenticated and prepared {count} unique historical PAPER state versions.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
