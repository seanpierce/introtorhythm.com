import fcntl
import os

from contextlib import contextmanager
from pathlib import Path

from django.conf import settings


class ProcessingInProgressError(RuntimeError):
    pass


@contextmanager
def processing_lock():
    root = Path(settings.BACKGROUND_STREAM_ROOT)
    root.mkdir(parents=True, exist_ok=True)
    lock_path = root / "processing.lock"

    with lock_path.open("a") as lock_file:
        try:
            fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)

        except BlockingIOError as exc:
            raise ProcessingInProgressError("Background stream processing is already in progress.") from exc

        yield lock_file


@contextmanager
def inherited_processing_lock(lock_fd):
    """
    Use a processing lock inherited from the launcher.
    """
    with os.fdopen(lock_fd, "a") as lock_file:
        lock_path = (Path(settings.BACKGROUND_STREAM_ROOT) / "processing.lock")

        if not os.path.samestat(os.fstat(lock_file.fileno()), lock_path.stat()):
            raise ValueError("Invalid processing lock descriptor.")

        fcntl.flock( lock_file.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)

        yield lock_file


def is_processing_locked():
    """
    Determine whether another process holds the processing lock.
    """
    try:
        with processing_lock():
            return False

    except ProcessingInProgressError:
        return True