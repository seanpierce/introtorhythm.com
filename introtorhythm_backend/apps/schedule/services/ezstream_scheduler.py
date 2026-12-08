
"""
Utilities for managing scheduled playback and retention of
pre-recorded radio shows.

The scheduler manages a dedicated ezstream process independently
of the application's continuously running default ezstream service.

This module is intended to be invoked through authenticated
internal API endpoints periodically triggered by cron.
"""

import fcntl
import os
import signal
import subprocess
import threading
import time
import xml.etree.ElementTree as ET

from contextlib import contextmanager
from datetime import timedelta
from pathlib import Path

from django.conf import settings
from django.utils import timezone

from apps.schedule.models import Show


SCHEDULER_DIR = Path(settings.EZSTREAM_SCHEDULER_DIR)
CONFIG_PATH = SCHEDULER_DIR / "scheduler.xml"
PID_PATH = SCHEDULER_DIR / "scheduler.pid"
LOG_PATH = SCHEDULER_DIR / "scheduler-ezstream.log"
LOCK_PATH = SCHEDULER_DIR / "scheduler.lock"

EZSTREAM_BINARY = "/usr/bin/ezstream"


def prepare_scheduler_directory():
    """
    Ensures the scheduler directory exists and restricts access
    to the application user.
    """
    SCHEDULER_DIR.mkdir(
        parents=True,
        exist_ok=True,
        mode=0o700,
    )
    SCHEDULER_DIR.chmod(0o700)


@contextmanager
def open_private_file(path, mode):
    """
    Opens a scheduler file with owner-only permissions.

    Sensitive files are created with restrictive permissions
    rather than having their permissions changed after creation.
    """
    with open(
        path,
        mode,
        opener=lambda name, flags: os.open(name, flags, 0o600),
    ) as file:
        os.fchmod(file.fileno(), 0o600)
        yield file


@contextmanager
def scheduler_lock():
    """
    Serializes scheduler operations across Gunicorn workers.

    Prevents concurrent scheduler and cleanup requests from
    modifying the same configuration and PID files simultaneously.
    """
    prepare_scheduler_directory()

    with open_private_file(LOCK_PATH, "a+") as lock_file:
        fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX)

        try:
            yield
        finally:
            fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)


def get_show_for_current_hour():
    """
    Retrieves the active show scheduled to begin during the
    current local date and hour.

    The scheduler is invoked once per hour through an internal
    API endpoint.

    Returns:
        Show | None: The matching scheduled show, if one exists.
    """
    now = timezone.localtime()

    return Show.objects.filter(
        active=True,
        date=now.date(),
        start_time=now.hour,
    ).first()


def build_ezstream_config(audio_path: str):
    """
    Generates a private ezstream XML configuration for streaming
    a single pre-recorded audio file exactly once.

    Args:
        audio_path: Absolute filesystem path of the audio file.
    """
    prepare_scheduler_directory()

    ezstream = ET.Element("ezstream")

    servers = ET.SubElement(ezstream, "servers")
    server = ET.SubElement(servers, "server")

    ET.SubElement(server, "hostname").text = settings.EZSTREAM_HOST
    ET.SubElement(server, "user").text = "source"
    ET.SubElement(server, "port").text = str(settings.EZSTREAM_PORT)
    ET.SubElement(server, "password").text = settings.EZSTREAM_PASSWORD

    streams = ET.SubElement(ezstream, "streams")
    stream = ET.SubElement(streams, "stream")

    ET.SubElement(stream, "mountpoint").text = settings.EZSTREAM_MOUNTPOINT
    ET.SubElement(stream, "format").text = settings.EZSTREAM_FORMAT

    intakes = ET.SubElement(ezstream, "intakes")
    intake = ET.SubElement(intakes, "intake")

    ET.SubElement(intake, "filename").text = audio_path
    ET.SubElement(intake, "shuffle").text = "0"
    ET.SubElement(intake, "stream_once").text = "1"

    tree = ET.ElementTree(ezstream)

    with open_private_file(CONFIG_PATH, "wb") as config_file:
        tree.write(
            config_file,
            encoding="utf-8",
            xml_declaration=True,
        )


def pid_matches_scheduler_process(pid: int) -> bool:
    """
    Verifies that a PID belongs to an ezstream process using
    this scheduler's exact configuration path.

    This prevents accidentally terminating the default ezstream
    service or an unrelated process.

    Args:
        pid: Process ID to validate.

    Returns:
        bool: Whether the PID belongs to this scheduler.
    """
    if pid <= 1:
        return False

    try:
        cmdline = Path(f"/proc/{pid}/cmdline").read_bytes()

        arguments = os.fsdecode(cmdline).rstrip("\x00").split("\x00")

        if not arguments or Path(arguments[0]).name != "ezstream":
            return False

        config_index = arguments.index("-c") + 1

        return (
            arguments[config_index] == str(CONFIG_PATH)
            and os.getpgid(pid) == pid
        )

    except (OSError, ValueError, IndexError):
        return False


def get_scheduler_pid():
    """
    Retrieves the PID of the running scheduler process.

    Returns:
        int | None: A validated scheduler PID, or None when
        the PID file is missing, invalid or stale.
    """
    try:
        pid = int(PID_PATH.read_text().strip())

    except (OSError, ValueError):
        return None

    if not pid_matches_scheduler_process(pid):
        return None

    return pid


def stop_existing_scheduler_ezstream():
    """
    Gracefully terminates the existing scheduler process.

    SIGTERM is issued first to allow ezstream to disconnect
    cleanly from Icecast.

    If the process fails to exit, SIGKILL is used as a last
    resort. The PID file is removed after termination.
    """
    pid = get_scheduler_pid()

    if pid is None:
        PID_PATH.unlink(missing_ok=True)
        return

    try:
        os.killpg(pid, signal.SIGTERM)

        deadline = time.monotonic() + 2

        while pid_matches_scheduler_process(pid):
            if time.monotonic() >= deadline:
                break

            time.sleep(0.1)

        if pid_matches_scheduler_process(pid):
            os.killpg(pid, signal.SIGKILL)

        deadline = time.monotonic() + 2

        while pid_matches_scheduler_process(pid):
            if time.monotonic() >= deadline:
                raise RuntimeError(
                    "Unable to stop the existing scheduler process."
                )

            time.sleep(0.1)

    except ProcessLookupError:
        pass

    PID_PATH.unlink(missing_ok=True)


def start_scheduler_ezstream():
    """
    Launches ezstream in a separate process session and persists
    its PID.

    Standard output and error are written to a private log file.

    A background daemon thread waits on the child process,
    preventing it from remaining as a zombie after termination.

    Returns:
        int: PID of the newly launched ezstream process.
    """
    prepare_scheduler_directory()

    with open_private_file(LOG_PATH, "ab") as log_file:
        process = subprocess.Popen(
            [EZSTREAM_BINARY, "-c", str(CONFIG_PATH)],
            cwd=str(SCHEDULER_DIR),
            stdout=log_file,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )

    threading.Thread(
        target=process.wait,
        daemon=True,
    ).start()

    try:
        with open_private_file(PID_PATH, "w") as pid_file:
            pid_file.write(str(process.pid))

    except OSError:
        try:
            if pid_matches_scheduler_process(process.pid):
                os.killpg(process.pid, signal.SIGTERM)

        except ProcessLookupError:
            pass

        raise

    return process.pid


def scheduler_is_already_playing(audio_path: str) -> bool:
    """
    Determines whether the scheduler process is already running
    with a configuration referencing the requested audio file.

    Prevents repeated scheduler requests from restarting the
    same recording from the beginning.

    This validates process identity and configuration rather
    than independently confirming audio delivery to Icecast.

    Args:
        audio_path: Absolute filesystem path of the audio file.

    Returns:
        bool: Whether the requested recording is already assigned
        to a running scheduler process.
    """
    if get_scheduler_pid() is None:
        return False

    try:
        tree = ET.parse(CONFIG_PATH)

        configured_audio_path = tree.findtext(
            "./intakes/intake/filename"
        )

    except (ET.ParseError, OSError):
        return False

    return configured_audio_path == audio_path


def run_pre_recorded_show_scheduler():
    """
    Executes the pre-recorded show scheduling workflow.

    The workflow performs the following steps:

    1. Acquires an exclusive scheduler lock.
    2. Locates the scheduled show for the current date and hour.
    3. Verifies that a pre-recorded audio file has been assigned.
    4. Confirms that the audio file exists on disk.
    5. Checks whether the recording is already playing.
    6. Stops any existing scheduler-managed ezstream process.
    7. Generates a new ezstream configuration.
    8. Launches a dedicated ezstream process.

    Returns:
        dict: Status information describing the scheduler result.
    """
    with scheduler_lock():
        show = get_show_for_current_hour()
        now = timezone.localtime()

        if not show:
            return {
                "started": False,
                "message": f"No show for current time slot: {now}",
            }

        if not show.pre_recorded_show:
            return {
                "started": False,
                "message": f"Show '{show}' has no pre-recorded audio.",
            }

        audio_path = str(
            Path(show.pre_recorded_show.path).resolve()
        )

        if not Path(audio_path).is_file():
            return {
                "started": False,
                "message": f"Audio file does not exist: {audio_path}",
            }

        file_name = os.path.basename(
            show.pre_recorded_show.name
        )

        if scheduler_is_already_playing(audio_path):
            return {
                "started": False,
                "already_playing": True,
                "show_id": show.id,
                "audio": file_name,
                "message": f"Show '{show}' is already playing.",
            }

        stop_existing_scheduler_ezstream()

        build_ezstream_config(audio_path)
        start_scheduler_ezstream()

        return {
            "started": True,
            "show_id": show.id,
            "audio": file_name,
            "config": str(CONFIG_PATH),
        }


def cleanup_old_pre_recorded_shows():
    """
    Deletes pre-recorded audio files associated with shows
    older than seven days.

    Both active and inactive shows are eligible for cleanup.

    Recordings assigned to a running scheduler process are
    excluded from deletion.

    Show records and their associated images remain intact.

    Returns:
        dict: The number of deleted recordings and their
        associated show IDs and filenames.
    """
    cutoff = timezone.localtime() - timedelta(days=7)

    deleted = []

    with scheduler_lock():
        old_shows = Show.objects.filter(
            pre_recorded_show__isnull=False,
            start_date_time__lt=cutoff,
        ).exclude(
            pre_recorded_show=""
        )

        for show in old_shows:
            file_name = show.pre_recorded_show.name

            audio_path = str(
                Path(show.pre_recorded_show.path).resolve()
            )

            if scheduler_is_already_playing(audio_path):
                continue

            show.pre_recorded_show.delete(save=False)
            show.pre_recorded_show = None
            show.save(update_fields=["pre_recorded_show"])

            deleted.append({
                "show_id": show.id,
                "file": file_name,
            })

    return {
        "deleted_count": len(deleted),
        "deleted": deleted,
    }
