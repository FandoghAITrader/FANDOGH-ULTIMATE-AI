
import os
import threading
from functools import wraps
from contextlib import contextmanager

try:
    import fcntl
except ImportError:
    fcntl = None

try:
    import msvcrt
except ImportError:
    msvcrt = None


_registry_guard = threading.Lock()
_path_locks = {}


def _get_path_lock(path):
    normalized = os.path.abspath(path)

    with _registry_guard:
        lock = _path_locks.get(normalized)

        if lock is None:
            lock = threading.RLock()
            _path_locks[normalized] = lock

        return lock


@contextmanager
def _cross_process_lock(filename):
    lock_path = os.path.abspath(filename) + ".lock"
    directory = os.path.dirname(lock_path)

    os.makedirs(directory, exist_ok=True)

    with open(lock_path, "a+b") as lock_file:
        if fcntl is not None:
            fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX)

            try:
                yield
            finally:
                fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)

        elif msvcrt is not None:
            lock_file.seek(0)

            if os.path.getsize(lock_path) == 0:
                lock_file.write(b"\0")
                lock_file.flush()

            lock_file.seek(0)
            msvcrt.locking(
                lock_file.fileno(),
                msvcrt.LK_LOCK,
                1,
            )

            try:
                yield
            finally:
                lock_file.seek(0)
                msvcrt.locking(
                    lock_file.fileno(),
                    msvcrt.LK_UNLCK,
                    1,
                )

        else:
            raise RuntimeError(
                "No supported file-locking backend is available"
            )


def _transactional(method):
    @wraps(method)
    def wrapper(self, *args, **kwargs):
        with self._lock:
            path_lock = _get_path_lock(self.filename)

            with path_lock:
                with _cross_process_lock(self.filename):
                    # Refresh state while holding the shared lock.
                    self.load()

                    if self.load_error is not None:
                        raise RuntimeError(
                            "Cannot modify invalid performance storage: "
                            f"{self.load_error}"
                        )

                    return method(self, *args, **kwargs)

    wrapper._multi_instance_transaction = True
    return wrapper


def install_multi_instance_safety(engine_class):
    protected_methods = (
        "register_signal",
        "close_signal",
        "queue_event_notification",
        "mark_event_notification_sent",
        "evaluate_open_signals",
    )

    for method_name in protected_methods:
        method = getattr(engine_class, method_name)

        if getattr(method, "_multi_instance_transaction", False):
            continue

        setattr(
            engine_class,
            method_name,
            _transactional(method),
        )
