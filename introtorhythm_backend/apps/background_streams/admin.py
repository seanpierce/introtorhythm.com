
from django.contrib import admin, messages
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.http import HttpResponseRedirect, JsonResponse
from django.urls import path
from django.utils import timezone
from django.views.decorators.http import require_POST
from django.views.decorators.cache import never_cache

from .activation import discard_prepared_stream
from .locks import (
    processing_lock,
    is_processing_locked,
    ProcessingInProgressError,
)
from .models import BackgroundStream
from .processes import (
    start_background_stream_activation,
    start_background_stream_processing,
)
from .services import (
    cleanup_prepared_files,
    safely_cleanup_orphaned_archives,
)
from .status import (
    get_processing_status,
    recover_interrupted_processing,
    reset_processing_status,
)


@admin.register(BackgroundStream)
class BackgroundStreamAdmin(admin.ModelAdmin):
    list_display = (
        "__str__",
        "uploaded_at",
    )

    readonly_fields = (
        "uploaded_at",
        "activated_at",
        "track_names",
    )

    fields = (
        "archive",
        "activated_at",
        "track_names",
    )

    change_form_template = (
        "admin/background_streams/backgroundstream/change_form.html"
    )

    def has_add_permission(self, request):
        return (
            super().has_add_permission(request)
            and not BackgroundStream.objects.exists()
        )

    def has_delete_permission(self, request, obj=None):
        return False

    def save_model(self, request, obj, form, change):
        archive_changed = "archive" in form.changed_data

        if archive_changed and obj.archive:
            obj.pending_uploaded_at = timezone.now()

        super().save_model(request, obj, form, change)

        if archive_changed:

            def finalize_archive_upload():
                obj.refresh_from_db()

                reset_processing_status()
                safely_cleanup_orphaned_archives(obj)

            transaction.on_commit(finalize_archive_upload)

    def get_readonly_fields(self, request, obj=None):
        readonly = list(
            super().get_readonly_fields(request, obj)
        )

        if request.method != "POST":
            locked = is_processing_locked()

            has_prepared_stream = bool(
                obj
                and obj.pending_track_names
                and not obj.archive
            )

            if locked or has_prepared_stream:
                readonly.append("archive")

        return readonly

    def changeform_view(
        self,
        request,
        object_id=None,
        form_url="",
        extra_context=None,
    ):
        # Display successful activation notification.
        if (
            request.method == "GET"
            and object_id == "1"
            and self.has_change_permission(request)
            and not is_processing_locked()
        ):
            pending_activation = request.session.get(
                "background_stream_pending_activation"
            )

            if pending_activation is not None:
                stream = self.model.objects.filter(pk=1).first()

                if (
                    stream
                    and stream.activated_at
                    and stream.track_names
                    and not stream.pending_track_names
                    and not stream.archive
                    and stream.activated_at.isoformat()
                    != pending_activation["previous_activated_at"]
                ):
                    request.session.pop(
                        "background_stream_pending_activation",
                        None,
                    )

                    self.message_user(
                        request,
                        "The background stream was successfully activated. "
                        "The new playlist is now broadcasting.",
                        level=messages.SUCCESS,
                    )

        extra_context = {
            **(extra_context or {}),
            "show_save_and_continue": False,
            "show_save_and_add_another": False,
        }

        if request.method == "POST":
            try:
                with processing_lock():
                    stream = BackgroundStream.objects.filter(
                        pk=1
                    ).first()

                    if (
                        stream
                        and stream.pending_track_names
                        and not stream.archive
                    ):
                        self.message_user(
                            request,
                            "Activate or discard the prepared replacement before uploading another archive.",
                            level=messages.WARNING,
                        )

                        return HttpResponseRedirect(request.path)

                    return super().changeform_view(
                        request,
                        object_id,
                        form_url,
                        extra_context,
                    )

            except ProcessingInProgressError:
                self.message_user(
                    request,
                    "Background stream processing is in progress. "
                    "Please wait until processing has completed before making changes.",
                    level=messages.WARNING,
                )

                return HttpResponseRedirect(request.path)

        return super().changeform_view(
            request,
            object_id,
            form_url,
            extra_context,
        )

    def change_view(
        self,
        request,
        object_id,
        form_url="",
        extra_context=None,
    ):
        if (
            request.method == "GET"
            and request.session.pop(
                "background_stream_activation_success",
                False,
            )
        ):
            messages.success(
                request,
                "The background stream was successfully activated. "
                "The new playlist is now broadcasting.",
            )

        return super().change_view(
            request,
            object_id,
            form_url,
            extra_context,
        )

    def get_urls(self):
        urls = super().get_urls()

        custom_urls = [
            path(
                "process/",
                self.admin_site.admin_view(
                    require_POST(self.process_archive_view)
                ),
                name="background_streams_process",
            ),
            path(
                "status/",
                self.admin_site.admin_view(
                    never_cache(self.processing_status_view)
                ),
                name="background_streams_status",
            ),
            path(
                "discard/",
                self.admin_site.admin_view(
                    require_POST(self.discard_archive_view)
                ),
                name="background_streams_discard",
            ),
            path(
                "activate/",
                self.admin_site.admin_view(
                    require_POST(self.activate_stream_view)
                ),
                name="background_streams_activate",
            ),
            path(
                "discard-prepared/",
                self.admin_site.admin_view(
                    require_POST(self.discard_prepared_view)
                ),
                name="background_streams_discard_prepared",
            ),
        ]

        return custom_urls + urls

    def process_archive_view(self, request):
        stream = self.model.objects.filter(pk=1).first()

        if not self.has_change_permission(request, stream):
            raise PermissionDenied

        if stream is None:
            return JsonResponse(
                {
                    "success": False,
                    "error": "No background stream record exists.",
                },
                status=404,
            )

        try:
            pid = start_background_stream_processing()

        except ProcessingInProgressError as exc:
            return JsonResponse(
                {
                    "success": False,
                    "error": str(exc),
                },
                status=409,
            )

        except (ValueError, FileNotFoundError) as exc:
            return JsonResponse(
                {
                    "success": False,
                    "error": str(exc),
                },
                status=400,
            )

        return JsonResponse(
            {
                "success": True,
                "pid": pid,
            },
            status=202,
        )

    def activate_stream_view(self, request):
        stream = BackgroundStream.objects.filter(pk=1).first()

        if stream is None:
            return JsonResponse(
                {"error": "Background stream does not exist."},
                status=404,
            )

        if not self.has_change_permission(request, stream):
            return JsonResponse(
                {"error": "Permission denied."},
                status=403,
            )

        try:
            pid = start_background_stream_activation()
            request.session["background_stream_pending_activation"] = {
                "previous_activated_at": (
                    stream.activated_at.isoformat()
                    if stream.activated_at
                    else None
                ),
            }

        except ProcessingInProgressError:
            return JsonResponse(
                {"error": "Another operation is in progress."},
                status=409,
            )

        except (ValueError, RuntimeError, OSError) as exception:
            return JsonResponse(
                {"error": str(exception)},
                status=400,
            )

        return JsonResponse(
            {
                "success": True,
                "pid": pid,
            },
            status=202,
        )

    def discard_prepared_view(self, request):
        stream = BackgroundStream.objects.filter(pk=1).first()

        if stream is None:
            return JsonResponse(
                {"error": "Background stream does not exist."},
                status=404,
            )

        if not self.has_change_permission(request, stream):
            return JsonResponse(
                {"error": "Permission denied."},
                status=403,
            )

        try:
            discard_prepared_stream(stream)

        except ProcessingInProgressError:
            return JsonResponse(
                {"error": "Another operation is in progress."},
                status=409,
            )

        except (ValueError, RuntimeError, OSError) as exception:
            return JsonResponse(
                {"error": str(exception)},
                status=400,
            )

        self.message_user(
            request,
            "Prepared replacement discarded. The current background stream was not affected.",
            level=messages.SUCCESS,
        )

        return JsonResponse({"success": True})

    def processing_status_view(self, request):
        stream = self.model.objects.filter(pk=1).first()

        if not self.has_view_or_change_permission(request, stream):
            raise PermissionDenied

        status = recover_interrupted_processing()

        locked = is_processing_locked()

        # Refresh the database state after checking the processing lock.
        stream = self.model.objects.filter(pk=1).first()

        has_archive = bool(stream and stream.archive)

        can_change = bool(
            stream and self.has_change_permission(request, stream)
        )

        has_prepared_stream = bool(
            stream
            and stream.pending_track_names
            and not stream.archive
        )

        has_active_stream = bool(
            stream
            and stream.activated_at
            and stream.track_names
        )

        return JsonResponse({
            **status,
            "locked": locked,
            "has_archive": has_archive,

            "can_process": (
                has_archive
                and can_change
                and not locked
            ),

            "can_discard": (
                has_archive
                and can_change
                and not locked
                and status["status"] in ("idle", "failed")
            ),

            "has_prepared_stream": has_prepared_stream,
            "has_active_stream": has_active_stream,
            "activated_at": (
                stream.activated_at.isoformat()
                if stream and stream.activated_at
                else None
            ),

            "pending_uploaded_at": (
                stream.pending_uploaded_at.isoformat()
                if stream and stream.pending_uploaded_at
                else None
            ),

            "pending_track_names": (
                stream.pending_track_names.splitlines()
                if has_prepared_stream
                else []
            ),

            "can_upload": (
                can_change
                and not locked
                and not has_prepared_stream
            ),

            "can_activate": (
                can_change
                and not locked
                and has_prepared_stream
            ),

            "can_discard_prepared": (
                can_change
                and not locked
                and has_prepared_stream
            ),
        })

    def response_change(self, request, obj):
        return HttpResponseRedirect(request.path)

    def response_add(self, request, obj, post_url_continue=None):
        return HttpResponseRedirect("../1/change/")

    def discard_archive_view(self, request):
        stream = self.model.objects.filter(pk=1).first()

        if not self.has_change_permission(request, stream):
            raise PermissionDenied

        try:
            with processing_lock():
                stream = self.model.objects.filter(pk=1).first()

                if stream is None or not stream.archive:
                    return JsonResponse(
                        {
                            "success": False,
                            "error": "No uploaded archive to discard.",
                        },
                        status=400,
                    )

                status = get_processing_status()

                if status["status"] not in ("idle", "failed"):
                    return JsonResponse(
                        {
                            "success": False,
                            "error": "The archive cannot be discarded while processing is in progress.",
                        },
                        status=409,
                    )

                storage = stream.archive.storage
                archive_name = stream.archive.name

                # Clear the database reference before deleting the file.
                previous_pending_uploaded_at = stream.pending_uploaded_at
                stream.archive = ""
                stream.pending_uploaded_at = None

                stream.save(update_fields=[
                    "archive",
                    "pending_uploaded_at",
                ])

                try:
                    storage.delete(archive_name)

                except OSError:
                    stream.archive = archive_name
                    stream.pending_uploaded_at = previous_pending_uploaded_at

                    stream.save(update_fields=[
                        "archive",
                        "pending_uploaded_at",
                    ])

                    raise

                if status["status"] == "failed":
                    stream.pending_track_names = ""
                    stream.save(update_fields=["pending_track_names"])
                    cleanup_prepared_files()

                reset_processing_status()
                safely_cleanup_orphaned_archives(stream)

        except ProcessingInProgressError as exc:
            return JsonResponse(
                {
                    "success": False,
                    "error": str(exc),
                },
                status=409,
            )

        except OSError:
            return JsonResponse(
                {
                    "success": False,
                    "error": "Unable to delete the uploaded archive.",
                },
                status=500,
            )

        self.message_user(
            request,
            "Uploaded archive discarded successfully. Your existing background stream has not been modified.",
            level=messages.SUCCESS,
        )

        return JsonResponse({"success": True})
