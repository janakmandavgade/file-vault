import os
from unittest import mock

from django.conf import settings

from chunkstore import store
from vault import dlcache
from vault.tests.base import TEST_CHUNK_SIZE as CS, VaultAPITestCase
from vault.tests.test_uploads import blob


class DownloadCacheTests(VaultAPITestCase):
    def setUp(self):
        super().setUp()
        self.alice = self.signup('alice')
        self.data = blob(5 * CS + 123, seed=7)
        self.file, _ = self.upload(self.alice, self.data, name='report.pdf')

    def test_first_download_assembles_and_caches(self):
        response, body = self.download(self.alice, self.file['id'])
        self.assertEqual(body, self.data)
        self.assertEqual(response['X-Vault-Cache'], 'miss')
        self.assertEqual(self.cache_files(), [self.file['content_hash']])
        uid = self.alice.me['id']
        self.assertTrue(dlcache.is_indexed(uid, self.file['id']))

    def test_second_download_is_a_cache_hit_without_touching_chunks(self):
        self.download(self.alice, self.file['id'])
        with mock.patch.object(store, 'open_chunk', side_effect=AssertionError('chunk read')) as opener:
            response, body = self.download(self.alice, self.file['id'])
        self.assertEqual(response['X-Vault-Cache'], 'hit')
        self.assertEqual(body, self.data)
        opener.assert_not_called()

    def test_cached_copy_is_encrypted_at_rest(self):
        self.download(self.alice, self.file['id'])
        path = dlcache.cache_path(self.file['content_hash'])
        with open(path, 'rb') as fh:
            raw = fh.read()
        self.assertNotIn(self.data[:200], raw)
        self.assertTrue(raw.startswith(b'AFV1'))

    def test_headers(self):
        response, _ = self.download(self.alice, self.file['id'])
        self.assertIn('attachment', response['Content-Disposition'])
        self.assertIn('report.pdf', response['Content-Disposition'])
        self.assertEqual(response['Content-Type'], 'application/pdf')
        self.assertEqual(response['Content-Security-Policy'], "default-src 'none'; sandbox")
        self.assertEqual(response['X-Content-Type-Options'], 'nosniff')

    def test_range_requests_on_cached_file(self):
        self.download(self.alice, self.file['id'])
        size = len(self.data)
        cases = [(0, 9), (CS - 5, CS + 5), (2 * 65536 - 1, 2 * 65536 + 1) if size > 2 * 65536 else (100, 200),
                 (size - 10, size - 1)]
        for start, end in cases:
            response, body = self.download(self.alice, self.file['id'], HTTP_RANGE=f'bytes={start}-{end}')
            self.assertEqual(response.status_code, 206)
            self.assertEqual(body, self.data[start:end + 1])
            self.assertEqual(response['Content-Range'], f'bytes {start}-{end}/{size}')
        response, body = self.download(self.alice, self.file['id'], HTTP_RANGE='bytes=-50')
        self.assertEqual(body, self.data[-50:])
        response, body = self.download(self.alice, self.file['id'], HTTP_RANGE=f'bytes={size - 5}-')
        self.assertEqual(body, self.data[-5:])
        response, _ = self.download(self.alice, self.file['id'], HTTP_RANGE=f'bytes={size}-')
        self.assertEqual(response.status_code, 416)

    def test_large_range_across_encryption_blocks(self):
        bob = self.signup('bob')
        data = blob(300_000, seed=11)
        file, _ = self.upload(bob, data, name='big.bin')
        self.download(bob, file['id'])
        response, body = self.download(bob, file['id'], HTTP_RANGE='bytes=65530-200000')
        self.assertEqual(response.status_code, 206)
        self.assertEqual(body, data[65530:200001])

    def test_identical_files_share_one_cache_entry(self):
        bob = self.signup('bob')
        bob_file, _ = self.upload(bob, self.data, name='copy.pdf')
        self.download(self.alice, self.file['id'])
        response, body = self.download(bob, bob_file['id'])
        self.assertEqual(response['X-Vault-Cache'], 'hit')
        self.assertEqual(body, self.data)
        self.assertEqual(len(self.cache_files()), 1)
        self.assertTrue(dlcache.is_indexed(bob.me['id'], bob_file['id']))

    def test_eviction_keeps_cache_under_budget(self):
        files = [self.upload(self.alice, blob(2 * CS, seed=100 + i), name=f'{i}.bin')[0] for i in range(4)]
        for f in files:
            self.download(self.alice, f['id'])
        self.assertEqual(len(self.cache_files()), 4)
        one_entry = os.path.getsize(dlcache.cache_path(files[0]['content_hash']))
        removed = dlcache.evict(max_bytes=2 * one_entry)
        self.assertEqual(removed, 2)
        self.assertEqual(sorted(self.cache_files()), sorted(f['content_hash'] for f in files[2:]))
        response, body = self.download(self.alice, files[0]['id'])  # rebuilt from chunks
        self.assertEqual(response['X-Vault-Cache'], 'miss')
        self.assertEqual(body, blob(2 * CS, seed=100))

    def test_rescan_rebuilds_lost_index(self):
        self.download(self.alice, self.file['id'])
        dlcache.client().flushdb()
        self.assertEqual(dlcache.rescan(), 1)
        self.assertEqual(dlcache.evict(max_bytes=0), 1)
        self.assertEqual(self.cache_files(), [])

    def test_delete_forgets_cache_key(self):
        self.download(self.alice, self.file['id'])
        self.alice.delete(f"/api/files/{self.file['id']}/")
        self.assertFalse(dlcache.is_indexed(self.alice.me['id'], self.file['id']))
        self.assertEqual(dlcache.drop_unreferenced(set()), 1)
        self.assertEqual(self.cache_files(), [])

    def test_lock_holder_caches_others_stream(self):
        token = dlcache.acquire_lock(self.file['content_hash'])
        self.assertIsNotNone(token)
        response, body = self.download(self.alice, self.file['id'])
        self.assertEqual(body, self.data)
        self.assertEqual(self.cache_files(), [])  # someone else is assembling
        dlcache.release_lock(self.file['content_hash'], token)
        self.download(self.alice, self.file['id'])
        self.assertEqual(len(self.cache_files()), 1)

    def test_abandoned_download_leaves_no_partial_cache(self):
        response = self.alice.get(f"/api/files/{self.file['id']}/download/")
        stream = iter(response.streaming_content)
        next(stream)
        # Client went away. (Keep Django's request_finished handler from
        # closing the test transaction's connection.)
        from django.db import connection
        with mock.patch.object(connection, 'close_if_unusable_or_obsolete'):
            response.close()
        self.assertEqual(self.cache_files(), [])
        self.assertEqual([n for n in os.listdir(settings.UPLOAD_TMP) if n.startswith('dl-')], [])
        self.assertIsNotNone(dlcache.acquire_lock(self.file['content_hash']))  # lock was released

    def test_missing_chunk_bytes_is_an_error(self):
        for name in self.chunk_files():
            store.delete_chunk_file(name)
        response = self.alice.get(f"/api/files/{self.file['id']}/download/")
        self.assertEqual(response.status_code, 500)
        self.assertEqual(response.json()['code'], 'content_integrity')

    def test_corrupt_cache_entry_falls_back_to_chunks(self):
        self.download(self.alice, self.file['id'])
        path = dlcache.cache_path(self.file['content_hash'])
        with open(path, 'r+b') as fh:
            fh.seek(0)
            fh.write(b'XXXX')
        response, body = self.download(self.alice, self.file['id'])
        self.assertEqual(body, self.data)
        self.assertEqual(response['X-Vault-Cache'], 'miss')
