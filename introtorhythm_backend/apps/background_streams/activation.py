"""Promote prepared streams, recover failed activations and discard replacements.

Filesystem and broadcast mutations must run under the processing lock.
The database records the new active stream only after playback verification.
"""

import logging
import shutil
from pathlib import Path

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from .broadcast import (
    is_background_stream_running,
    start_background_stream,
    stop_background_stream,
    verify_background_stream,
)
from .locks import inherited_processing_lock, processing_lock
from .services import (
    cleanup_prepared_files,
    generate_ezstream_config,
    generate_playlist,
    safely_cleanup_orphaned_archives,
    validate_prepared_stream,
)
from .status import reset_processing_status

logger = logging.getLogger(__name__)

STREAM_ASSETS = ("audio", "playlist.m3u", "ezstream.xml")


def _exists(path):
    """Detect occupied paths, including dangling symbolic links."""
    return path.exists() or path.is_symlink()


def _require_directory(path):
    if path.is_symlink() or not path.is_dir():
        raise FileNotFoundError(f"Invalid stream directory: {path}")


def _require_asset(path):
    """Require a real audio directory or a regular configuration file."""
    valid = path.is_dir() if path.name == "audio" else path.is_file()
    if path.is_symlink() or not valid:
        raise FileNotFoundError(f"Invalid stream asset: {path}")


def _require_no_rollback(root):
    if _exists(root / "rollback"):
        raise RuntimeError("An unresolved rollback directory exists.")


def _require_autocommit(operation):
    """Prevent filesystem changes from outliving an outer DB transaction."""
    connection = transaction.get_connection()
    if connection.in_atomic_block or not connection.get_autocommit():
        raise RuntimeError(
            f"{operation} must run outside an existing database transaction."
        )


class _AssetRecoveryError(RuntimeError):
    """An interrupted move could not be fully reversed."""


def _move_assets(moves):
    """Execute ordered renames and reverse completed moves on failure.

    Never overwrite an occupied destination. If reversal fails, preserve
    the remaining assets for manual recovery rather than deleting anything.
    """
    completed = []
    try:
        for source, destination in moves:
            if _exists(destination):
                raise RuntimeError(f"Asset destination already exists: {destination}")
            source.rename(destination)
            completed.append((source, destination))
    except BaseException:
        try:
            for source, destination in reversed(completed):
                if _exists(source):
                    raise RuntimeError(f"Recovery destination already exists: {source}")
                destination.rename(source)
        except BaseException as exception:
            logger.exception("Asset move recovery failed; manual recovery required.")
            raise _AssetRecoveryError(
                "Asset move recovery failed. Inspect current, temp and rollback."
            ) from exception
        raise


def promote_prepared_assets(root):
    """Preserve current assets and move the prepared replacement into place.

    The caller must hold the processing lock and stop the existing broadcast.
    Previous assets may be absent during the first activation.
    """
    root = Path(root)
    temp_dir = root / "temp"
    current_dir = root / "current"
    rollback_dir = root / "rollback"

    _require_no_rollback(root)
    _require_directory(temp_dir)
    _require_directory(current_dir)

    previous = []
    for name in STREAM_ASSETS:
        _require_asset(temp_dir / name)
        source = current_dir / name
        if _exists(source):
            _require_asset(source)
            previous.append((source, rollback_dir / name))

    replacement = [(temp_dir / name, current_dir / name) for name in STREAM_ASSETS]
    rollback_dir.mkdir(mode=0o700)

    try:
        _move_assets(previous + replacement)
    except _AssetRecoveryError:
        # Retain the recovery marker even if the directory is empty.
        raise
    except BaseException:
        rollback_dir.rmdir()
        raise

    return current_dir


def rollback_promoted_assets(root):
    """Return replacement assets to temp and restore the previous stream.

    The caller must hold the processing lock and stop the replacement broadcast.
    A failed rename reverses the completed rollback moves where possible.
    """
    root = Path(root)
    temp_dir = root / "temp"
    current_dir = root / "current"
    rollback_dir = root / "rollback"

    for directory in (temp_dir, current_dir, rollback_dir):
        _require_directory(directory)

    replacement = []
    previous = []
    for name in STREAM_ASSETS:
        source = current_dir / name
        _require_asset(source)
        if _exists(temp_dir / name):
            raise RuntimeError(f"Rollback destination already exists: {name}")
        replacement.append((source, temp_dir / name))

        source = rollback_dir / name
        if _exists(source):
            _require_asset(source)
            previous.append((source, current_dir / name))

    # Reject unexpected contents before attempting any moves.
    if any(path.name not in STREAM_ASSETS for path in rollback_dir.iterdir()):
        raise RuntimeError("Rollback directory contains unexpected assets.")

    _move_assets(replacement + previous)
    rollback_dir.rmdir()


def _regenerate_configuration(directory):
    """Build playlist and Ezstream configuration for their new location."""
    generate_playlist(directory)
    generate_ezstream_config(directory)


def _stop_broadcast():
    """Require the managed broadcast to stop before moving its assets."""
    stop_background_stream()
    if is_background_stream_running():
        raise RuntimeError("The managed background broadcast did not stop.")


def _start_verified_broadcast():
    """Start Ezstream and require successful playback verification."""
    pid = start_background_stream()
    if verify_background_stream() is False:
        raise RuntimeError("Background stream playback verification failed.")
    return pid


def _record_activation(stream):
    """Commit pending metadata as the active stream in one DB transaction."""
    with transaction.atomic():
        stream.uploaded_at = stream.pending_uploaded_at
        stream.track_names = stream.pending_track_names
        stream.activated_at = timezone.now()
        stream.pending_uploaded_at = None
        stream.pending_track_names = ""
        stream.save(update_fields=[
            "uploaded_at",
            "track_names",
            "activated_at",
            "pending_uploaded_at",
            "pending_track_names",
        ])


def _recover_activation(root, previous_running, promoted):
    """Restore assets and the previous broadcast after an activation error."""
    if promoted:
        # Check actual process state, even if starting Ezstream raised an error.
        if is_background_stream_running():
            _stop_broadcast()
        rollback_promoted_assets(root)
        _regenerate_configuration(root / "temp")

    # Never restart from a potentially incomplete asset promotion.
    _require_no_rollback(root)
    if previous_running and not is_background_stream_running():
        _start_verified_broadcast()


def _cleanup_after_activation(root):
    """Remove obsolete assets and reset preparation state after DB commit.

    Cleanup errors are logged independently and cannot roll back a committed
    activation. Unremoved rollback assets require attention before reuse.
    """
    try:
        audio_dir = root / "temp" / "audio"
        audio_dir.mkdir(parents=True, exist_ok=True)
        (audio_dir / ".gitkeep").touch()
    except OSError:
        logger.exception("Activation succeeded, but temporary audio setup failed.")

    try:
        shutil.rmtree(root / "rollback")
    except OSError:
        logger.exception("Activation succeeded, but rollback asset cleanup failed.")

    try:
        reset_processing_status()
    except OSError:
        logger.exception("Activation succeeded, but processing status reset failed.")


def activate_background_stream(background_stream, lock_fd=None):
    """Activate prepared assets and retain the previous stream until verified.

    Return the new process ID, track count and activation timestamp.
    The supplied lock descriptor is inherited by asynchronous workers.
    """
    root = Path(settings.BACKGROUND_STREAM_ROOT)
    lock = processing_lock() if lock_fd is None else inherited_processing_lock(lock_fd)

    with lock:
        background_stream.refresh_from_db()
        files = validate_prepared_stream(background_stream)
        _require_no_rollback(root)
        _require_autocommit("Activation")

        previous_running = is_background_stream_running()
        promoted = False

        try:
            if previous_running:
                _stop_broadcast()

            current_dir = promote_prepared_assets(root)
            promoted = True
            _regenerate_configuration(current_dir)
            pid = _start_verified_broadcast()
            _record_activation(background_stream)
        except Exception:
            logger.exception("Background stream activation failed.")
            try:
                _recover_activation(root, previous_running, promoted)
            except Exception as exception:
                logger.exception("Background stream recovery failed; manual recovery required.")
                raise RuntimeError(
                    "Activation and rollback failed. Inspect the streaming assets "
                    "and logs before attempting another activation."
                ) from exception
            raise

        _cleanup_after_activation(root)
        logger.info("Background stream activated successfully. PID: %s, tracks: %s", pid, len(files))
        return {
            "pid": pid,
            "track_count": len(files),
            "activated_at": background_stream.activated_at,
        }


def discard_prepared_stream(background_stream):
    """Invalidate and remove prepared assets without changing the active stream."""
    root = Path(settings.BACKGROUND_STREAM_ROOT)

    with processing_lock():
        background_stream.refresh_from_db()
        _require_no_rollback(root)
        _require_autocommit("Discard")

        if background_stream.archive:
            raise ValueError("An uploaded archive is awaiting processing.")
        if not background_stream.pending_track_names:
            raise ValueError("No prepared replacement exists.")

        # Invalidate the replacement before deleting any of its files.
        background_stream.pending_track_names = ""
        background_stream.pending_uploaded_at = None
        background_stream.save(update_fields=[
            "pending_track_names",
            "pending_uploaded_at",
        ])

        cleanup_prepared_files()
        safely_cleanup_orphaned_archives(background_stream)
        reset_processing_status()
        logger.info("Prepared background stream discarded.")
