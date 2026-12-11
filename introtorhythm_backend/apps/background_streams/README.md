# Background Streams

## Overview

The `background_streams` Django application manages the preparation, activation, and playback of a continuously running background radio stream using FFmpeg, Ezstream, and Icecast.

Administrators can upload ZIP archives containing audio files, prepare those files for streaming, and activate a replacement playlist. Preparation takes place independently of the current broadcast, allowing new music to be uploaded and converted without interrupting playback.

The application is designed to maintain a single active background stream and a single pending replacement while minimizing disk usage and protecting the existing broadcast during replacement.

### Design objectives

- Keep the active broadcast independent of audio preparation.
- Normalize uploaded audio to a consistent streaming format.
- Preserve useful audio metadata while removing embedded artwork.
- Run time-consuming operations outside Django web requests.
- Prevent concurrent operations from modifying shared streaming assets.
- Verify replacement playback before committing activation and removing previous assets.
- Avoid unnecessary audio duplication and external task queue dependencies.
- Keep background broadcast management independent of scheduled show playback.

## Application structure

```text
background_streams/
├── admin.py
├── models.py
├── services.py
├── activation.py
├── broadcast.py
├── processes.py
├── locks.py
├── status.py
├── management/
│   └── commands/
│       ├── process_background_stream.py
│       └── activate_background_stream.py
├── migrations/
├── templates/
│   └── admin/background_streams/backgroundstream/
│       └── change_form.html
└── static/
    └── background_streams/
        ├── css/admin.css
        └── js/admin.js
```

The application separates persistent data, request handling, audio preparation, stream activation, broadcast control, and supporting infrastructure into distinct modules.

## Module responsibilities

### `models.py` — Persistent stream information

Defines the singleton `BackgroundStream` model, which stores information about the active stream and its pending replacement.

| Field | Purpose |
| --- | --- |
| `archive` | Uploaded ZIP archive awaiting preparation. |
| `uploaded_at` | Original upload timestamp of the active stream. |
| `track_names` | Track listing of the active stream. |
| `activated_at` | Timestamp of the most recent successful activation. |
| `pending_uploaded_at` | Upload timestamp of the pending replacement. |
| `pending_track_names` | Track listing of the prepared replacement. |

The database describes the configured stream and its replacement. It does not independently establish whether Ezstream is currently running or delivering audio.

### `admin.py` — Administration and request handling

Provides the Django admin interface and custom endpoints used to manage background streams.

Responsibilities include:

- Registering the model and configuring administrative fields.
- Handling archive uploads and enforcing permissions.
- Preventing conflicting operations and uploads while a replacement is prepared.
- Exposing preparation, status, archive discard, activation, and prepared replacement discard endpoints.
- Delegating streaming operations to the appropriate service modules.
- Returning JSON responses and administrative notifications.

The admin layer serves as the entry point for user interactions rather than the primary implementation of audio processing or broadcast control.

### `services.py` — Audio preparation and file management

Converts an uploaded ZIP archive into a collection of streaming-ready audio files and configuration assets.

Responsibilities include:

- Extracting supported audio files individually to reduce temporary disk usage.
- Converting audio with FFmpeg to stereo MP3 at 44.1 kHz and 128 kbps constant bitrate.
- Reading and preserving useful textual metadata and removing embedded artwork.
- Generating sanitized filenames and handling filename collisions.
- Validating converted audio with FFprobe.
- Generating M3U playlists and Ezstream XML configurations.
- Validating prepared assets before activation.
- Removing temporary preparation files and unreferenced uploaded archives.

The playlist and configuration generators accept a stream directory, allowing the same implementation to be used for temporary preparation and permanent activation.

Audio preparation does not start or stop the active broadcast.

### `activation.py` — Stream lifecycle orchestration

Coordinates the replacement of the currently active background stream with a prepared replacement.

Responsibilities include:

- Validating prepared streaming assets.
- Coordinating the shutdown of the previous managed broadcast.
- Preserving previous assets in a temporary rollback directory.
- Promoting prepared assets to permanent storage using filesystem renames.
- Regenerating playlist and configuration paths.
- Starting the replacement broadcast and verifying audio delivery.
- Updating active and pending database fields after successful verification.
- Removing previous streaming assets after successful activation.
- Attempting to restore the previous stream if activation fails.
- Discarding a prepared replacement without intentionally modifying the active stream.

This module orchestrates a complete application-level operation. It delegates audio and configuration work to `services.py` and process control to `broadcast.py`.

### `broadcast.py` — Ezstream process management

Manages the long-running Ezstream executable responsible for sending audio to Icecast.

Responsibilities include:

- Starting and stopping the dedicated background Ezstream process.
- Persisting process identity in a private PID file.
- Validating the process ID, Linux boot ID, process start time, executable, configuration path, and process group.
- Using Linux PID file descriptors for targeted process termination.
- Attempting graceful shutdown before forced termination when necessary.
- Checking whether the managed broadcast is running.
- Verifying that Icecast responds with the expected MP3 content type and delivers audio data.

Broadcast control is independent of audio preparation and database activation. Starting or stopping Ezstream does not itself replace the configured playlist or change the active stream's database records.

The background broadcast is managed independently of the existing scheduled-show Ezstream process.

### `processes.py` — Asynchronous task execution

Launches long-running Python management commands in separate subprocesses so that Django web requests do not need to remain open throughout preparation or activation.

Responsibilities include:

- Launching the preparation management command.
- Launching the activation management command.
- Redirecting subprocess output to private log files.
- Transferring the processing lock to the child process.
- Waiting on child processes to help prevent zombie processes while the launching worker remains alive.

This module launches application tasks; it does not implement audio conversion or stream activation itself. It also does not manage the long-running Ezstream broadcast, which belongs to `broadcast.py`.

### `locks.py` — Concurrency protection

Provides exclusive filesystem locking using Linux `flock` to coordinate operations across Django workers and management commands.

The processing lock prevents conflicting operations, such as uploading another archive while a replacement is being prepared or activated.

The lock can be inherited by a child management command, allowing an operation to remain protected after the initiating HTTP request has completed.

The long-running Ezstream broadcast does not retain the processing lock. This allows the next replacement to be prepared while the current stream continues playing.

### `status.py` — Processing state and progress

Maintains a filesystem-backed JSON status record used by the Django admin interface.

The record includes the current preparation state, total and processed track counts, current track, timestamps, and error information.

The module provides functions for reading, updating, resetting, and atomically writing status information. It also detects interrupted preparation operations by checking whether the processing lock is still held.

The admin interface polls the status endpoint to display preparation progress. This status record is separate from the persistent model and does not independently establish live broadcast health.

## Management commands

Management commands provide entry points for running service operations independently of the web server.

| Command | Responsibility |
| --- | --- |
| `process_background_stream` | Invokes the audio preparation service in `services.py`. |
| `activate_background_stream` | Invokes the stream activation service in `activation.py`. |

These commands are thin wrappers around the underlying service functions. They can be invoked directly for development and maintenance or launched asynchronously by `processes.py`.

The subprocess architecture avoids the need for Celery, Redis, or an external task queue.

## Admin interface assets

| File | Responsibility |
| --- | --- |
| `change_form.html` | Custom Django admin markup for preparation, progress, prepared replacement information, and stream actions. |
| `admin.js` | Status polling, progress rendering, conditional field visibility, confirmation handling, and asynchronous requests. |
| `admin.css` | Styling for custom panels, progress indicators, track listings, buttons, and dialogs. |

The interface distinguishes the currently configured stream from its pending replacement. Server-side permissions and locking remain responsible for enforcing operation restrictions; JavaScript controls presentation and user interaction.

## Stream lifecycle

A replacement passes through three principal stages:

| Stage | Description |
| --- | --- |
| Pending archive | A ZIP archive has been uploaded but has not yet been converted. |
| Prepared replacement | Audio has been converted and validated, and its playlist and configuration are ready for activation. |
| Active stream | The replacement has been promoted, playback has been verified during activation, and its metadata has been committed to the database. |

A prepared replacement must be activated or discarded before another archive can be uploaded through the admin workflow. A successful activation does not guarantee that the broadcast remains online indefinitely; process and playback health can change afterward.

### Audio preparation workflow

```mermaid
flowchart TD
    A[Django admin] --> B[admin.py]
    B --> C[processes.py]
    C --> D[process_background_stream command]
    D --> E[services.py]
    E --> F[Extract, convert and validate audio]
    F --> G[Generate playlist and configuration]
    G --> H[Prepared assets in temp/]
    E --> I[status.py]
    E --> J[Update pending model information]
```

The preparation operation runs under the processing lock. The current broadcast and its permanent assets remain separate from temporary preparation assets. The uploaded archive is removed after successful preparation.

### Stream activation workflow

```mermaid
flowchart TD
    A[Django admin] --> B[admin.py]
    B --> C[processes.py]
    C --> D[activate_background_stream command]
    D --> E[activation.py]
    E --> F[Validate prepared replacement]
    F --> G[Stop previous managed broadcast]
    G --> H[Preserve old assets and promote replacement]
    H --> I[Regenerate permanent configuration paths]
    I --> J[Start replacement Ezstream process]
    J --> K{Playback verified?}
    K -->|Yes| L[Commit active stream information]
    L --> M[Remove previous assets and reset temporary storage]
    K -->|No| N[Attempt rollback and restore previous broadcast]
```

`activation.py` coordinates the sequence, calling `services.py` for validation and configuration generation and `broadcast.py` for process control and playback verification.

The diagram illustrates the intended workflow. Errors during promotion, startup, or database updates can also trigger rollback. A brief broadcast interruption is possible during switching, and rollback itself can fail.

## Runtime storage

Generated audio, configurations, logs, and state files are stored outside the application source directory under `BACKGROUND_STREAM_ROOT`.

```text
uploads/background_streams/
├── current/
│   ├── audio/
│   ├── playlist.m3u
│   └── ezstream.xml
├── temp/
│   ├── uploads/
│   ├── audio/
│   ├── playlist.m3u
│   └── ezstream.xml
├── rollback/
├── processing.lock
├── processing.json
├── processing.log
├── activation.log
├── ezstream.pid
└── ezstream.log
```

Not every file or directory is present at every stage of the lifecycle.

### Storage directories

| Directory | Purpose |
| --- | --- |
| `current/` | Permanent audio and configuration assets used by the configured active stream. |
| `temp/uploads/` | Pending uploaded ZIP archives. |
| `temp/audio/` | Converted audio belonging to the prepared replacement. |
| `temp/` | Temporary playlist and Ezstream configuration. |
| `rollback/` | Previous active assets retained during activation for possible recovery. Normally removed after successful activation or rollback. |

Promotion uses filesystem renames rather than copying the audio collection, avoiding an additional full copy of the replacement. The relevant directories must reside on the same filesystem for this approach.

### Runtime files

| File | Purpose |
| --- | --- |
| `processing.lock` | Exclusive operation lock shared by preparation, activation, and other protected operations. |
| `processing.json` | Preparation state and progress information. |
| `processing.log` | Output from the preparation management command. |
| `activation.log` | Output from the activation management command. |
| `ezstream.pid` | JSON record identifying the managed Ezstream process. |
| `ezstream.log` | Output and errors from the background Ezstream process. |
| `playlist.m3u` | Ordered list of absolute audio file paths. Ezstream is configured to shuffle playback. |
| `ezstream.xml` | Icecast connection details, stream format, and playlist configuration. |

Runtime assets are excluded from version control, with directory placeholders retained where appropriate. Configuration files containing Icecast credentials, PID records, and runtime logs are intended to use owner-only permissions. The runtime directory must not be exposed through public media or static file serving.

## Architectural boundaries

The service modules are intentionally separated according to responsibility:

| Responsibility | Module |
| --- | --- |
| Prepare music and generate streaming assets | `services.py` |
| Coordinate replacement of a configured stream | `activation.py` |
| Control the streaming executable | `broadcast.py` |
| Launch asynchronous Python jobs | `processes.py` |
| Prevent conflicting operations | `locks.py` |
| Report preparation progress | `status.py` |

For example, stopping a broadcast through `broadcast.py` leaves the active playlist, audio files, and database information intact. Activating a replacement through `activation.py` coordinates an entire lifecycle operation, including stopping and starting the broadcast, moving assets, verifying playback, and updating the database.

This distinction allows broadcast control, audio preparation, and stream replacement to be maintained and tested independently.

## Dependencies and configuration

The application uses Django and Python standard-library facilities alongside the following system components:

- FFmpeg and FFprobe for audio conversion and validation.
- Ezstream for continuous MP3 playback to Icecast.
- Icecast for distributing the stream to listeners.
- Linux filesystem locking, `/proc` process information, and PID file descriptor support for concurrency and process management.

Relevant Django settings include:

| Setting | Purpose |
| --- | --- |
| `BACKGROUND_STREAM_ROOT` | Root directory for background stream runtime assets. |
| `BACKGROUND_MOUNTPOINT` | Dedicated Icecast mountpoint for the background stream. |
| `EZSTREAM_HOST` | Icecast server hostname. |
| `EZSTREAM_PORT` | Icecast server port. |
| `EZSTREAM_PASSWORD` | Icecast source authentication password. |

The background stream uses its own mountpoint and runtime paths rather than the scheduled-show process configuration.

## Implementation status and operational considerations

Initial audio preparation and activation have been verified in local development, including audible Icecast playback and continued operation after the launching Django shell exits.

The admin activation and prepared replacement discard backend integration is in progress. The complete browser-driven replacement workflow and rollback of a running broadcast still require end-to-end verification.

Before production deployment, additional considerations include:

- Recovery after interrupted activation or incomplete filesystem promotion.
- Protection against unresolved rollback states and stale browser actions.
- Recovery when process identity records are missing or invalid.
- Automatic broadcast recovery following unexpected termination or server restart.
- Persistent activation-specific progress and error reporting.
- Runtime log rotation, filesystem permissions, and web server access restrictions.
- Automated failure and rollback testing.

Filesystem renames and atomic status-file writes protect individual operations but do not make the complete activation sequence crash-atomic. Playback verification is a practical health check, not a comprehensive audio decoding test or definitive source-identity check.

## Potential future organization

The service modules currently reside at the application root. A future organizational refactor could group them into a dedicated `services/` package, with `services.py` renamed to `preparation.py` and `processes.py` renamed to `tasks.py` for clarity.

This would preserve the existing responsibilities while aligning the application more closely with the organization of the scheduled playback services. It is a proposed refactor, not the current directory structure.
