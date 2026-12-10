"""Single active session per user: the newest login wins."""
from importlib import import_module

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.cache import cache

CACHE_TTL = 3600


def _cache_key(user_id):
    return f'active_sess:{user_id}'


def _replaced_key(session_key):
    return f'replaced_sess:{session_key}'


def was_replaced(session_key):
    return bool(session_key) and cache.get(_replaced_key(session_key)) is not None


def forget_replaced(session_key):
    cache.delete(_replaced_key(session_key))


def active_session_key(user):
    key = cache.get(_cache_key(user.pk))
    if key is None:
        key = get_user_model().objects.filter(pk=user.pk).values_list('active_session_key', flat=True).first() or ''
        cache.set(_cache_key(user.pk), key, CACHE_TTL)
    return key


def claim_session(request, user):
    """Make request's session the user's only one; end the previous one."""
    store_cls = import_module(settings.SESSION_ENGINE).SessionStore
    new_key = request.session.session_key
    old_key = get_user_model().objects.filter(pk=user.pk).values_list('active_session_key', flat=True).first()
    if old_key and old_key != new_key:
        store_cls(session_key=old_key).delete()
        # Remember why that session is gone, so its next request can be told.
        cache.set(_replaced_key(old_key), 1, settings.SESSION_COOKIE_AGE)
    get_user_model().objects.filter(pk=user.pk).update(active_session_key=new_key)
    cache.set(_cache_key(user.pk), new_key, CACHE_TTL)


def release_session(user, session_key):
    """On logout: clear the claim if it is still ours."""
    get_user_model().objects.filter(pk=user.pk, active_session_key=session_key).update(active_session_key='')
    cache.delete(_cache_key(user.pk))
