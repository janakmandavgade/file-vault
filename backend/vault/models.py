"""DB1: the user-facing catalog (schema `catalog`).

Every row belongs to one user. Views filter by owner, and Postgres row-level
security enforces the same rule for the runtime database role.
"""
import uuid

from django.conf import settings
from django.contrib.postgres.fields import ArrayField
from django.contrib.postgres.indexes import GinIndex
from django.db import models
from django.db.models import Q


class Folder(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='folders')
    parent = models.ForeignKey('self', null=True, blank=True, on_delete=models.CASCADE, related_name='children')
    name = models.CharField(max_length=255)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'catalog"."folder'
        constraints = [
            models.UniqueConstraint(fields=['owner', 'parent', 'name'], name='folder_unique_name'),
            models.UniqueConstraint(fields=['owner'], condition=Q(parent__isnull=True), name='folder_one_root'),
        ]

    @property
    def is_root(self):
        return self.parent_id is None


class File(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='files')
    folder = models.ForeignKey(Folder, on_delete=models.CASCADE, related_name='files')
    name = models.CharField(max_length=255)
    size = models.BigIntegerField()
    file_type = models.CharField(max_length=100)
    # SHA-256 over the concatenated chunk hashes: identifies the content.
    content_hash = models.CharField(max_length=64)
    chunk_size = models.IntegerField()
    chunk_count = models.IntegerField()
    uploaded_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'catalog"."file'
        ordering = ['-uploaded_at']
        constraints = [
            models.UniqueConstraint(fields=['owner', 'folder', 'name'], name='file_unique_name'),
        ]
        indexes = [
            models.Index(fields=['owner', 'uploaded_at'], name='file_owner_uploaded_idx'),
            models.Index(fields=['owner', 'size'], name='file_owner_size_idx'),
            models.Index(fields=['owner', 'file_type'], name='file_owner_type_idx'),
            GinIndex(fields=['name'], name='file_name_trgm_idx', opclasses=['gin_trgm_ops']),
        ]


class FileChunk(models.Model):
    """Reference from a user's file (DB1) to a stored chunk (DB2)."""
    id = models.BigAutoField(primary_key=True)
    file = models.ForeignKey(File, on_delete=models.CASCADE, related_name='chunks')
    index = models.IntegerField()
    chunk = models.ForeignKey('chunkstore.Chunk', on_delete=models.PROTECT, related_name='file_refs',
                              db_constraint=True)

    class Meta:
        db_table = 'catalog"."file_chunk'
        constraints = [models.UniqueConstraint(fields=['file', 'index'], name='file_chunk_unique_index')]
        indexes = [models.Index(fields=['chunk'], name='file_chunk_chunk_idx')]


class UploadSession(models.Model):
    OPEN, COMPLETE = 'open', 'complete'
    STATUS_CHOICES = [(OPEN, 'Open'), (COMPLETE, 'Complete')]

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='upload_sessions')
    folder = models.ForeignKey(Folder, on_delete=models.CASCADE, related_name='+')
    name = models.CharField(max_length=255)
    size = models.BigIntegerField()
    file_type = models.CharField(max_length=100)
    chunk_size = models.IntegerField()
    chunk_hashes = ArrayField(models.CharField(max_length=64))
    status = models.CharField(max_length=10, choices=STATUS_CHOICES, default=OPEN)
    file = models.ForeignKey(File, null=True, blank=True, on_delete=models.SET_NULL, related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)
    expires_at = models.DateTimeField()

    class Meta:
        db_table = 'catalog"."upload_session'
        indexes = [
            models.Index(fields=['owner', 'status'], name='upload_owner_status_idx'),
            models.Index(fields=['expires_at'], name='upload_expires_idx'),
        ]

    @property
    def chunk_count(self):
        return len(self.chunk_hashes)

    def chunk_length(self, index):
        start = index * self.chunk_size
        return min(self.chunk_size, self.size - start)


class UploadSessionChunk(models.Model):
    """A chunk received (or already owned) for one index of an open upload.
    Pins the chunk against GC until the upload completes or expires."""
    id = models.BigAutoField(primary_key=True)
    session = models.ForeignKey(UploadSession, on_delete=models.CASCADE, related_name='received')
    index = models.IntegerField()
    chunk = models.ForeignKey('chunkstore.Chunk', on_delete=models.PROTECT, related_name='upload_refs')

    class Meta:
        db_table = 'catalog"."upload_session_chunk'
        constraints = [models.UniqueConstraint(fields=['session', 'index'], name='upload_chunk_unique_index')]
        indexes = [models.Index(fields=['chunk'], name='upload_chunk_chunk_idx')]
