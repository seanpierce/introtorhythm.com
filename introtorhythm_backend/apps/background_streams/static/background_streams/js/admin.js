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

    const processDialog = document.getElementById(
        "process-archive-dialog"
    );

    const cancelProcessButton = document.getElementById(
        "cancel-process-button"
    );

    const confirmProcessButton = document.getElementById(
        "confirm-process-button"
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

    if (archiveInput && archiveRow) {
        const uploadButton = document.createElement("input");

        uploadButton.type = "submit";
        uploadButton.name = "_save";
        uploadButton.value = "Upload archive";
        uploadButton.className = "default archive-upload-button";
        uploadButton.disabled = true;
        uploadButton.hidden = true;

        archiveInput.insertAdjacentElement(
            "afterend",
            uploadButton
        );

        archiveInput.addEventListener("change", () => {
            const hasFile = archiveInput.files.length > 0;

            uploadButton.hidden = !hasFile;
            uploadButton.disabled = archiveInput.disabled || !hasFile;
        });
    }

    const saveButtons = form.querySelectorAll(
        '[type="submit"]'
    );

    const preparedOperationStatus = document.getElementById("prepared-operation-status");
    const preparedOperationError = document.getElementById("prepared-operation-error");
    const preparedDialog = document.getElementById("prepared-operation-dialog");
    const preparedDialogTitle = document.getElementById("prepared-dialog-title");
    const preparedDialogDescription = document.getElementById("prepared-dialog-description");
    const cancelPreparedButton = document.getElementById("cancel-prepared-button");
    const confirmPreparedButton = document.getElementById("confirm-prepared-button");

    let preparedOperation = null;
    let pendingConfirmation = null;
    let statusRequestVersion = 0;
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
            button.disabled =
                locked ||
                (
                    button.name === "_save" &&
                    !archiveInput?.files.length
                );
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
            archiveRow.hidden =
                hasPreparedStream ||
                Boolean(data.has_archive) ||
                Boolean(data.locked);
        }

        const busy = data.locked || starting || discarding || Boolean(preparedOperation);

        if (activateStreamButton) {
            activateStreamButton.disabled = busy || dirty || !data.can_activate || !preparedPanel.dataset.activateUrl;
        }
        if (discardPreparedButton) {
            discardPreparedButton.disabled = busy || dirty || !data.can_discard_prepared || !preparedPanel.dataset.discardUrl;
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
        if (!locked && data.can_upload && processButton && !archiveInput) {
            refreshButton.hidden = false;
            panel.hidden = false;
        }

        wasLocked = locked;
    }

    async function fetchStatus() {
        if (starting || discarding || preparedOperation) return;
        const version = ++statusRequestVersion;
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

            if (version === statusRequestVersion && !starting && !discarding && !preparedOperation) {
                renderStatus(data);
            }

        } catch (exception) {
            if (version !== statusRequestVersion || starting || discarding || preparedOperation) return;
            showError(exception.message);
            if (activateStreamButton) activateStreamButton.disabled = true;
            if (discardPreparedButton) discardPreparedButton.disabled = true;
            if (preparedOperationError && !preparedPanel.hidden) {
                preparedOperationError.textContent = exception.message;
                preparedOperationError.hidden = false;
            }

            if (processButton) {
                processButton.disabled = true;
            }
        }
    }

    async function startProcessing() {
        if (starting || discarding || preparedOperation || dirty || !latestStatus?.can_process) return;

        starting = true;
        ++statusRequestVersion;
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
            preparedOperation ||
            dirty ||
            !latestStatus?.can_discard
        ) {
            return;
        }

        discarding = true;
        ++statusRequestVersion;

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

    if (processButton && processDialog) {
        processButton.addEventListener("click", () => {
            if (
                !processButton.disabled &&
                latestStatus?.can_process
            ) {
                processDialog.showModal();
            }
        });

        cancelProcessButton.addEventListener("click", () => {
            processDialog.close();
        });

        confirmProcessButton.addEventListener("click", () => {
            processDialog.close();

            if (
                !processButton.disabled &&
                latestStatus?.can_process
            ) {
                startProcessing();
            }
        });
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

    function openPreparedConfirmation(operation) {
        const activating = operation === "activate";
        const previousActivatedAt = latestStatus?.activated_at ?? null;
        const allowed = activating
            ? latestStatus?.can_activate
            : latestStatus?.can_discard_prepared;
        if (!allowed || starting || discarding || preparedOperation || dirty) return;

        pendingConfirmation = operation;
        preparedDialogTitle.textContent = activating
            ? "Activate background stream?"
            : "Discard prepared replacement?";
        preparedDialogDescription.textContent = activating
            ? "The prepared tracks will replace the current background stream. Playback may be briefly interrupted while the new stream starts."
            : "The prepared replacement audio and configuration will be permanently deleted. Your current background stream will remain unaffected.";
        confirmPreparedButton.textContent = activating
            ? "Activate background stream"
            : "Discard replacement";
        confirmPreparedButton.classList.toggle("danger-action", !activating);
        preparedDialog.showModal();
    }

    async function runPreparedOperation(operation) {
        const activating = operation === "activate";
        const previousActivatedAt = latestStatus?.activated_at ?? null;

        const allowed = activating
            ? latestStatus?.can_activate
            : latestStatus?.can_discard_prepared;
        if (!allowed || starting || discarding || preparedOperation || dirty) return;

        preparedOperation = operation;
        ++statusRequestVersion;
        activateStreamButton.disabled = true;
        discardPreparedButton.disabled = true;

        if (processButton) processButton.disabled = true;
        if (discardButton) discardButton.disabled = true;

        setFormLocked(true);

        preparedOperationError.hidden = true;
        preparedOperationStatus.hidden = false;
        preparedOperationStatus.textContent = activating
            ? "Activating background stream..."
            : "Discarding prepared replacement...";

        try {
            const csrfToken = form.querySelector('[name="csrfmiddlewaretoken"]').value;
            const url = activating ? preparedPanel.dataset.activateUrl : preparedPanel.dataset.discardUrl;
            const response = await fetch(url, {
                method: "POST",
                credentials: "same-origin",
                headers: {
                    "X-CSRFToken": csrfToken,
                    "Accept": "application/json",
                },
            });

            const result = await response.json();

            if (!response.ok || !result.success) {
                throw new Error(result.error || "Operation could not be completed.");
            }

            if (!activating) {
                window.location.reload();
                return;
            }

            // The activation endpoint acknowledges launch, not completion.
            const deadline = Date.now() + 90000;
            let unlockedSamples = 0;

            while (Date.now() < deadline) {
                await new Promise(resolve => window.setTimeout(resolve, 1000));

                const statusResponse = await fetch(panel.dataset.statusUrl, {
                    credentials: "same-origin",
                    cache: "no-store",
                });

                if (!statusResponse.ok) throw new Error("Unable to retrieve activation status.");

                const data = await statusResponse.json();
                latestStatus = data;

                if (data.locked) {
                    unlockedSamples = 0;
                    continue;
                }

                // A second unlocked sample avoids a stale snapshot at lock release.
                if (++unlockedSamples < 2) continue;

                if (
                    !data.locked &&
                    data.status === "idle" &&
                    data.can_upload &&
                    data.has_active_stream &&
                    !data.has_prepared_stream &&
                    !data.has_archive &&
                    data.activated_at &&
                    data.activated_at !== previousActivatedAt
                ) {
                    window.location.reload();
                    return;
                }

                throw new Error("Activation did not complete successfully. Check activation.log for details.");
            }

            throw new Error("Activation is taking longer than expected. Refresh the page to check its status.");
        } catch (exception) {
            preparedOperation = null;
            preparedOperationStatus.hidden = true;
            preparedOperationError.textContent = exception.message;
            preparedOperationError.hidden = false;
            // Keep controls disabled until a fresh server status arrives.
            await fetchStatus();
        }
    }

    if (preparedDialog && activateStreamButton && discardPreparedButton) {
        activateStreamButton.addEventListener("click", () => openPreparedConfirmation("activate"));
        discardPreparedButton.addEventListener("click", () => openPreparedConfirmation("discard"));
        cancelPreparedButton.addEventListener("click", () => preparedDialog.close());
        confirmPreparedButton.addEventListener("click", () => {
            const operation = pendingConfirmation;
            preparedDialog.close();
            if (operation) runPreparedOperation(operation);
        });
    }

    async function poll() {
        await fetchStatus();

        window.setTimeout(poll, 2000);
    }


    poll();

})();
