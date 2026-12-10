from django.core.management.base import BaseCommand, CommandError

from apps.background_streams.models import BackgroundStream
from apps.background_streams.services import process_background_stream


class Command(BaseCommand):
    help = "Prepare the uploaded background stream archive."

    def add_arguments(self, parser):
        parser.add_argument(
            "--lock-fd",
            type=int,
            default=None,
            help="Inherited processing lock file descriptor.",
        )

    def handle(self, *args, **options):
        try:
            stream = BackgroundStream.objects.get(pk=1)

        except BackgroundStream.DoesNotExist as exc:
            raise CommandError("No background stream record exists.") from exc

        if not stream.archive:
            raise CommandError("No ZIP archive has been uploaded.")

        self.stdout.write("Processing background stream...")

        try:
            result = process_background_stream(stream, lock_fd=options["lock_fd"])
        except Exception as exc:
            raise CommandError(f"Background stream processing failed: {exc}") from exc

        self.stdout.write(self.style.SUCCESS(f"Successfully prepared {result['track_count']} tracks."))