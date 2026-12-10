import io
import os
from datetime import timedelta

from django.conf import settings
from django.db import connection
from django.utils import timezone

from chunkstore import crypto, gc, store
from chunkstore.models import Chunk
from vault.models import UploadSession
from vault.tests.base import StorageMixin, VaultAPITestCase, sha
from django.test import TestCase


def encrypt(data, piece=7000):
    out = io.BytesIO()
    enc = crypto.StreamEncryptor(out)
    for i in range(0, len(data), piece):
        enc.write(data[i:i + piece])
    enc.finish()
    out.seek(0)
    return out


class CryptoTests(TestCase):
    def test_round_trip_various_sizes(self):
        B = crypto.BLOCK_SIZE
        for size in [0, 1, B - 1, B, B + 1, 3 * B, 3 * B + 5]:
            data = os.urandom(size)
            out = encrypt(data)
            self.assertEqual(len(out.getvalue()), crypto.encrypted_size(size))
            self.assertEqual(crypto.DecryptingReader(out).read(), data, size)

    def test_offset_reads(self):
        data = os.urandom(5 * crypto.BLOCK_SIZE + 77)
        for offset in [0, 1, crypto.BLOCK_SIZE, crypto.BLOCK_SIZE + 3, len(data) - 1]:
            out = encrypt(data)
            self.assertEqual(crypto.DecryptingReader(out, offset=offset).read(), data[offset:])

    def test_tamper_detected(self):
        data = os.urandom(3 * crypto.BLOCK_SIZE)
        raw = bytearray(encrypt(data).getvalue())
        for position in [crypto.HEADER_SIZE + 5, len(raw) - 3]:
            bad = bytearray(raw)
            bad[position] ^= 1
            with self.assertRaises(crypto.DecryptionError):
                crypto.DecryptingReader(io.BytesIO(bytes(bad))).read()

    def test_truncation_and_append_detected(self):
        raw = encrypt(os.urandom(2 * crypto.BLOCK_SIZE + 10)).getvalue()
        block = crypto.BLOCK_SIZE + crypto.TAG_SIZE
        with self.assertRaises(crypto.DecryptionError):
            crypto.DecryptingReader(io.BytesIO(raw[:crypto.HEADER_SIZE + block])).read()
        with self.assertRaises(crypto.DecryptionError):
            crypto.DecryptingReader(io.BytesIO(raw + raw[crypto.HEADER_SIZE:crypto.HEADER_SIZE + block])).read()

    def test_key_rotation(self):
        from django.test import override_settings
        import base64
        old, new = base64.b64encode(os.urandom(32)).decode(), base64.b64encode(os.urandom(32)).decode()
        with override_settings(FILE_ENCRYPTION_KEY=old):
            raw = encrypt(b'secret').getvalue()
        with override_settings(FILE_ENCRYPTION_KEY=new, FILE_ENCRYPTION_OLD_KEYS=[old]):
            self.assertEqual(crypto.DecryptingReader(io.BytesIO(raw)).read(), b'secret')
        with override_settings(FILE_ENCRYPTION_KEY=new, FILE_ENCRYPTION_OLD_KEYS=[]):
            with self.assertRaises(crypto.DecryptionError):
                crypto.DecryptingReader(io.BytesIO(raw))


class StoreTests(StorageMixin, TestCase):
    def test_ingest_and_commit_new_then_duplicate(self):
        data = os.urandom(5000)
        first = store.ingest(io.BytesIO(data), len(data), sha(data))
        self.assertTrue(store.commit(first))
        second = store.ingest(io.BytesIO(data), len(data), sha(data))
        self.assertFalse(store.commit(second))
        self.assertEqual(os.listdir(settings.UPLOAD_TMP), [])
        self.assertEqual(Chunk.objects.count(), 1)
        reader = store.open_chunk(sha(data))
        self.assertEqual(reader.read(), data)
        reader.close()
        with open(store.chunk_path(sha(data)), 'rb') as fh:
            self.assertNotIn(data[:100], fh.read())

    def test_truncated_stream(self):
        with self.assertRaises(store.ChunkTruncated):
            store.ingest(io.BytesIO(b'abc'), 10, sha(b'abc'))
        self.assertEqual(os.listdir(settings.UPLOAD_TMP), [])

    def test_missing_bytes_self_heal(self):
        data = b'heal me'
        store.commit(store.ingest(io.BytesIO(data), len(data), sha(data)))
        store.delete_chunk_file(sha(data))
        self.assertTrue(store.commit(store.ingest(io.BytesIO(data), len(data), sha(data))))
        self.assertTrue(os.path.exists(store.chunk_path(sha(data))))


class GarbageCollectionTests(VaultAPITestCase):
    def setUp(self):
        super().setUp()
        self.alice = self.signup('alice')

    def age_chunks(self):
        with self.as_owner():
            Chunk.objects.update(last_ref_at=timezone.now() - timedelta(hours=2))

    def gc(self, **kw):
        with self.as_owner():
            return gc.collect_garbage(**kw)

    def test_gc_removes_only_unreferenced_chunks(self):
        keep, _ = self.upload(self.alice, b'k' * 3000, name='keep')
        drop, _ = self.upload(self.alice, b'd' * 3000, name='drop')
        self.alice.delete(f"/api/files/{drop['id']}/")
        self.age_chunks()
        self.assertEqual(self.gc(), 2)  # 'ddd' chunks: 1024-byte x2 identical + 952 tail -> 2 distinct
        with self.as_owner():
            self.assertEqual(Chunk.objects.count(), 2)
        self.assertEqual(len(self.chunk_files()), 2)
        _, body = self.download(self.alice, keep['id'])
        self.assertEqual(body, b'k' * 3000)

    def test_gc_respects_grace_period(self):
        drop, _ = self.upload(self.alice, b'x' * 10, name='x')
        self.alice.delete(f"/api/files/{drop['id']}/")
        self.assertEqual(self.gc(), 0)
        self.assertEqual(self.gc(grace_seconds=0), 1)

    def test_shared_chunk_survives_one_owner_deleting(self):
        data = b'shared!' * 500
        a, _ = self.upload(self.alice, data, name='a')
        bob = self.signup('bob')
        b, _ = self.upload(bob, data, name='b')
        self.alice.delete(f"/api/files/{a['id']}/")
        self.age_chunks()
        self.assertEqual(self.gc(), 0)
        _, body = self.download(bob, b['id'])
        self.assertEqual(body, data)

    def test_open_upload_pins_chunks(self):
        data = b'p' * 1024
        session = self.start_upload(self.alice, data).json()
        self.put_chunk(self.alice, session['id'], 0, data)
        self.age_chunks()
        self.assertEqual(self.gc(), 0)
        with self.as_owner():
            UploadSession.objects.all().delete()
        self.assertEqual(self.gc(), 1)

    def test_reupload_after_gc_restores_bytes(self):
        data = b'again' * 300
        f, _ = self.upload(self.alice, data, name='a')
        self.alice.delete(f"/api/files/{f['id']}/")
        self.age_chunks()
        self.gc()
        f2, sent = self.upload(self.alice, data, name='a')
        self.assertTrue(sent)
        _, body = self.download(self.alice, f2['id'])
        self.assertEqual(body, data)

    def test_orphan_file_sweep(self):
        os.makedirs(os.path.join(settings.CHUNK_ROOT, 'ab', 'cd'), exist_ok=True)
        orphan = os.path.join(settings.CHUNK_ROOT, 'ab', 'cd', 'abcd' + '0' * 60)
        with open(orphan, 'wb') as fh:
            fh.write(b'junk')
        old = timezone.now().timestamp() - 7200
        os.utime(orphan, (old, old))
        kept, _ = self.upload(self.alice, b'real', name='r')
        with self.as_owner():
            for path in [os.path.join(d, n) for d, _, ns in os.walk(settings.CHUNK_ROOT) for n in ns]:
                os.utime(path, (old, old))
            self.assertEqual(gc.sweep_orphan_files(), 1)
        self.assertFalse(os.path.exists(orphan))
        _, body = self.download(self.alice, kept['id'])
        self.assertEqual(body, b'real')
