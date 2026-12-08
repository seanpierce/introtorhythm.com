from rest_framework import status
from rest_framework.decorators import (
    api_view,
    authentication_classes,
    throttle_classes,
)
from rest_framework.response import Response
from rest_framework.throttling import AnonRateThrottle

from api.authentication import InternalAPIKeyAuthentication
from apps.schedule.services.ezstream_scheduler import (
    cleanup_old_pre_recorded_shows,
    run_pre_recorded_show_scheduler,
)


@api_view(["POST"])
@authentication_classes([InternalAPIKeyAuthentication])
@throttle_classes([AnonRateThrottle])
def initiate_show(request):
    """
    Initiates playback of the currently scheduled pre-recorded show.
    """
    result = run_pre_recorded_show_scheduler()

    return Response(result, status=status.HTTP_200_OK)


@api_view(["POST"])
@authentication_classes([InternalAPIKeyAuthentication])
@throttle_classes([AnonRateThrottle])
def cleanup_pre_recorded_shows(request):
    """
    Removes pre-recorded audio associated with shows older
    than seven days.
    """
    result = cleanup_old_pre_recorded_shows()

    return Response(result, status=status.HTTP_200_OK)