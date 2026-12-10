"""Chunk bytes on disk: CHUNK_ROOT/ab/cd/<sha256>, encrypted (crypto.py).

Write path (see `ingest` and `commit`):
  1. Stream the request body into a temp file under UPLOAD_TMP, hashing the
     plaintext and encrypting it in the same pass.
  2. Refuse it if the hash isn't the one the client promised.
  3. Upsert the chunk row. If the row is new, move the temp file into place
     before the transaction commits, so a committed row always has bytes.
     If the row already existed (any user uploaded it), the temp file is
     thrown away: the duplicate is never stored.
"""
import hashlib
import logging
import os
import tempfile

from django.conf import settings
from django.db import connection

from . import crypto

logger = logging.getLogger(__name__)

READ_SIZE = 64 * 1024


class ChunkHashMismatch(Exception):
    pass


class ChunkTruncated(Exception):
    pass


def chunk_path(digest):
    return os.path.join(settings.CHUNK_ROOT, digest[:2], digest[2:4], digest)


def ensure_dirs():
    for path in (settings.CHUNK_ROOT, settings.DLCACHE_ROOT, settings.UPLOAD_TMP):
        os.makedirs(path, exist_ok=True)


class IngestedChunk:
    def __init__(self, digest, size, tmp_path, stored_size):
        self.hash = digest
        self.size = size
        self.tmp_path = tmp_path
        self.stored_size = stored_size

    def discard(self):
        if self.tmp_path:
            try:
                os.unlink(self.tmp_path)
            except FileNotFoundError:
                pass
            self.tmp_path = None


def ingest(stream, length, expected_hash):
    """Read exactly `length` bytes from `stream` into an encrypted temp file.

    Raises ChunkTruncated if the stream ends early and ChunkHashMismatch if
    the plaintext's SHA-256 differs from `expected_hash`.
    """
    ensure_dirs()
    fd, tmp_path = tempfile.mkstemp(prefix='chunk-', dir=settings.UPLOAD_TMP)
    digest = hashlib.sha256()
    try:
        with os.fdopen(fd, 'wb') as out:
            encryptor = crypto.StreamEncryptor(out)
            remaining = length
            while remaining > 0:
                data = stream.read(min(READ_SIZE, remaining))
                if not data:
                    raise ChunkTruncated(f'expected {length} bytes, got {length - remaining}')
                digest.update(data)
                encryptor.write(data)
                remaining -= len(data)
            encryptor.finish()
            stored = encryptor.written
        actual = digest.hexdigest()
        if actual != expected_hash:
            raise ChunkHashMismatch(actual)
        return IngestedChunk(actual, length, tmp_path, stored)
    except BaseException:
        try:
            os.unlink(tmp_path)
        except FileNotFoundError:
            pass
        raise


def commit(ingested):
    """Upsert the chunk row and place its bytes. Must run inside a transaction.

    Returns True if this call stored new bytes, False if they were a duplicate.
    """
    with connection.cursor() as cursor:
        cursor.execute(
            'INSERT INTO chunkstore.chunk (hash, size, stored_size, created_at, last_ref_at) '
            'VALUES (%s, %s, %s, now(), now()) '
            'ON CONFLICT (hash) DO UPDATE SET last_ref_at = now() '
            'RETURNING (xmax = 0)',
            [ingested.hash, ingested.size, ingested.stored_size],
        )
        inserted = cursor.fetchone()[0]
    final = chunk_path(ingested.hash)
    if inserted or not os.path.exists(final):
        # New chunk, or a known chunk whose file went missing (self-heal).
        os.makedirs(os.path.dirname(final), exist_ok=True)
        os.replace(ingested.tmp_path, final)
        ingested.tmp_path = None
        if not inserted:
            logger.warning('Restored missing bytes for chunk %s', ingested.hash)
        return True
    ingested.discard()
    return False


def lock_existing_for_share(hashes):
    """Lock the given chunk rows against GC until the transaction ends and
    return the subset that exists."""
    hashes = sorted(set(hashes))
    if not hashes:
        return set()
    with connection.cursor() as cursor:
        cursor.execute(
            'SELECT hash FROM chunkstore.chunk WHERE hash = ANY(%s) ORDER BY hash FOR SHARE',
            [hashes],
        )
        return {row[0] for row in cursor.fetchall()}


def open_chunk(digest):
    """Plaintext reader over a stored chunk."""
    return crypto.DecryptingReader(open(chunk_path(digest), 'rb'))


def delete_chunk_file(digest):
    try:
        os.unlink(chunk_path(digest))
    except FileNotFoundError:
        pass
