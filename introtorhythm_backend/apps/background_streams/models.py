from django.conf import settings
from django.core.files.storage import FileSystemStorage
from django.core.validators import FileExtensionValidator
from django.db import models


class BackgroundStream(models.Model):
    archive = models.FileField(
        verbose_name="Upload new ZIP archive to stream",
        storage=FileSystemStorage(location=settings.BACKGROUND_STREAM_ROOT),
        upload_to="temp/uploads/",
        validators=[FileExtensionValidator(["zip"])],
        max_length=500,
        blank=True,
        help_text=(
            "* Upload a ZIP archive containing audio files for the new background stream.\n"
            "* Supported formats: MP3, WAV, AIFF, AIF, FLAC, M4A, AAC, OGG, OPUS and WMA.\n"
            "* All tracks will be converted to stereo MP3 (44.1 kHz, 128 kbps CBR).\n"
            "* Artist and title metadata will be preserved where available, and embedded artwork will be removed.\n"
            "* The new playlist will be prepared without interrupting the current stream.\n\n"
            "<strong>After you select your ZIP, click save to access the processing menu.</strong>"
        ),
    )

    uploaded_at = models.DateTimeField(
        verbose_name="Current stream uploaded at",
        null=True,
        editable=False,
    )

    track_names = models.TextField(
        verbose_name="Current stream track listing",
        blank=True,
        editable=False,
    )

    pending_uploaded_at = models.DateTimeField(
        verbose_name="Pending archive uploaded at",
        null=True,
        blank=True,
        editable=False,
    )

    pending_track_names = models.TextField(
        verbose_name="Prepared stream track listing",
        blank=True,
        editable=False,
    )

    activated_at = models.DateTimeField(
        verbose_name="Current stream activated at",
        null=True,
        blank=True,
        editable=False,
    )

    class Meta:
        verbose_name = "Background Stream"
        verbose_name_plural = "Background Stream"

        constraints = [
            models.CheckConstraint(
                condition=models.Q(id=1),
                name="background_stream_singleton",
            ),
        ]

    def save(self, *args, **kwargs):
        self.pk = 1
        super().save(*args, **kwargs)

    def __str__(self):
        return "Background Stream"