"""
Manage the dedicated background Ezstream broadcast.

The background broadcast operates independently of scheduled
show playback and temporary audio preparation processes.
"""

import json
import os
import signal
import subprocess
import threading
import time

from django.conf import settings
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.request import urlopen
from urllib.error import URLError



EZSTREAM_BINARY = "/usr/bin/ezstream"


def get_broadcast_paths():
    """
    Return the background broadcast runtime paths.
    """
    root = Path(settings.BACKGROUND_STREAM_ROOT).resolve()

    return {
        "root": root,
        "config": root / "current" / "ezstream.xml",
        "pid": root / "ezstream.pid",
        "log": root / "ezstream.log",
    }


def get_boot_id():
    """
    Identify the current Linux boot session.
    """
    return Path(
        "/proc/sys/kernel/random/boot_id"
    ).read_text().strip()


def get_process_start_time(pid):
    """
    Retrieve the Linux process start time from /proc.

    The value represents clock ticks since system boot.
    """
    stat = Path(f"/proc/{pid}/stat").read_text()

    fields = stat.rsplit(")", 1)[1].strip().split()

    return int(fields[19])


def pid_matches_background_process(
    pid,
    start_time,
    boot_id,
):
    """
    Verify that a process belongs to the managed background
    broadcast.
    """
    if pid <= 1:
        return False

    paths = get_broadcast_paths()

    try:
        if boot_id != get_boot_id():
            return False

        if get_process_start_time(pid) != start_time:
            return False

        executable = Path(
            f"/proc/{pid}/exe"
        ).resolve(strict=True)

        if executable != Path(EZSTREAM_BINARY).resolve():
            return False

        cmdline = Path(
            f"/proc/{pid}/cmdline"
        ).read_bytes()

        arguments = os.fsdecode(
            cmdline
        ).rstrip("\x00").split("\x00")

        config_index = arguments.index("-c") + 1

        return (
            arguments[config_index] == str(paths["config"])
            and os.getpgid(pid) == pid
        )

    except (OSError, ValueError, IndexError):
        return False


def get_background_stream_pid():
    """
    Return the validated PID of the managed background
    broadcast, or None when no valid process exists.
    """
    paths = get_broadcast_paths()

    try:
        identity = json.loads(
            paths["pid"].read_text(encoding="utf-8")
        )

        pid = identity["pid"]
        start_time = identity["start_time"]
        boot_id = identity["boot_id"]

        if type(pid) is not int:
            return None

        if type(start_time) is not int:
            return None

        if not isinstance(boot_id, str):
            return None

    except (
        OSError,
        ValueError,
        KeyError,
        TypeError,
    ):
        return None

    if not pid_matches_background_process(
        pid,
        start_time,
        boot_id,
    ):
        return None

    return pid


def is_background_stream_running():
    """
    Determine whether the managed broadcast process exists.
    """
    return get_background_stream_pid() is not None


def write_process_identity(pid):
    """
    Persist the broadcast process identity atomically.

    Protect against partially written PID files.
    """
    paths = get_broadcast_paths()

    identity = {
        "pid": pid,
        "start_time": get_process_start_time(pid),
        "boot_id": get_boot_id(),
    }

    temporary_path = None

    try:
        with NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=paths["root"],
            prefix=".ezstream-pid-",
            delete=False,
        ) as file:
            temporary_path = Path(file.name)

            os.fchmod(file.fileno(), 0o600)

            json.dump(identity, file, indent=4)

            file.flush()
            os.fsync(file.fileno())

        os.replace(temporary_path, paths["pid"])

    finally:
        if temporary_path:
            temporary_path.unlink(missing_ok=True)

    return identity


def start_background_stream():
    """
    Launch the dedicated background Ezstream broadcast.

    Caller must hold the processing lock.

    Returns the PID of the newly launched process.
    """
    paths = get_broadcast_paths()

    if is_background_stream_running():
        raise RuntimeError(
            "The background stream is already running."
        )

    if not paths["config"].is_file():
        raise FileNotFoundError(
            "The background stream configuration does not exist."
        )

    if not os.access(EZSTREAM_BINARY, os.X_OK):
        raise RuntimeError(
            "The Ezstream executable is unavailable."
        )

    paths["pid"].unlink(missing_ok=True)

    with open(
        paths["log"],
        "ab",
        opener=lambda name, flags: os.open(name, flags, 0o600),
    ) as log_file:
        os.fchmod(log_file.fileno(), 0o600)

        process = subprocess.Popen(
            [
                EZSTREAM_BINARY,
                "-c",
                str(paths["config"]),
            ],
            cwd=str(paths["root"]),
            stdin=subprocess.DEVNULL,
            stdout=log_file,
            stderr=subprocess.STDOUT,
            start_new_session=True,
            close_fds=True,
        )

    try:
        write_process_identity(process.pid)

        if process.poll() is not None:
            raise RuntimeError(
                "Ezstream exited immediately after startup."
            )

        if get_background_stream_pid() != process.pid:
            raise RuntimeError(
                "Unable to validate the broadcast process."
            )

    except BaseException:
        if process.poll() is None:
            process.terminate()

            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()

        paths["pid"].unlink(missing_ok=True)

        raise

    threading.Thread(
        target=process.wait,
        daemon=True,
    ).start()

    return process.pid


def stop_background_stream():
    """
    Gracefully terminate the managed background broadcast.

    Caller must hold the processing lock.

    Returns True if a managed broadcast was stopped,
    or False if no managed broadcast was running.
    """
    paths = get_broadcast_paths()

    pid = get_background_stream_pid()

    if pid is None:
        paths["pid"].unlink(missing_ok=True)
        return False

    try:
        pid_fd = os.pidfd_open(pid)

    except ProcessLookupError:
        paths["pid"].unlink(missing_ok=True)
        return False

    try:
        # Revalidate ownership after obtaining the descriptor.
        if get_background_stream_pid() != pid:
            raise RuntimeError(
                "Broadcast process identity changed."
            )

        try:
            signal.pidfd_send_signal(
                pid_fd,
                signal.SIGTERM,
            )

        except ProcessLookupError:
            pass

        deadline = time.monotonic() + 5

        while get_background_stream_pid() == pid:
            if time.monotonic() >= deadline:
                break

            time.sleep(0.1)

        if get_background_stream_pid() == pid:
            try:
                signal.pidfd_send_signal(
                    pid_fd,
                    signal.SIGKILL,
                )

            except ProcessLookupError:
                pass

        deadline = time.monotonic() + 5

        while get_background_stream_pid() == pid:
            if time.monotonic() >= deadline:
                raise RuntimeError(
                    "Unable to stop the background broadcast."
                )

            time.sleep(0.1)

    finally:
        os.close(pid_fd)

    paths["pid"].unlink(missing_ok=True)

    return True


def verify_background_stream(timeout=15):
    """
    Verify that the managed background broadcast is running
    and Icecast is delivering MP3 data.

    Raise RuntimeError if verification fails.
    """
    host = settings.EZSTREAM_HOST
    port = settings.EZSTREAM_PORT
    mountpoint = settings.BACKGROUND_MOUNTPOINT

    url = f"http://{host}:{port}/{mountpoint.lstrip('/')}"

    deadline = time.monotonic() + timeout
    last_error = None

    while time.monotonic() < deadline:

        if not is_background_stream_running():
            raise RuntimeError(
                "The background broadcast process is not running."
            )

        try:
            remaining = deadline - time.monotonic()

            with urlopen(
                url,
                timeout=min(3, remaining),
            ) as response:

                content_type = response.headers.get_content_type()

                if content_type != "audio/mpeg":
                    raise RuntimeError(
                        f"Unexpected stream content type: {content_type}"
                    )

                audio_data = response.read(4096)

                if len(audio_data) == 4096:
                    if is_background_stream_running():
                        return True

                    raise RuntimeError(
                        "The broadcast stopped during verification."
                    )

        except (URLError, OSError, RuntimeError) as exception:
            last_error = exception

        time.sleep(0.5)

    raise RuntimeError(
        f"Unable to verify background stream playback: {last_error}"
    )