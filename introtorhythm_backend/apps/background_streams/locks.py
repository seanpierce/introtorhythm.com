import fcntl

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

        try:
            yield

        finally:
            fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)


def is_processing_locked():
    """
    Determine whether another process holds the processing lock.
    """
    try:
        with processing_lock():
            return False

    except ProcessingInProgressError:
        return True