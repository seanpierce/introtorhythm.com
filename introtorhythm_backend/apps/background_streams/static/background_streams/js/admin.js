(() => {
    const panel = document.getElementById(
        "background-stream-panel"
    );

    if (!panel) return;

    const form = panel.closest("form");

    const statusLabel = document.getElementById(
        "processing-status"
    );

    const progress = document.getElementById(
        "processing-progress"
    );

    const count = document.getElementById(
        "processing-count"
    );

    const track = document.getElementById(
        "processing-track"
    );

    const notice = document.getElementById(
        "processing-notice"
    );

    const error = document.getElementById(
        "processing-error"
    );

    const processButton = document.getElementById(
        "process-archive-button"
    );

    const discardButton = document.getElementById(
        "discard-archive-button"
    );

    const discardDialog = document.getElementById(
        "discard-archive-dialog"
    );

    const cancelDiscardButton = document.getElementById(
        "cancel-discard-button"
    );

    const confirmDiscardButton = document.getElementById(
        "confirm-discard-button"
    );

    const refreshButton = document.getElementById(
        "refresh-stream-button"
    );

    const archiveInput = document.getElementById(
        "id_archive"
    );

    const saveButtons = form.querySelectorAll(
        '[type="submit"]'
    );

    const clearArchiveInput = form.querySelector(
        '[name="archive-clear"]'
    );

    const percentageLabel = document.getElementById(
        "processing-percentage"
    );

    const trackNamesRow = form.querySelector(
        ".form-row.field-track_names"
    );

    const archiveHelpText = document.getElementById(
        "id_archive_helptext"
    );

    const preparedPanel = document.getElementById(
        "prepared-stream-panel"
    );

    const preparedCount = document.getElementById(
        "prepared-stream-count"
    );

    const preparedUploadedAt = document.getElementById(
        "prepared-stream-uploaded-at"
    );

    const preparedTrackList = document.getElementById(
        "prepared-stream-track-list"
    );

    const activateStreamButton = document.getElementById(
        "activate-stream-button"
    );

    const discardPreparedButton = document.getElementById(
        "discard-prepared-button"
    );

    const uploadedAtRow = document.querySelector(
    ".field-uploaded_at"
    );

    const activatedAtRow = document.querySelector(
        ".field-activated_at"
    );

    const submitRows = document.querySelectorAll(
        ".submit-row"
    );

    const archiveRow = document.querySelector(".field-archive");

    let starting = false;
    let wasLocked = false;
    let dirty = false;
    let latestStatus = null;
    let discarding = false;

    function showError(message) {
        error.textContent = message || "";
        error.hidden = !message;
    }

    function setFormLocked(locked) {
        if (archiveInput) {
            archiveInput.disabled = locked;
        }

        if (clearArchiveInput) {
            clearArchiveInput.disabled = locked;
        }

        saveButtons.forEach(button => {
            button.disabled = locked;
        });
    }

    function renderPreparedStream(data) {
        if (!preparedPanel) {
            return;
        }

        const hasPreparedStream = Boolean(
            data.has_prepared_stream
        );

        preparedPanel.hidden = !hasPreparedStream;

        if (archiveRow) {
            archiveRow.hidden = hasPreparedStream;
        }

        if (!hasPreparedStream) {
            return;
        }

        const tracks = data.pending_track_names || [];

        preparedCount.textContent =
            `${tracks.length} tracks successfully prepared.`;

        preparedTrackList.textContent = tracks.join("\n");

        if (data.pending_uploaded_at) {
            const uploadedAt = new Date(
                data.pending_uploaded_at
            );

            preparedUploadedAt.textContent =
                `Archive uploaded at: ${uploadedAt.toLocaleString()}`;

            preparedUploadedAt.hidden = false;
        } else {
            preparedUploadedAt.hidden = true;
        }
    }

    function renderStatus(data) {
        latestStatus = data;
        renderPreparedStream(data);

        const hasActiveStream = Boolean(
            data.has_active_stream
        );

        if (uploadedAtRow) {
            uploadedAtRow.hidden = !hasActiveStream;
        }

        if (activatedAtRow) {
            activatedAtRow.hidden = !hasActiveStream;
        }

        submitRows.forEach(row => {
            row.hidden = Boolean(data.has_prepared_stream);
        });

        const locked = data.locked || starting || discarding;

        panel.hidden = !(
            data.has_archive ||
            locked ||
            data.status === "failed"
        );

        if (trackNamesRow) {
            trackNamesRow.hidden = !hasActiveStream;
        }

        if (archiveHelpText) {
            archiveHelpText.hidden = !panel.hidden;
        }

        const total = data.total_tracks || 0;
        const processed = data.processed_tracks || 0;
        const percentage = total
            ? Math.min(100, (processed / total) * 100)
            : 0;

        progress.value = percentage;
        percentageLabel.textContent = `${Math.round(percentage)}%`;
        panel.dataset.status = data.status;

        count.textContent = total
            ? `${processed} of ${total} tracks processed`
            : "";

        track.textContent = data.current_track
            ? `Currently processing: ${data.current_track}`
            : "";

        const labels = {
            idle: "Awaiting processing",
            pending: "Ready to process",
            processing: "Processing audio files...",
            finalizing: "Finalizing background stream...",
            completed: "Preparation complete",
            failed: "Preparation failed",
        };

        const displayStatus =
            data.status === "idle" && data.has_archive
                ? "pending"
                : data.status;

        const showProgress = [
            "processing",
            "finalizing",
            "completed",
            "failed",
        ].includes(displayStatus);

        progress.hidden = !showProgress;
        percentageLabel.hidden = !showProgress;
        count.hidden = !showProgress;
        track.hidden = !showProgress;

        statusLabel.textContent =
            labels[displayStatus] || "Unknown status";

        if (
            locked &&
            !["processing", "finalizing"].includes(data.status)
        ) {
            statusLabel.textContent =
                "Background stream is busy...";
        }

        if (locked) {
            notice.textContent =
                "ZIP archive uploads and saving are temporarily " +
                "disabled while the background stream is busy.";

        } else if (dirty) {
            notice.textContent =
                "Save your ZIP archive before starting processing.";

        } else if (data.has_archive) {
            notice.textContent =
                "Your ZIP archive has been uploaded successfully. " +
                'Click "Process uploaded archive" to begin.';

        } else if (data.status === "completed") {
            notice.textContent =
                "Your prepared background stream is ready " +
                "for activation.";

        } else {
            notice.textContent =
                "Upload and save a ZIP archive to begin.";
        }

        showError(data.error);

        setFormLocked(locked || data.can_upload === false);

        if (processButton) {
            processButton.disabled =
                locked ||
                dirty ||
                !data.can_process;
        }

        if (discardButton) {
            discardButton.hidden = !data.can_discard;

            discardButton.disabled =
                locked ||
                dirty ||
                !data.can_discard;
        }

        // Refresh the native admin form when processing ends,
        // so the archive and track listing reflect the database.
        if (wasLocked && !locked) {
            if (!dirty) {
                window.location.reload();
                return;
            }

            refreshButton.hidden = false;
        }

        // A form rendered while locked may not contain a file input.
        if (!locked && processButton && !archiveInput) {
            refreshButton.hidden = false;
        }

        wasLocked = locked;
    }

    async function fetchStatus() {
        try {
            const response = await fetch(
                panel.dataset.statusUrl,
                {
                    credentials: "same-origin",
                    cache: "no-store",
                }
            );

            if (!response.ok) {
                throw new Error(
                    "Unable to retrieve processing status."
                );
            }

            const data = await response.json();

            if (!starting && !discarding) {
                renderStatus(data);
            }

        } catch (exception) {
            showError(exception.message);

            if (processButton) {
                processButton.disabled = true;
            }
        }
    }

    async function startProcessing() {
        if (starting || dirty) return;

        if (
            !window.confirm(
                "Process the uploaded background stream ZIP archive?"
            )
        ) {
            return;
        }

        starting = true;
        processButton.disabled = true;

        setFormLocked(true);

        showError(null);

        statusLabel.textContent =
            "Starting background stream processing...";

        notice.textContent =
            "ZIP archive uploads are temporarily disabled.";

        const csrfToken = form.querySelector(
            '[name="csrfmiddlewaretoken"]'
        ).value;

        try {
            const response = await fetch(
                panel.dataset.processUrl,
                {
                    method: "POST",
                    credentials: "same-origin",
                    headers: {
                        "X-CSRFToken": csrfToken,
                        "Accept": "application/json",
                    },
                }
            );

            const data = await response.json();

            if (!response.ok || !data.success) {
                throw new Error(
                    data.error || "Unable to start processing."
                );
            }

            wasLocked = true;

        } catch (exception) {
            showError(exception.message);

            starting = false;
            setFormLocked(false);

            if (processButton) {
                processButton.disabled = true;
            }

            return;

        } finally {
            starting = false;
        }

        await fetchStatus();
    }

    async function discardArchive() {
        if (
            starting ||
            discarding ||
            dirty ||
            !latestStatus?.can_discard
        ) {
            return;
        }

        discarding = true;

        confirmDiscardButton.disabled = true;
        cancelDiscardButton.disabled = true;
        discardButton.disabled = true;

        if (processButton) {
            processButton.disabled = true;
        }

        setFormLocked(true);
        showError(null);

        try {
            const csrfToken = form.querySelector('[name="csrfmiddlewaretoken"]').value;

            const response = await fetch(
                panel.dataset.discardUrl,
                {
                    method: "POST",
                    credentials: "same-origin",
                    headers: {
                        "X-CSRFToken": csrfToken,
                        "Accept": "application/json",
                    },
                }
            );

            const data = await response.json();

            if (!response.ok || !data.success) {
                throw new Error(
                    data.error || "Unable to discard archive."
                );
            }

            window.location.reload();

        } catch (exception) {
            discarding = false;

            confirmDiscardButton.disabled = false;
            cancelDiscardButton.disabled = false;
            discardDialog.close();

            if (latestStatus) {
                renderStatus(latestStatus);
            }

            showError(exception.message);
        }
    }

    form.addEventListener("change", () => {
        dirty = true;

        if (latestStatus) {
            renderStatus(latestStatus);
        }
    });

    if (processButton) {
        processButton.addEventListener(
            "click",
            startProcessing
        );
    }

    refreshButton.addEventListener("click", () => {
        if (
            !dirty ||
            window.confirm("Discard unsaved changes?")
        ) {
            window.location.reload();
        }
    });

    if (discardButton && discardDialog) {
        discardButton.addEventListener("click", () => {
            if (!discardButton.disabled) {
                discardDialog.showModal();
            }
        });

        cancelDiscardButton.addEventListener("click", () => {
            discardDialog.close();
        });

        confirmDiscardButton.addEventListener(
            "click",
            discardArchive
        );

        discardDialog.addEventListener("cancel", event => {
            if (discarding) {
                event.preventDefault();
            }
        });
    }

    async function poll() {
        await fetchStatus();

        window.setTimeout(poll, 2000);
    }


    poll();

})();