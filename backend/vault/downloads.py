"""Streaming downloads, from the download cache when possible.

Cache hit: decrypt the one assembled file (Range requests supported).
Cache miss: stream the chunks in order; the request that wins the assembly
lock also writes them into a new cache entry as it goes.
"""
import logging
import os
import re

from django.http import HttpResponse, StreamingHttpResponse
from django.utils.http import content_disposition_header

from chunkstore import crypto, store

from . import dlcache
from .exceptions import ContentIntegrityError
from .models import FileChunk

logger = logging.getLogger(__name__)

STREAM_BLOCK = crypto.BLOCK_SIZE
RANGE_RE = re.compile(r'^bytes=(\d*)-(\d*)$')


def _headers(response, file):
    response['Content-Type'] = file.file_type or 'application/octet-stream'
    response['Content-Disposition'] = content_disposition_header(True, file.name)
    response['X-Content-Type-Options'] = 'nosniff'
    # Downloads share the app's origin: if a browser ever rendered one, it
    # gets no script, no requests, and a sandbox.
    response['Content-Security-Policy'] = "default-src 'none'; sandbox"
    response['Cache-Control'] = 'private, no-store'
    return response


def _parse_range(header, size):
    """(start, end) inclusive for a single satisfiable range, None if the
    header should be ignored, or 'invalid' for 416."""
    if not header or size == 0:
        return None
    m = RANGE_RE.match(header.strip())
    if not m:
        return None
    first, last = m.groups()
    if first == '' and last == '':
        return None
    if first == '':
        length = int(last)
        if length == 0:
            return 'invalid'
        return max(0, size - length), size - 1
    start = int(first)
    end = int(last) if last else size - 1
    if start >= size or end < start:
        return 'invalid'
    return start, min(end, size - 1)


def _read_limited(reader, remaining):
    try:
        while remaining > 0:
            data = reader.read(min(STREAM_BLOCK, remaining))
            if not data:
                break
            remaining -= len(data)
            yield data
    finally:
        reader.close()


def _serve_cached(request, file, path):
    rng = _parse_range(request.headers.get('Range'), file.size)
    if rng == 'invalid':
        response = HttpResponse(status=416)
        response['Content-Range'] = f'bytes */{file.size}'
        return response
    start, end = rng if rng else (0, file.size - 1)
    try:
        reader = crypto.DecryptingReader(open(path, 'rb'), offset=start if file.size else 0)
    except (OSError, crypto.DecryptionError):
        logger.exception('Unreadable cache entry %s; falling back to chunks', file.content_hash)
        try:
            os.unlink(path)
        except OSError:
            pass
        return None
    length = end - start + 1 if file.size else 0
    response = StreamingHttpResponse(_read_limited(reader, length), status=206 if rng else 200)
    response['Content-Length'] = str(length)
    response['Accept-Ranges'] = 'bytes'
    response['X-Vault-Cache'] = 'hit'
    if rng:
        response['Content-Range'] = f'bytes {start}-{end}/{file.size}'
    return _headers(response, file)


def _assemble(user_id, file, hashes, lock_token):
    """Yield the file's plaintext chunk by chunk; with the lock, also write a
    cache entry and register it once complete."""
    out = encryptor = tmp = None
    completed = False
    try:
        if lock_token:
            tmp = dlcache.tmp_path()
            out = open(tmp, 'wb')
            encryptor = crypto.StreamEncryptor(out)
        for digest in hashes:
            reader = store.open_chunk(digest)
            try:
                while True:
                    data = reader.read(STREAM_BLOCK)
                    if not data:
                        break
                    if encryptor:
                        encryptor.write(data)
                    yield data
            finally:
                reader.close()
        if encryptor:
            encryptor.finish()
            out.flush()
            os.fsync(out.fileno())
            out.close()
            out = None
            dlcache.register(user_id, file, tmp, encryptor.written)
            tmp = None
        completed = True
    finally:
        if out:
            out.close()
        if tmp:
            try:
                os.unlink(tmp)
            except FileNotFoundError:
                pass
        if lock_token:
            dlcache.release_lock(file.content_hash, lock_token)
        if not completed:
            logger.info('Download of %s ended early', file.pk)


def serve(request, file):
    path = dlcache.lookup(request.user.pk, file)
    if path:
        response = _serve_cached(request, file, path)
        if response is not None:
            return response

    hashes = list(FileChunk.objects.filter(file=file).order_by('index').values_list('chunk_id', flat=True))
    if len(hashes) != file.chunk_count:
        logger.error('File %s has %d chunk refs, expected %d', file.pk, len(hashes), file.chunk_count)
        raise ContentIntegrityError()
    missing = [h for h in set(hashes) if not os.path.exists(store.chunk_path(h))]
    if missing:
        logger.error('File %s is missing chunk bytes: %s', file.pk, missing[:5])
        raise ContentIntegrityError()

    token = dlcache.acquire_lock(file.content_hash)
    response = StreamingHttpResponse(_assemble(request.user.pk, file, hashes, token))
    response['Content-Length'] = str(file.size)
    response['X-Vault-Cache'] = 'miss'
    return _headers(response, file)
