from django.db import connection

# CSP for the SPA. 'wasm-unsafe-eval' lets hash-wasm compile its SHA-256
# WebAssembly; nothing else is relaxed.
SPA_CSP = ("default-src 'self'; script-src 'self' 'wasm-unsafe-eval'; style-src 'self'; "
           "img-src 'self' data:; font-src 'self'; connect-src 'self'; worker-src 'self' blob:; "
           "object-src 'none'; base-uri 'self'; form-action 'self'; frame-ancestors 'none'")


class SecurityHeadersMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        if 'Content-Security-Policy' not in response:
            response['Content-Security-Policy'] = SPA_CSP
        response.setdefault('X-Content-Type-Options', 'nosniff')
        response.setdefault('Referrer-Policy', 'same-origin')
        response.setdefault('Cross-Origin-Opener-Policy', 'same-origin')
        response.setdefault('X-Frame-Options', 'DENY')
        return response


class RLSContextMiddleware:
    """Tell Postgres which user this request acts for (row-level security).

    Set on every API request, including anonymous ones (-1), so a pooled
    connection never carries the previous request's user.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if request.path.startswith('/api/') and connection.vendor == 'postgresql':
            user = getattr(request, 'user', None)
            uid = user.pk if user is not None and user.is_authenticated else -1
            set_rls_user(uid)
        return self.get_response(request)


def set_rls_user(uid):
    with connection.cursor() as cursor:
        cursor.execute("SELECT set_config('app.user_id', %s, false)", [str(uid)])
