from django.conf import settings
from django.contrib.auth import logout
from django.http import JsonResponse

from .sessions import active_session_key, forget_replaced, was_replaced

REPLACED = {'detail': 'You signed in on another device, so this session ended.', 'code': 'session_replaced'}


class SingleSessionMiddleware:
    """Only the user's newest login may act ("newest login wins").

    A login deletes the user's previous session. Requests still carrying
    that session's cookie, or any other session that isn't the user's
    current one, get 401 with code `session_replaced` so the SPA can say
    why the user was signed out.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        user = getattr(request, 'user', None)
        is_api = request.path.startswith('/api/')
        if user is not None and user.is_authenticated:
            current = request.session.session_key
            if current and active_session_key(user) != current:
                logout(request)
                if is_api:
                    return JsonResponse(REPLACED, status=401)
        elif is_api:
            cookie = request.COOKIES.get(settings.SESSION_COOKIE_NAME)
            if cookie and was_replaced(cookie):
                forget_replaced(cookie)
                response = JsonResponse(REPLACED, status=401)
                response.delete_cookie(settings.SESSION_COOKIE_NAME)
                return response
        return self.get_response(request)
