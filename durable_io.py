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


def fsync_directory(directory, *, required=False):
    """Persist directory-entry changes where supported.

    Return False when the platform/filesystem does not support directory
    fsync. Callers requiring crash-durable state must pass required=True,
    which fails closed instead of silently claiming durability.
    """
    if os.name == "nt":
        if required:
            raise OSError(
                "Directory fsync is unavailable on Windows; "
                "refusing to claim durable state"
            )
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
            if required:
                raise OSError(
                    f"Directory fsync is unsupported for {directory}; "
                    "refusing to claim durable state"
                ) from exc
            return False
        raise
    finally:
        if descriptor is not None:
            os.close(descriptor)
