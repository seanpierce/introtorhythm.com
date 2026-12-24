import secrets

from django.conf import settings
from rest_framework.authentication import BaseAuthentication
from rest_framework.exceptions import AuthenticationFailed


class InternalService:
    """
    Lightweight authenticated principal representing an internal service.
    """

    is_authenticated = True


class InternalAPIKeyAuthentication(BaseAuthentication):
    """
    Authenticates internal requests using the X-API-Key header.
    """

    def authenticate(self, request):
        api_key = request.headers.get("X-API-Key") or ""
        expected_key = getattr(settings, "INTERNAL_API_KEY", "") or ""

        if not api_key or not expected_key:
            raise AuthenticationFailed("Invalid API key.")

        if not secrets.compare_digest(
            api_key.encode("utf-8"),
            expected_key.encode("utf-8"),
        ):
            raise AuthenticationFailed("Invalid API key.")

        return (InternalService(), None)
