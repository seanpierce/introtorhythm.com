import logging

from django.http import JsonResponse
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET

from psutil import Error as PsutilError
from sysmon import get_metrics


logger = logging.getLogger(__name__)


@never_cache
@require_GET
def system_metrics(request):
    """
    Return a live system resource snapshot for administrators.
    """

    user = request.user

    if not (
        user.is_authenticated
        and user.is_active
        and user.is_staff
        and user.is_superuser
    ):
        return JsonResponse(
            {"error": "Permission denied."},
            status=403,
        )

    try:
        metrics = get_metrics(cpu_interval=0.25)

    except (OSError, RuntimeError, ValueError, PsutilError):
        logger.exception("Unable to collect system metrics.")

        return JsonResponse(
            {"error": "System metrics are unavailable."},
            status=503,
        )

    return JsonResponse({
        "timestamp": timezone.now().isoformat(),
        "cpu_usage": metrics["cpu_usage"],
        "ram_usage": metrics["ram_usage"],
        "disk_usage": metrics["disk_usage"],
        "uptime_seconds": metrics["uptime_seconds"],
    })