from django.core.management.base import BaseCommand, CommandError

from apps.background_streams.models import BackgroundStream
from apps.background_streams.activation import activate_background_stream


class Command(BaseCommand):
    help = "Activate the prepared background stream."

    def add_arguments(self, parser):
        parser.add_argument(
            "--lock-fd",
            type=int,
            default=None,
        )

    def handle(self, *args, **options):
        try:
            stream = BackgroundStream.objects.get(pk=1)

            result = activate_background_stream(
                stream,
                lock_fd=options["lock_fd"],
            )

        except Exception as exception:
            raise CommandError(str(exception)) from exception

        self.stdout.write(
            self.style.SUCCESS(
                f"Background stream activated successfully. "
                f"PID: {result['pid']}, "
                f"Tracks: {result['track_count']}"
            )
        )