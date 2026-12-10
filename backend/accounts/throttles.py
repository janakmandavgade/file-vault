"""Throttles backed by the Redis cache. Rates come from
settings.VAULT_THROTTLE_RATES on every request, so they can be overridden."""
from django.conf import settings
from rest_framework.throttling import SimpleRateThrottle


class _SettingsRateThrottle(SimpleRateThrottle):
    def get_rate(self):
        return settings.VAULT_THROTTLE_RATES[self.scope]

    def __init__(self):
        # SimpleRateThrottle reads the rate in __init__; re-read per request.
        self.rate = self.get_rate()
        self.num_requests, self.duration = self.parse_rate(self.rate)


class LoginIPThrottle(_SettingsRateThrottle):
    scope = 'login_ip'

    def get_cache_key(self, request, view):
        return self.cache_format % {'scope': self.scope, 'ident': self.get_ident(request)}


class LoginUsernameThrottle(_SettingsRateThrottle):
    scope = 'login_user'

    def get_cache_key(self, request, view):
        username = str(request.data.get('username', '')).strip().lower()[:150]
        if not username:
            return None
        return self.cache_format % {'scope': self.scope, 'ident': username}


class SignupIPThrottle(_SettingsRateThrottle):
    scope = 'signup_ip'

    def get_cache_key(self, request, view):
        return self.cache_format % {'scope': self.scope, 'ident': self.get_ident(request)}


class ChunkUploadThrottle(_SettingsRateThrottle):
    scope = 'chunk_upload'

    def get_cache_key(self, request, view):
        if not request.user.is_authenticated:
            return None
        return self.cache_format % {'scope': self.scope, 'ident': request.user.pk}


class UserDefaultThrottle(_SettingsRateThrottle):
    scope = 'user'

    def get_cache_key(self, request, view):
        if request.user and request.user.is_authenticated:
            ident = f'u{request.user.pk}'
        else:
            ident = f'ip{self.get_ident(request)}'
        return self.cache_format % {'scope': self.scope, 'ident': ident}
