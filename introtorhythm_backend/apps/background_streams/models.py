from django.conf import settings
from django.core.files.storage import FileSystemStorage
from django.core.validators import FileExtensionValidator
from django.db import models


class BackgroundStream(models.Model):
    archive = models.FileField(
        storage=FileSystemStorage(location=settings.BACKGROUND_STREAM_ROOT),
        upload_to="temp/uploads/",
        validators=[FileExtensionValidator(["zip"])],
        max_length=500,
        blank=True,
    )

    uploaded_at = models.DateTimeField(
        null=True,
        editable=False,
    )

    track_names = models.TextField(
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