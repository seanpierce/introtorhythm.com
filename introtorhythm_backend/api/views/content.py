from datetime import datetime
import pytz

from django.views.decorators.cache import cache_page
from rest_framework.decorators import api_view, throttle_classes
from rest_framework.response import Response
from rest_framework.throttling import AnonRateThrottle

from apps.content.models import MarqueeText, About, Connections
from apps.content.serializers import MarqueeTextSerializer, AboutSerializer, ConnectionsSerializer
from apps.schedule.models import Show

PACIFIC = pytz.timezone("America/Los_Angeles")

@api_view(["GET"])
@throttle_classes([AnonRateThrottle])
@cache_page(60)
def get_content(request):
    """
    API endpoint to retrieve core website content.

    Returns:
    - `marqueeText`: string combining active MarqueeText, current show, and upcoming shows (times in Pacific Time, PST/PDT).
    - `about`: Content for the about/info section of the website.

    Example marquee string:
    "`marquee text` | Now Playing: `current show title` | Coming Up: `show 1 time` at 02:00 PM PDT, `show 2 time` at 05:00 PM PDT"
    """
    now = datetime.now()

    # Fetch shows
    shows = (
        Show.objects
        .filter(end_date_time__gt=now, active=True)
        .order_by("start_date_time")
    )

    # Determine current and upcoming shows
    current_show = (
        shows
        .filter(start_date_time__lte=now, end_date_time__gte=now)
        .first()
    )
    
    coming_up = shows.exclude(id=current_show.id) if current_show else shows

    # Fetch other content
    marquee_text_obj = MarqueeText.objects.filter(active=True).first()
    about_text = About.objects.first()
    connections_obj = Connections.objects.first()

    marquee_data = (
        MarqueeTextSerializer(marquee_text_obj).data
        if marquee_text_obj
        else None
    )

    about_data = (
        AboutSerializer(about_text).data
        if about_text
        else None
    )
    
    connections_data = (
        ConnectionsSerializer(connections_obj).data
        if connections_obj
        else None
    ) or {}

    # Build marquee text string
    marquee_content = build_marquee_content(
        marquee_data,
        current_show,
        coming_up,
    )

    return Response({
        "marqueeText": marquee_content,
        "about": about_data,
        "streamUrl": connections_data.get("connection_url") or None,
        "callInNumber": connections_data.get("call_in_number") or None,
        "contactEmail": connections_data.get("contact_email") or None,
    })


def build_marquee_content(marquee_data, current_show, other_shows):
    """
    Builds a single string combining marquee text, current show, and upcoming shows,
    with Pacific Time (PST/PDT) shown for each show.
    """
    tz_name = datetime.now(pytz.timezone("America/Los_Angeles")).strftime('%Z')
    parts = []

    # Base marquee text
    if marquee_data and "content" in marquee_data:
        parts.append(marquee_data["content"])

    # Add current show
    if current_show:
        parts.append(f"Now Playing: {current_show.title}")

    # Add upcoming shows
    if other_shows:
        upcoming_parts = []
        for show in other_shows:
            if show.start_date_time:
                # Convert to Pacific Time and format
                formatted_time = show.start_date_time.astimezone(PACIFIC).strftime("%I:%M %p")
            else:
                formatted_time = "Unknown Time"
            upcoming_parts.append(f"{show.title} at {formatted_time} {tz_name}")
        parts.append(f"Coming Up: {', '.join(upcoming_parts)}")

    return f"{' | '.join(parts)} | "

