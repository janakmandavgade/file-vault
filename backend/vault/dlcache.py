"""Download cache: assembled files, so a download doesn't stitch chunks.

Index (Redis):
    dl:u:{user_id}:{file_id}  -> content_hash     (per user and file, with TTL)
    dl:lru                    zset content_hash -> last access (epoch seconds)
    dl:sz                     hash content_hash -> bytes on disk
    dl:lock:{content_hash}    assembly lock, so one request builds each entry

Bytes (disk): DLCACHE_ROOT/<hash[:2]>/<content_hash>, encrypted like chunks.
Identical files of different users share one cached copy; the per-user key
records which (user, file) pairs have used it.
"""
import logging
import os
import time
import uuid
from functools import lru_cache

import redis
from django.conf import settings

logger = logging.getLogger(__name__)

LRU_KEY = 'dl:lru'
SIZE_KEY = 'dl:sz'
LOCK_TTL = 900


@lru_cache(maxsize=1)
def client():
    return redis.Redis.from_url(settings.REDIS_URL, socket_timeout=5, socket_connect_timeout=5)


def _user_key(user_id, file_id):
    return f'dl:u:{user_id}:{file_id}'


def cache_path(content_hash):
    return os.path.join(settings.DLCACHE_ROOT, content_hash[:2], content_hash)


def lookup(user_id, file):
    """Path of the cached copy of `file` for this user, or None."""
    path = cache_path(file.content_hash)
    if not os.path.exists(path):
        return None
    try:
        r = client()
        pipe = r.pipeline()
        pipe.set(_user_key(user_id, file.pk), file.content_hash, ex=settings.DLCACHE_KEY_TTL)
        pipe.zadd(LRU_KEY, {file.content_hash: time.time()})
        pipe.execute()
    except redis.RedisError:
        logger.warning('Redis unavailable; serving cache entry without touching the index')
    return path


def acquire_lock(content_hash):
    token = uuid.uuid4().hex
    try:
        if client().set(f'dl:lock:{content_hash}', token, nx=True, ex=LOCK_TTL):
            return token
    except redis.RedisError:
        logger.warning('Redis unavailable; not caching this download')
    return None


def release_lock(content_hash, token):
    try:
        r = client()
        key = f'dl:lock:{content_hash}'
        if r.get(key) == token.encode():
            r.delete(key)
    except redis.RedisError:
        pass


def tmp_path():
    os.makedirs(settings.UPLOAD_TMP, exist_ok=True)
    return os.path.join(settings.UPLOAD_TMP, f'dl-{uuid.uuid4().hex}')


def register(user_id, file, tmp, stored_size):
    """Move a fully written temp file into the cache and index it."""
    final = cache_path(file.content_hash)
    os.makedirs(os.path.dirname(final), exist_ok=True)
    os.replace(tmp, final)
    try:
        pipe = client().pipeline()
        pipe.set(_user_key(user_id, file.pk), file.content_hash, ex=settings.DLCACHE_KEY_TTL)
        pipe.zadd(LRU_KEY, {file.content_hash: time.time()})
        pipe.hset(SIZE_KEY, file.content_hash, stored_size)
        pipe.execute()
    except redis.RedisError:
        logger.warning('Redis unavailable; cache entry %s is unindexed until the next rescan', file.content_hash)


def forget(user_id, file_id):
    try:
        client().delete(_user_key(user_id, file_id))
    except redis.RedisError:
        pass


def is_indexed(user_id, file_id):
    return bool(client().exists(_user_key(user_id, file_id)))


def total_size():
    return sum(int(v) for v in client().hvals(SIZE_KEY))


def rescan():
    """Rebuild the LRU index from disk (after Redis lost its data)."""
    r = client()
    root = settings.DLCACHE_ROOT
    added = 0
    if not os.path.isdir(root):
        return 0
    for dirpath, _, filenames in os.walk(root):
        for name in filenames:
            path = os.path.join(dirpath, name)
            try:
                st = os.stat(path)
            except FileNotFoundError:
                continue
            pipe = r.pipeline()
            pipe.zadd(LRU_KEY, {name: st.st_mtime}, nx=True)
            pipe.hset(SIZE_KEY, name, st.st_size)
            pipe.execute()
            added += 1
    return added


def evict(max_bytes=None):
    """Delete least recently used entries until the cache fits. Returns the
    number of entries removed."""
    budget = settings.DLCACHE_MAX_BYTES if max_bytes is None else max_bytes
    r = client()
    if not r.exists(LRU_KEY):
        rescan()
    removed = 0
    total = total_size()
    while total > budget:
        oldest = r.zrange(LRU_KEY, 0, 0)
        if not oldest:
            break
        content_hash = oldest[0].decode()
        size = int(r.hget(SIZE_KEY, content_hash) or 0)
        try:
            os.unlink(cache_path(content_hash))
        except FileNotFoundError:
            pass
        pipe = r.pipeline()
        pipe.zrem(LRU_KEY, content_hash)
        pipe.hdel(SIZE_KEY, content_hash)
        pipe.execute()
        total -= size
        removed += 1
    return removed


def drop_unreferenced(known_hashes):
    """Remove cache entries whose content no file has any more."""
    r = client()
    removed = 0
    for raw in r.zrange(LRU_KEY, 0, -1):
        content_hash = raw.decode()
        if content_hash not in known_hashes:
            try:
                os.unlink(cache_path(content_hash))
            except FileNotFoundError:
                pass
            r.zrem(LRU_KEY, content_hash)
            r.hdel(SIZE_KEY, content_hash)
            removed += 1
    return removed
