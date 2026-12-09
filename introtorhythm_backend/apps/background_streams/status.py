import json
import os

from pathlib import Path
from tempfile import NamedTemporaryFile

from django.conf import settings
from django.utils import timezone

from .locks import processing_lock, ProcessingInProgressError


def get_status_path():
    return (
        Path(settings.BACKGROUND_STREAM_ROOT)
        / "processing.json"
    )


def default_processing_status():
    return {
        "status": "idle",
        "total_tracks": 0,
        "processed_tracks": 0,
        "current_track": None,
        "started_at": None,
        "finished_at": None,
        "updated_at": None,
        "error": None,
    }


def get_processing_status():
    path = get_status_path()

    try:
        with path.open("r", encoding="utf-8") as file:
            return json.load(file)

    except FileNotFoundError:
        return default_processing_status()


def write_processing_status(status):
    path = get_status_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    status = {**status, "updated_at": timezone.now().isoformat()}
    temporary_path = None

    try:
        with NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=path.parent,
            prefix=".processing-",
            suffix=".tmp",
            delete=False,
        ) as file:
            temporary_path = Path(file.name)
            json.dump(status, file, ensure_ascii=False, indent=4)

        os.replace(temporary_path, path)

    finally:
        if temporary_path is not None:
            temporary_path.unlink(missing_ok=True)

    return status


def update_processing_status(**changes):
    status = get_processing_status()
    status.update(changes)

    return write_processing_status(status)


def reset_processing_status():
    return write_processing_status(
        default_processing_status()
    )


def recover_interrupted_processing():
    """
    Mark an abandoned processing job as interrupted.

    Never modify the status of an actively running job.
    """
    try:
        with processing_lock():
            status = get_processing_status()

            if status["status"] in (
                "processing",
                "finalizing",
            ):
                status = update_processing_status(
                    status="failed",
                    current_track=None,
                    finished_at=timezone.now().isoformat(),
                    error="Background stream processing was interrupted.",
                )

            return status

    except ProcessingInProgressError:
        return get_processing_status()