"""Garbage collection of chunks no file or open upload references."""
import logging
import os
import time
from datetime import timedelta

from django.conf import settings
from django.db import connection, transaction
from django.utils import timezone

from . import store

logger = logging.getLogger(__name__)

BATCH = 500

_CANDIDATES_SQL = '''
SELECT c.hash FROM chunkstore.chunk c
WHERE c.last_ref_at < %s
  AND NOT EXISTS (SELECT 1 FROM catalog.file_chunk fc WHERE fc.chunk_id = c.hash)
  AND NOT EXISTS (SELECT 1 FROM catalog.upload_session_chunk uc WHERE uc.chunk_id = c.hash)
ORDER BY c.last_ref_at
LIMIT %s
FOR UPDATE OF c SKIP LOCKED
'''


def collect_garbage(grace_seconds=None, batch=BATCH):
    """Delete unreferenced chunks older than the grace period. Returns the
    number deleted.

    Rows are locked FOR UPDATE; an upload finishing at the same moment holds
    FOR SHARE on the chunks it references (or is blocked on our lock), so
    the two serialize. Bytes are removed while the row lock is still held,
    so a concurrent re-upload of the same chunk waits and then writes fresh
    bytes after we are done.
    """
    grace = settings.CHUNK_GC_GRACE_SECONDS if grace_seconds is None else grace_seconds
    cutoff = timezone.now() - timedelta(seconds=grace)
    total = 0
    while True:
        with transaction.atomic():
            with connection.cursor() as cursor:
                cursor.execute(_CANDIDATES_SQL, [cutoff, batch])
                hashes = [row[0] for row in cursor.fetchall()]
                if not hashes:
                    break
                for digest in hashes:
                    store.delete_chunk_file(digest)
                cursor.execute('DELETE FROM chunkstore.chunk WHERE hash = ANY(%s)', [hashes])
        total += len(hashes)
        if len(hashes) < batch:
            break
    if total:
        logger.info('Chunk GC removed %d chunks', total)
    return total


def sweep_orphan_files(min_age_seconds=3600):
    """Remove chunk files with no row (a crash between placing bytes and
    committing) and stale temp files. Returns the number removed."""
    removed = 0
    now = time.time()
    root = settings.CHUNK_ROOT
    if os.path.isdir(root):
        batch = []
        for dirpath, _, filenames in os.walk(root):
            for name in filenames:
                path = os.path.join(dirpath, name)
                try:
                    if now - os.path.getmtime(path) < min_age_seconds:
                        continue
                except FileNotFoundError:
                    continue
                batch.append((name, path))
                if len(batch) >= 1000:
                    removed += _remove_rowless(batch)
                    batch = []
        removed += _remove_rowless(batch)
    tmp = settings.UPLOAD_TMP
    if os.path.isdir(tmp):
        for name in os.listdir(tmp):
            path = os.path.join(tmp, name)
            try:
                if now - os.path.getmtime(path) >= min_age_seconds:
                    os.unlink(path)
                    removed += 1
            except FileNotFoundError:
                pass
    return removed


def _remove_rowless(batch):
    if not batch:
        return 0
    names = [name for name, _ in batch]
    with connection.cursor() as cursor:
        cursor.execute('SELECT hash FROM chunkstore.chunk WHERE hash = ANY(%s)', [names])
        known = {row[0] for row in cursor.fetchall()}
    removed = 0
    for name, path in batch:
        if name not in known:
            try:
                os.unlink(path)
                removed += 1
            except FileNotFoundError:
                pass
    return removed
