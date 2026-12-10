"""Resumable, chunk-deduplicated uploads.

1. POST   /api/uploads/                    manifest -> session + missing indexes
2. PUT    /api/uploads/{id}/chunks/{i}/    raw bytes of chunk i (any order, retryable)
3. GET    /api/uploads/{id}/               status + missing indexes (resume point)
4. POST   /api/uploads/{id}/complete/      creates the file from the chunks
5. DELETE /api/uploads/{id}/               abort

A chunk counts as already present only if *this user* holds it (in a file
or an open upload). Chunks held only by other users are still uploaded, so
the API never reveals what other users store and nobody can claim content
by hash alone; the server then keeps a single copy of the bytes anyway.
"""
import hashlib
import math
from datetime import timedelta

from django.conf import settings
from django.db import IntegrityError, transaction
from django.utils import timezone

from chunkstore import store

from . import services
from .exceptions import Conflict, Gone, QuotaExceeded
from .models import File, FileChunk, UploadSession, UploadSessionChunk


def manifest_hash(chunk_hashes):
    return hashlib.sha256(''.join(chunk_hashes).encode()).hexdigest()


def expected_chunk_count(size, chunk_size):
    return math.ceil(size / chunk_size) if size else 0


def reserved_bytes(user):
    """Bytes promised to the user's other open uploads."""
    from django.db.models import Sum
    return (UploadSession.objects.filter(owner=user, status=UploadSession.OPEN, expires_at__gt=timezone.now())
            .aggregate(total=Sum('size'))['total'] or 0)


def _owned_hashes(user, hashes):
    hashes = set(hashes)
    in_files = set(FileChunk.objects.filter(file__owner=user, chunk_id__in=hashes)
                   .values_list('chunk_id', flat=True))
    in_uploads = set(UploadSessionChunk.objects.filter(session__owner=user, chunk_id__in=hashes)
                     .values_list('chunk_id', flat=True))
    return in_files | in_uploads


def create_session(user, folder, name, size, file_type, chunk_hashes):
    services.check_disk_capacity(0)
    user.refresh_from_db(fields=['used_bytes', 'quota_bytes'])
    if user.used_bytes + reserved_bytes(user) + size > user.quota_bytes:
        raise QuotaExceeded()
    with transaction.atomic():
        session = UploadSession.objects.create(
            owner=user, folder=folder, name=name, size=size, file_type=file_type,
            chunk_size=settings.CHUNK_SIZE, chunk_hashes=chunk_hashes,
            expires_at=timezone.now() + timedelta(seconds=settings.UPLOAD_SESSION_TTL),
        )
        owned = _owned_hashes(user, chunk_hashes)
        if owned:
            # Lock against GC, then pin every index whose chunk the user has.
            present = store.lock_existing_for_share(owned)
            UploadSessionChunk.objects.bulk_create([
                UploadSessionChunk(session=session, index=i, chunk_id=h)
                for i, h in enumerate(chunk_hashes) if h in present
            ])
    return session


def missing_indexes(session):
    received = set(session.received.values_list('index', flat=True))
    return [i for i in range(session.chunk_count) if i not in received]


def get_open_session(user, session_id, lock=False):
    qs = UploadSession.objects.filter(pk=session_id, owner=user)
    if lock:
        qs = qs.select_for_update()
    session = qs.first()
    if session is None:
        return None
    if session.status != UploadSession.OPEN:
        raise Conflict('This upload is already complete.')
    if session.expires_at <= timezone.now():
        raise Gone()
    return session


def receive_chunk(session, index, stream):
    """Store chunk `index` from `stream` (exactly its expected length)."""
    expected_hash = session.chunk_hashes[index]
    length = session.chunk_length(index)
    if not session.received.filter(index=index).exists():
        services.check_disk_capacity(length)
        ingested = store.ingest(stream, length, expected_hash)
        try:
            with transaction.atomic():
                store.commit(ingested)
                indexes = [i for i, h in enumerate(session.chunk_hashes) if h == expected_hash]
                UploadSessionChunk.objects.bulk_create(
                    [UploadSessionChunk(session=session, index=i, chunk_id=expected_hash) for i in indexes],
                    ignore_conflicts=True,
                )
        finally:
            ingested.discard()
    return missing_indexes(session)


def complete_session(user, session_id):
    """Turn a fully received upload into a file. Returns (file, None) or
    (None, missing_indexes)."""
    with transaction.atomic():
        session = UploadSession.objects.select_for_update().filter(pk=session_id, owner=user).first()
        if session is None:
            return None, None
        if session.status == UploadSession.COMPLETE and session.file_id:
            # A retried complete (the first response was lost): same answer.
            return File.objects.get(pk=session.file_id), None
        session = get_open_session(user, session_id)
        pins = dict(session.received.values_list('index', 'chunk_id'))
        missing = [i for i in range(session.chunk_count) if i not in pins]
        if missing:
            return None, missing
        # Hold the chunks against GC while the references are created.
        present = store.lock_existing_for_share(pins.values())
        if len(present) != len(set(pins.values())):
            gone = {h for h in pins.values() if h not in present}
            session.received.filter(chunk_id__in=gone).delete()
            return None, [i for i, h in enumerate(session.chunk_hashes) if h in gone]

        if not services.charge_quota(user, session.size):
            raise QuotaExceeded()

        base_name = session.name
        for attempt in range(20):
            name = services.free_name(user, session.folder, base_name)
            try:
                with transaction.atomic():
                    file = File.objects.create(
                        owner=user, folder=session.folder, name=name, size=session.size,
                        file_type=session.file_type, content_hash=manifest_hash(session.chunk_hashes),
                        chunk_size=session.chunk_size, chunk_count=session.chunk_count,
                    )
                break
            except IntegrityError:
                continue  # a concurrent upload took the name; pick the next one
        else:
            raise Conflict('Could not find a free name for this file.')

        FileChunk.objects.bulk_create([
            FileChunk(file=file, index=i, chunk_id=h) for i, h in enumerate(session.chunk_hashes)
        ], batch_size=1000)
        session.status = UploadSession.COMPLETE
        session.file = file
        session.save(update_fields=['status', 'file'])
        session.received.all().delete()
    return file, None


def abort_session(user, session_id):
    deleted, _ = UploadSession.objects.filter(pk=session_id, owner=user, status=UploadSession.OPEN).delete()
    return bool(deleted)


def expire_sessions():
    """Delete expired open sessions and old completed ones. Their chunk pins
    go with them; GC later removes chunks nothing references."""
    now = timezone.now()
    _, per_model = UploadSession.objects.filter(expires_at__lte=now).delete()
    return per_model.get(UploadSession._meta.label, 0)
