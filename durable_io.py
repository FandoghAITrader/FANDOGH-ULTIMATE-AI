"""Small cross-platform helpers for durable atomic file replacement."""

import errno
import os
from pathlib import Path


_UNSUPPORTED_DIRECTORY_FSYNC = {
    errno.EBADF,
    errno.EINVAL,
    getattr(errno, "ENOTSUP", errno.EINVAL),
    getattr(errno, "EOPNOTSUPP", errno.EINVAL),
}


def fsync_directory(directory):
    """Persist directory-entry changes where the platform supports it.

    File contents must be fsynced separately before rename. On platforms that
    do not expose directory fsync (notably Windows), return False. Unexpected
    I/O errors are propagated so callers do not report a durable save falsely.
    """
    if os.name == "nt":
        return False

    directory = Path(directory)
    flags = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0)
    descriptor = None
    try:
        descriptor = os.open(str(directory), flags)
        os.fsync(descriptor)
        return True
    except OSError as exc:
        if exc.errno in _UNSUPPORTED_DIRECTORY_FSYNC:
            return False
        raise
    finally:
        if descriptor is not None:
            os.close(descriptor)
