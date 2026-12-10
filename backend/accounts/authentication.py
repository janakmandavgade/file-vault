from rest_framework.authentication import SessionAuthentication


class VaultSessionAuthentication(SessionAuthentication):
    """Session auth that answers unauthenticated requests with 401 (not 403),
    so the SPA can tell "log in" apart from "not allowed"."""

    def authenticate_header(self, request):
        return 'Session'
