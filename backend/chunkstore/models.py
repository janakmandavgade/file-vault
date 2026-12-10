"""DB2: the global, content-addressed chunk index (schema `chunkstore`).

One row per distinct chunk of plaintext, keyed by its SHA-256. The bytes live
on disk under CHUNK_ROOT (see store.py), encrypted. There is no reference
counter: references are rows in catalog.file_chunk and
catalog.upload_session_chunk, so popular chunks never become a hot row.
"""
from django.db import models


class Chunk(models.Model):
    hash = models.CharField(max_length=64, primary_key=True)
    size = models.IntegerField()          # plaintext bytes
    stored_size = models.IntegerField()   # bytes on disk (ciphertext)
    created_at = models.DateTimeField(auto_now_add=True)
    # Bumped whenever an upload references the chunk; GC waits a grace period
    # after this before deleting an unreferenced chunk.
    last_ref_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        db_table = 'chunkstore"."chunk'

    def __str__(self):
        return self.hash
