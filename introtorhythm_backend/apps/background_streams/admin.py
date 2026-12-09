from django.contrib import admin
from django.utils import timezone

from .models import BackgroundStream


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

    def has_add_permission(self, request):
        return (
            super().has_add_permission(request)
            and not BackgroundStream.objects.exists()
        )

    def has_delete_permission(self, request, obj=None):
        return False

    def save_model(self, request, obj, form, change):
        if "archive" in form.changed_data and obj.archive:
            obj.uploaded_at = timezone.now()

        super().save_model(request, obj, form, change)