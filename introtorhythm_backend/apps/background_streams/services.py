import json
import logging
import os
import re
import shutil
import subprocess
import unicodedata
import xml.etree.ElementTree as ET

from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile

from django.conf import settings
from django.utils import timezone

from .locks import processing_lock, inherited_processing_lock
from .status import default_processing_status, write_processing_status, update_processing_status


logger = logging.getLogger(__name__)


AUDIO_EXTENSIONS = {
    ".mp3",
    ".wav",
    ".aif",
    ".aiff",
    ".flac",
    ".m4a",
    ".aac",
    ".ogg",
    ".opus",
    ".wma",
}

SAMPLE_RATE = 44100
BITRATE = "128k"
CHANNELS = 2


def convert_audio_files(background_stream):
    if not background_stream.archive:
        raise ValueError("No ZIP archive has been uploaded.")

    root = Path(settings.BACKGROUND_STREAM_ROOT)
    temp_dir = root / "temp"
    audio_dir = temp_dir / "audio"
    audio_dir.mkdir(parents=True, exist_ok=True)
    converted_files = []

    # Refuse to overwrite a previously prepared playlist.
    if any(path.name != ".gitkeep" for path in audio_dir.iterdir()):
        raise RuntimeError(
            "The temporary audio directory is not empty."
        )

    with ZipFile(background_stream.archive.path) as archive:
        members = sorted(
            [
                member
                for member in archive.infolist()
                if not member.is_dir()
                and Path(member.filename).suffix.lower()
                in AUDIO_EXTENSIONS
                and not any(
                    part.startswith(".") or part == "__MACOSX"
                    for part in Path(member.filename).parts
                )
            ],
            key=lambda member: member.filename.casefold(),
        )

        if not members:
            raise ValueError("No supported audio files found.")

        total = len(members)

        update_processing_status(total_tracks=total, processed_tracks=0)
        
        print(f"Found {total} audio files.", flush=True)

        try:
            with TemporaryDirectory(dir=temp_dir) as work_dir:
                work_dir = Path(work_dir)

                for index, member in enumerate(members, start=1):
                    original_name = Path(member.filename).name
                    extension = Path(original_name).suffix.lower()
                    source = work_dir / f"source{extension}"

                    update_processing_status(current_track=original_name)

                    print(f"[{index}/{total}] {original_name}", flush=True)

                    # Check space for the next extracted file.
                    free_space = shutil.disk_usage(temp_dir).free

                    if free_space < member.file_size + 100 * 1024**2:
                        raise RuntimeError("Insufficient disk space for conversion.")

                    try:
                        # Extract only the current file.
                        with archive.open(member) as src:
                            with source.open("wb") as dst:
                                shutil.copyfileobj(src, dst)

                        # Retrieve metadata after the file is closed.
                        metadata = get_audio_metadata(source)
                        # Generate a unique metadata-based filename.
                        output = generate_audio_filename(audio_dir, metadata, original_name)
                        
                        update_processing_status(current_track=output.name)
                        convert_to_mp3(source, output)
                        validate_mp3(output)

                        converted_files.append(output)

                        update_processing_status(processed_tracks=len(converted_files))

                        print(f"  Converted: {output.name}", flush=True)

                    finally:
                        # Remove the extracted source file.
                        source.unlink(missing_ok=True)

        except BaseException:
            # Remove incomplete output from this processing attempt.
            for path in audio_dir.glob("*.mp3"):
                path.unlink()

            raise

    return converted_files
def convert_to_mp3(source, output):
    command = [
        "ffmpeg",
        "-nostdin",
        "-hide_banner",
        "-loglevel", "error",
        "-y",
        "-i", str(source),
        "-map", "0:a:0",
        "-map_metadata", "0",
        "-vn",
        "-c:a", "libmp3lame",
        "-ar", str(SAMPLE_RATE),
        "-ac", str(CHANNELS),
        "-b:a", BITRATE,
        str(output),
    ]

    result = subprocess.run(
        command,
        capture_output=True,
        text=True,
    )

    if result.returncode != 0:
        raise RuntimeError(
            f"FFmpeg conversion failed:\n{result.stderr}"
        )


def validate_mp3(path):
    command = [
        "ffprobe",
        "-v", 
        "error",
        "-show_entries",
        "stream=codec_type,codec_name,sample_rate,channels,bit_rate",
        "-of", 
        "json",
        str(path),
    ]

    result = subprocess.run(
        command,
        capture_output=True,
        text=True,
        check=True,
    )

    streams = json.loads(result.stdout).get("streams", [])

    if len(streams) != 1 or streams[0].get("codec_type") != "audio":
        raise ValueError(
            f"Expected exactly one audio stream and no embedded "
            f"artwork: {path.name}"
        )

    audio = streams[0]

    expected = {
        "codec_name": "mp3",
        "sample_rate": str(SAMPLE_RATE),
        "channels": CHANNELS,
        "bit_rate": "128000",
    }

    for key, value in expected.items():
        if audio.get(key) != value:
            raise ValueError(
                f"Invalid {key} in {path.name}: "
                f"expected {value}, got {audio.get(key)}"
            )


def generate_playlist(stream_dir=None):
    """
    Generate an M3U playlist for a background stream directory.

    Defaults to the temporary preparation directory.
    """
    if stream_dir is None:
        stream_dir = Path(settings.BACKGROUND_STREAM_ROOT) / "temp"

    stream_dir = Path(stream_dir)
    audio_dir = stream_dir / "audio"

    files = sorted(audio_dir.glob("*.mp3"))

    if not files:
        raise ValueError("No converted audio files found.")

    playlist_path = stream_dir / "playlist.m3u"

    with playlist_path.open("w", encoding="utf-8") as playlist:
        for file in files:
            playlist.write(f"{file.resolve()}\n")

    print(
        f"Generated playlist with {len(files)} tracks.",
        flush=True,
    )

    return playlist_path

def generate_ezstream_config(stream_dir=None):
    """
    Generate an Ezstream configuration for a background
    stream directory.

    Defaults to the temporary preparation directory.
    """
    if stream_dir is None:
        stream_dir = Path(settings.BACKGROUND_STREAM_ROOT) / "temp"

    stream_dir = Path(stream_dir)

    playlist_path = stream_dir / "playlist.m3u"
    config_path = stream_dir / "ezstream.xml"

    if not playlist_path.is_file():
        raise FileNotFoundError("Playlist does not exist.")

    ezstream = ET.Element("ezstream")

    # Icecast connection
    servers = ET.SubElement(ezstream, "servers")
    server = ET.SubElement(servers, "server")

    ET.SubElement(server, "hostname").text = settings.EZSTREAM_HOST
    ET.SubElement(server, "user").text = "source"
    ET.SubElement(server, "port").text = str(settings.EZSTREAM_PORT)
    ET.SubElement(server, "password").text = settings.EZSTREAM_PASSWORD

    # Stream configuration
    streams = ET.SubElement(ezstream, "streams")
    stream = ET.SubElement(streams, "stream")

    ET.SubElement(stream, "mountpoint").text = (
        settings.BACKGROUND_MOUNTPOINT
    )
    ET.SubElement(stream, "format").text = "MP3"

    # Playlist configuration
    intakes = ET.SubElement(ezstream, "intakes")
    intake = ET.SubElement(intakes, "intake")

    ET.SubElement(intake, "type").text = "playlist"
    ET.SubElement(intake, "filename").text = str(
        playlist_path.resolve()
    )
    ET.SubElement(intake, "shuffle").text = "1"
    ET.SubElement(intake, "stream_once").text = "0"

    tree = ET.ElementTree(ezstream)
    ET.indent(tree, space="    ")

    # Protect Icecast credentials.
    with open(
        config_path,
        "wb",
        opener=lambda name, flags: os.open(name, flags, 0o600),
    ) as config_file:
        os.fchmod(config_file.fileno(), 0o600)

        tree.write(
            config_file,
            encoding="utf-8",
            xml_declaration=True,
        )

    print(f"Generated Ezstream configuration: {config_path}")

    return config_path

def cleanup_prepared_files():
    """
    Remove previously prepared background stream assets.

    Preserve uploaded archives, .gitkeep files, and the
    currently active background stream.
    """
    root = Path(settings.BACKGROUND_STREAM_ROOT)
    temp_dir = root / "temp"
    audio_dir = temp_dir / "audio"

    if audio_dir.exists():
        for file in audio_dir.glob("*.mp3"):
            file.unlink()

    for filename in ("playlist.m3u", "ezstream.xml"):
        (temp_dir / filename).unlink(missing_ok=True)


def _process_background_stream(background_stream):
    """
    Prepare an uploaded ZIP archive for background streaming.

    Convert audio, generate the playlist and ezstream
    configuration, update the track listing, and remove
    the source archive after successful preparation.

    Does not modify or interrupt the active background stream.
    """
    if not background_stream.archive:
        raise ValueError("No ZIP archive has been uploaded.")

    if not background_stream.archive.storage.exists(
        background_stream.archive.name
    ):
        raise FileNotFoundError("Uploaded ZIP archive does not exist.")

    # Verify the archive before removing previous temporary assets.
    with ZipFile(background_stream.archive.path):
        pass

    background_stream.pending_track_names = ""
    background_stream.save(update_fields=["pending_track_names"])

    cleanup_prepared_files()

    try:
        converted_files = convert_audio_files(background_stream)
        update_processing_status(status="finalizing", current_track=None)
        playlist_path = generate_playlist()
        config_path = generate_ezstream_config()

    except Exception:
        cleanup_prepared_files()
        raise

    # Update the track listing.
    background_stream.pending_track_names = "\n".join(
        file.name for file in sorted(converted_files)
    )

    background_stream.save(update_fields=["pending_track_names"])

    # Remove the source archive after successful preparation.
    background_stream.archive.delete(save=False)
    background_stream.save(update_fields=["archive"])
    safely_cleanup_orphaned_archives(background_stream)

    print("\nBackground stream preparation complete.", flush=True)
    print(f"Tracks: {len(converted_files)}", flush=True)
    print(f"Playlist: {playlist_path}", flush=True)
    print(f"Configuration: {config_path}", flush=True)

    return {
        "track_count": len(converted_files),
        "playlist_path": str(playlist_path),
        "config_path": str(config_path),
    }


def get_audio_metadata(path):
    """
    Retrieve artist and title metadata using ffprobe.
    """
    command = [
        "ffprobe",
        "-v", "error",
        "-show_entries", "format_tags=artist,title",
        "-of", "json",
        str(path),
    ]

    result = subprocess.run(
        command,
        capture_output=True,
        text=True,
        check=True,
    )

    metadata = json.loads(result.stdout)
    tags = metadata.get("format", {}).get("tags", {})

    return {
        key.lower(): value.strip()
        for key, value in tags.items()
        if isinstance(value, str)
    }


def sanitize_filename(value):
    """
    Remove unsafe filename characters while preserving
    readable text and Unicode characters.
    """
    value = unicodedata.normalize("NFC", value)

    value = re.sub(r'[<>:"/\\|?*\x00-\x1f\x7f]', "_", value)
    value = re.sub(r"\s+", " ", value)

    return value.strip(" .")


def generate_audio_filename(audio_dir, metadata, original_name):
    """
    Generate a metadata-based filename without overwriting
    an existing audio file.
    """
    artist = sanitize_filename(metadata.get("artist", ""))
    title = sanitize_filename(metadata.get("title", ""))

    original_title = sanitize_filename(
        Path(original_name).stem
    ) or "Untitled"

    if artist:
        filename = f"{artist} - {title or original_title}"
    elif title:
        filename = f"Unknown Artist - {title}"
    else:
        filename = original_title

    # Leave room for the extension and duplicate suffix.
    filename = filename.encode("utf-8")[:200].decode(
        "utf-8", errors="ignore"
    )

    existing_names = {
        path.name.casefold()
        for path in audio_dir.iterdir()
    }

    output = audio_dir / f"{filename}.mp3"
    counter = 2

    while output.name.casefold() in existing_names:
        output = audio_dir / f"{filename} ({counter}).mp3"
        counter += 1

    return output


def process_background_stream(background_stream, lock_fd=None):
    lock = (
        processing_lock()
        if lock_fd is None
        else inherited_processing_lock(lock_fd)
    )

    with lock:
        background_stream.refresh_from_db()

        if not background_stream.archive:
            raise ValueError("No ZIP archive has been uploaded.")

        status = default_processing_status()
        status.update(status="processing", started_at=timezone.now().isoformat())
        write_processing_status(status)

        try:
            result = _process_background_stream(background_stream)

        except BaseException as exc:
            update_processing_status(
                status="failed",
                current_track=None,
                finished_at=timezone.now().isoformat(),
                error=str(exc) or type(exc).__name__,
            )

            raise

        update_processing_status(
            status="completed",
            current_track=None,
            finished_at=timezone.now().isoformat(),
            error=None,
        )

        return result


def cleanup_orphaned_archives(background_stream, dry_run=True):
    """
    Remove uploaded ZIP archives that are no longer
    referenced by the BackgroundStream record.

    Caller must hold the processing lock.
    """
    root = Path(settings.BACKGROUND_STREAM_ROOT)
    uploads_dir = root / "temp" / "uploads"

    if not uploads_dir.exists():
        return []

    referenced_archive = (
        Path(background_stream.archive.path).resolve()
        if background_stream.archive
        else None
    )

    removed = []

    for path in uploads_dir.iterdir():
        if path.is_symlink() or not path.is_file():
            continue

        if path.suffix.lower() != ".zip":
            continue

        if path.resolve() == referenced_archive:
            continue

        size = path.stat().st_size

        if not dry_run:
            path.unlink()

        removed.append({
            "name": path.name,
            "size": size,
        })

    return removed


def safely_cleanup_orphaned_archives(background_stream):
    """
    Clean up orphaned archives without failing an otherwise
    successful operation.

    Caller must hold the processing lock.
    """
    try:
        removed = cleanup_orphaned_archives(
            background_stream,
            dry_run=False,
        )

        for file in removed:
            logger.info(
                "Removed orphaned archive: %s (%s bytes)",
                file["name"],
                file["size"],
            )

        return removed

    except OSError:
        logger.exception(
            "Unable to complete orphaned archive cleanup."
        )

        return []


def validate_prepared_stream(background_stream):
    """
    Validate the prepared replacement before activation.

    Caller must hold the processing lock.

    Returns the validated audio paths without modifying
    the filesystem or database.
    """
    if background_stream.archive:
        raise ValueError(
            "An uploaded archive is still awaiting processing."
        )

    if not background_stream.pending_track_names.strip():
        raise ValueError(
            "No prepared replacement stream exists."
        )

    root = Path(settings.BACKGROUND_STREAM_ROOT)

    temp_dir = root / "temp"
    audio_dir = temp_dir / "audio"

    playlist_path = temp_dir / "playlist.m3u"
    config_path = temp_dir / "ezstream.xml"

    if not audio_dir.is_dir():
        raise FileNotFoundError(
            "Prepared audio directory does not exist."
        )

    if not playlist_path.is_file():
        raise FileNotFoundError(
            "Prepared playlist does not exist."
        )

    if not config_path.is_file():
        raise FileNotFoundError(
            "Prepared Ezstream configuration does not exist."
        )

    audio_files = sorted(audio_dir.glob("*.mp3"))

    if not audio_files:
        raise ValueError(
            "No prepared MP3 files were found."
        )

    for audio_file in audio_files:
        if (
            audio_file.is_symlink()
            or not audio_file.is_file()
            or audio_file.stat().st_size == 0
        ):
            raise ValueError(
                f"Invalid prepared audio file: {audio_file.name}"
            )

    expected_track_names = [
        audio_file.name
        for audio_file in audio_files
    ]

    recorded_track_names = (
        background_stream.pending_track_names.splitlines()
    )

    if expected_track_names != recorded_track_names:
        raise ValueError(
            "Prepared audio does not match the database track listing."
        )

    expected_playlist = [
        str(audio_file.resolve())
        for audio_file in audio_files
    ]

    actual_playlist = playlist_path.read_text(
        encoding="utf-8"
    ).splitlines()

    if expected_playlist != actual_playlist:
        raise ValueError(
            "Prepared playlist does not match the audio files."
        )

    if config_path.stat().st_size == 0:
        raise ValueError(
            "Prepared Ezstream configuration is empty."
        )

    return audio_files