from django.contrib import admin, messages
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.http import HttpResponseRedirect, JsonResponse
from django.urls import path, reverse
from django.utils import timezone
from django.views.decorators.http import require_POST
from django.views.decorators.cache import never_cache

from .locks import processing_lock, is_processing_locked, ProcessingInProgressError
from .models import BackgroundStream
from .processes import start_background_stream_processing
from .services import safely_cleanup_orphaned_archives
from .status import get_processing_status, recover_interrupted_processing, reset_processing_status



@admin.register(BackgroundStream)
class BackgroundStreamAdmin(admin.ModelAdmin):
    list_display = (
        "__str__",
        "uploaded_at",
    )

    readonly_fields = (
        "uploaded_at",
        "track_names",
    )

    fields = (
        "archive",
        "uploaded_at",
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
            obj.uploaded_at = timezone.now()

        super().save_model(request, obj, form, change)

        if archive_changed:

            def finalize_archive_upload():
                obj.refresh_from_db()

                reset_processing_status()
                safely_cleanup_orphaned_archives(obj)

            transaction.on_commit(finalize_archive_upload)

    def get_readonly_fields(self, request, obj=None):
        fields = super().get_readonly_fields(request, obj)

        if request.method != "POST" and is_processing_locked():
            return (*fields, "archive")

        return fields

    def changeform_view(
        self,
        request,
        object_id=None,
        form_url="",
        extra_context=None,
    ):
        extra_context = {
            **(extra_context or {}),
            "show_save_and_continue": False,
            "show_save_and_add_another": False,
        }

        if request.method == "POST":
            try:
                with processing_lock():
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
                    "Please wait until processing has completed "
                    "before making changes.",
                    level=messages.WARNING,
                )

                return HttpResponseRedirect(request.path)

        return super().changeform_view(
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
                self.admin_site.admin_view(require_POST(self.process_archive_view)),
                name="background_streams_process",
            ),
            path(
                "status/",
                self.admin_site.admin_view(never_cache(self.processing_status_view)),
                name="background_streams_status",
            ),
            path(
                "discard/",
                self.admin_site.admin_view(
                    require_POST(self.discard_archive_view)
                ),
                name="background_streams_discard",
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

    def processing_status_view(self, request):
        stream = self.model.objects.filter(pk=1).first()

        if not self.has_view_or_change_permission(request, stream):
            raise PermissionDenied

        status = recover_interrupted_processing()

        locked = is_processing_locked()

        has_archive = bool(stream and stream.archive)

        can_change = bool(
            stream and self.has_change_permission(request, stream)
        )

        return JsonResponse({
            **status,
            "locked": locked,
            "has_archive": has_archive,
            "can_process": (
                has_archive and can_change and not locked
            ),
            "can_discard": (
                has_archive
                and can_change
                and not locked
                and status["status"] == "idle"
            ),
        })

    def response_change(self, request, obj):
        request.POST = request.POST.copy()
        request.POST["_continue"] = "1"

        return super().response_change(request, obj)

    def response_add(self, request, obj, post_url_continue=None):
        request.POST = request.POST.copy()
        request.POST["_continue"] = "1"

        return super().response_add(
            request,
            obj,
            post_url_continue,
        )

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

                if status["status"] != "idle":
                    return JsonResponse(
                        {
                            "success": False,
                            "error": (
                                "The archive cannot be discarded "
                                "after processing has started."
                            ),
                        },
                        status=409,
                    )

                storage = stream.archive.storage
                archive_name = stream.archive.name

                # Clear the database reference before deleting the file.
                stream.archive = ""
                stream.save(update_fields=["archive"])

                try:
                    storage.delete(archive_name)

                except OSError:
                    # Restore the reference if deletion fails.
                    stream.archive = archive_name
                    stream.save(update_fields=["archive"])
                    raise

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
            "Uploaded archive discarded successfully. "
            "Your existing background stream has not been modified.",
            level=messages.SUCCESS,
        )

        return JsonResponse({"success": True})