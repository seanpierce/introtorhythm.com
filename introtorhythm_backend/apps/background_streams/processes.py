import os
import subprocess
import sys

from pathlib import Path
import threading

from django.conf import settings

from .locks import processing_lock
from .models import BackgroundStream
from .services import validate_prepared_stream


def start_background_stream_processing():
    """
    Launch background stream preparation in a separate process,
    transferring the processing lock to the subprocess.
    """
    with processing_lock() as lock_file:
        stream = BackgroundStream.objects.get(pk=1)

        if not stream.archive:
            raise ValueError("No ZIP archive has been uploaded.")

        if not stream.archive.storage.exists(stream.archive.name):
            raise FileNotFoundError("Uploaded ZIP archive does not exist.")

        root = Path(settings.BACKGROUND_STREAM_ROOT)
        log_path = root / "processing.log"

        lock_fd = lock_file.fileno()

        command = [
            sys.executable,
            "-u",
            str(Path(settings.BASE_DIR) / "manage.py"),
            "process_background_stream",
            "--lock-fd",
            str(lock_fd),
        ]

        with open(
            log_path,
            "w",
            encoding="utf-8",
            opener=lambda name, flags: os.open(name, flags, 0o600),
        ) as log_file:

            os.fchmod(log_file.fileno(), 0o600)

            process = subprocess.Popen(
                command,
                cwd=settings.BASE_DIR,
                stdin=subprocess.DEVNULL,
                stdout=log_file,
                stderr=subprocess.STDOUT,
                start_new_session=True,
                close_fds=True,
                pass_fds=(lock_fd,),
            )

    # Reap the subprocess when it exits.
    threading.Thread(target=process.wait, daemon=True).start()

    return process.pid


def start_background_stream_activation():
    """
    Launch background stream activation asynchronously.

    Transfer the processing lock to the management command
    so activation remains exclusive after the request ends.
    """
    with processing_lock() as lock_file:
        stream = BackgroundStream.objects.get(pk=1)

        validate_prepared_stream(stream)

        root = Path(settings.BACKGROUND_STREAM_ROOT)

        if (root / "rollback").exists():
            raise RuntimeError(
                "An unresolved rollback directory exists."
            )

        lock_fd = lock_file.fileno()

        command = [
            sys.executable,
            "-u",
            str(Path(settings.BASE_DIR) / "manage.py"),
            "activate_background_stream",
            "--lock-fd",
            str(lock_fd),
        ]

        log_path = root / "activation.log"

        with open(
            log_path,
            "ab",
            opener=lambda name, flags: os.open(name, flags, 0o600),
        ) as log_file:
            os.fchmod(log_file.fileno(), 0o600)

            process = subprocess.Popen(
                command,
                cwd=str(settings.BASE_DIR),
                stdin=subprocess.DEVNULL,
                stdout=log_file,
                stderr=subprocess.STDOUT,
                start_new_session=True,
                close_fds=True,
                pass_fds=(lock_fd,),
            )

        threading.Thread(
            target=process.wait,
            daemon=True,
        ).start()

        return process.pid