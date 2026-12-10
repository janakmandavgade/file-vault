import os
from datetime import timedelta

from django.conf import settings
from django.test import override_settings
from django.utils import timezone

from chunkstore.models import Chunk
from vault.models import File, FileChunk, UploadSession, UploadSessionChunk
from vault.tests.base import TEST_CHUNK_SIZE as CS, VaultAPITestCase, sha, split


def blob(n, seed=0):
    """Deterministic, chunk-distinct bytes."""
    out = bytearray()
    i = 0
    while len(out) < n:
        out += sha(f'{seed}:{i}'.encode()).encode()
        i += 1
    return bytes(out[:n])


class UploadProtocolTests(VaultAPITestCase):
    def setUp(self):
        super().setUp()
        self.alice = self.signup('alice')

    def test_round_trip_sizes(self):
        for size in [0, 1, CS - 1, CS, CS + 1, 3 * CS, 3 * CS + 7]:
            data = blob(size, seed=size)
            file, sent = self.upload(self.alice, data, name=f'f{size}.bin')
            self.assertEqual(file['size'], size)
            # Tiny tail chunks may repeat an earlier file's chunk: then
            # same-user dedup skips them.
            self.assertLessEqual(len(sent), len(split(data)))
            response, body = self.download(self.alice, file['id'])
            self.assertEqual(response.status_code, 200)
            self.assertEqual(body, data, size)
            self.assertEqual(int(response['Content-Length']), size)

    def test_missing_lists_every_chunk_for_new_content(self):
        data = blob(3 * CS)
        session = self.start_upload(self.alice, data).json()
        self.assertEqual(session['missing'], [0, 1, 2])
        self.assertEqual(session['chunk_count'], 3)
        self.assertEqual(session['status'], 'open')

    def test_duplicate_chunks_within_one_file_stored_once(self):
        piece = blob(CS, seed=9)
        data = piece * 4 + b'tail'
        session = self.start_upload(self.alice, data).json()
        put = self.put_chunk(self.alice, session['id'], 0, piece)
        self.assertEqual(put.json()['missing'], [4])  # indexes 1-3 share chunk 0's hash
        self.put_chunk(self.alice, session['id'], 4, b'tail')
        done = self.alice.post(f"/api/uploads/{session['id']}/complete/")
        self.assertEqual(done.status_code, 201)
        self.assertEqual(len(self.chunk_files()), 2)
        _, body = self.download(self.alice, done.json()['id'])
        self.assertEqual(body, data)

    def test_same_user_reupload_sends_nothing(self):
        data = blob(5 * CS + 3)
        self.upload(self.alice, data, name='a.bin')
        file, sent = self.upload(self.alice, data, name='b.bin')
        self.assertEqual(sent, [])
        _, body = self.download(self.alice, file['id'])
        self.assertEqual(body, data)

    def test_partial_overlap_sends_only_new_chunks(self):
        base = blob(4 * CS, seed=1)
        self.upload(self.alice, base, name='v1.bin')
        edited = base[:2 * CS] + blob(CS, seed=2) + base[3 * CS:]
        _, sent = self.upload(self.alice, edited, name='v2.bin')
        self.assertEqual(sent, [2])
        self.assertEqual(len(self.chunk_files()), 5)

    def test_cross_user_dedup_is_server_side_only(self):
        """Bob must upload content Alice already has (no existence oracle),
        yet the bytes are stored once."""
        data = blob(3 * CS, seed=5)
        self.upload(self.alice, data, name='a.bin')
        before = self.chunk_files()
        bob = self.signup('bob')
        session = self.start_upload(bob, data).json()
        self.assertEqual(session['missing'], [0, 1, 2])
        file, sent = self.upload(bob, data, name='b.bin')
        self.assertEqual(sent, [0, 1, 2])
        self.assertEqual(self.chunk_files(), before)
        with self.as_owner():
            self.assertEqual(Chunk.objects.count(), 3)
            self.assertEqual(FileChunk.objects.count(), 6)
        _, body = self.download(bob, file['id'])
        self.assertEqual(body, data)

    def test_resume_after_interruption(self):
        data = blob(6 * CS + 11, seed=3)
        chunks = split(data)
        session = self.start_upload(self.alice, data).json()
        for index in (0, 2, 5):
            self.assertEqual(self.put_chunk(self.alice, session['id'], index, chunks[index]).status_code, 200)
        # "Reconnect": ask the server what is left.
        status = self.alice.get(f"/api/uploads/{session['id']}/").json()
        self.assertEqual(status['missing'], [1, 3, 4, 6])
        early = self.alice.post(f"/api/uploads/{session['id']}/complete/")
        self.assertEqual(early.status_code, 409)
        self.assertEqual(early.json()['missing'], [1, 3, 4, 6])
        for index in status['missing']:
            self.put_chunk(self.alice, session['id'], index, chunks[index])
        done = self.alice.post(f"/api/uploads/{session['id']}/complete/")
        self.assertEqual(done.status_code, 201)
        _, body = self.download(self.alice, done.json()['id'])
        self.assertEqual(body, data)

    def test_resume_from_another_login(self):
        data = blob(3 * CS, seed=4)
        chunks = split(data)
        session = self.start_upload(self.alice, data).json()
        self.put_chunk(self.alice, session['id'], 0, chunks[0])
        again = self.login('alice')  # e.g. browser restarted
        listing = again.get('/api/uploads/').json()
        self.assertEqual([s['id'] for s in listing], [session['id']])
        self.assertEqual(listing[0]['missing'], [1, 2])
        for index in (1, 2):
            self.put_chunk(again, session['id'], index, chunks[index])
        self.assertEqual(again.post(f"/api/uploads/{session['id']}/complete/").status_code, 201)

    def test_put_is_idempotent(self):
        data = blob(2 * CS)
        chunks = split(data)
        session = self.start_upload(self.alice, data).json()
        for _ in range(3):
            response = self.put_chunk(self.alice, session['id'], 0, chunks[0])
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.json()['missing'], [1])

    def test_complete_is_idempotent(self):
        data = blob(CS)
        session = self.start_upload(self.alice, data).json()
        self.put_chunk(self.alice, session['id'], 0, data)
        first = self.alice.post(f"/api/uploads/{session['id']}/complete/")
        second = self.alice.post(f"/api/uploads/{session['id']}/complete/")
        self.assertEqual(first.status_code, 201)
        self.assertEqual(second.status_code, 201)
        self.assertEqual(first.json()['id'], second.json()['id'])
        with self.as_owner():
            self.assertEqual(File.objects.count(), 1)

    def test_hash_mismatch_rejected(self):
        data = blob(2 * CS)
        session = self.start_upload(self.alice, data).json()
        response = self.put_chunk(self.alice, session['id'], 0, blob(CS, seed=99))
        self.assertEqual(response.status_code, 422)
        self.assertEqual(response.json()['code'], 'hash_mismatch')
        self.assertEqual(self.chunk_files(), [])
        self.assertEqual(os.listdir(settings.UPLOAD_TMP), [])

    def test_wrong_length_rejected(self):
        data = blob(2 * CS + 10)
        session = self.start_upload(self.alice, data).json()
        too_big = self.put_chunk(self.alice, session['id'], 0, blob(CS + 1))
        self.assertEqual(too_big.status_code, 413)
        too_small = self.put_chunk(self.alice, session['id'], 2, b'x')
        self.assertEqual(too_small.status_code, 400)

    def test_index_out_of_range(self):
        data = blob(CS)
        session = self.start_upload(self.alice, data).json()
        self.assertEqual(self.put_chunk(self.alice, session['id'], 1, data).status_code, 400)

    def test_manifest_validation(self):
        data = blob(2 * CS)
        bad_count = self.start_upload(self.alice, data, hashes=[sha(data[:CS])])
        self.assertEqual(bad_count.status_code, 400)
        bad_hash = self.start_upload(self.alice, data, hashes=['zz' * 32, sha(data[CS:])])
        self.assertEqual(bad_hash.status_code, 400)
        wrong_chunk_size = self.alice.post('/api/uploads/', {
            'name': 'x', 'size': 10, 'chunk_size': 999, 'chunk_hashes': [sha(b'x')]}, format='json')
        self.assertEqual(wrong_chunk_size.status_code, 400)

    @override_settings(MAX_FILE_SIZE=2 * CS)
    def test_max_file_size(self):
        data = blob(2 * CS + 1)
        self.assertEqual(self.start_upload(self.alice, data).status_code, 400)

    def test_abort(self):
        data = blob(2 * CS)
        session = self.start_upload(self.alice, data).json()
        self.put_chunk(self.alice, session['id'], 0, data[:CS])
        self.assertEqual(self.alice.delete(f"/api/uploads/{session['id']}/").status_code, 204)
        self.assertEqual(self.alice.get(f"/api/uploads/{session['id']}/").status_code, 404)
        with self.as_owner():
            self.assertEqual(UploadSessionChunk.objects.count(), 0)

    def test_expired_session(self):
        data = blob(CS)
        session = self.start_upload(self.alice, data).json()
        with self.as_owner():
            UploadSession.objects.filter(pk=session['id']).update(expires_at=timezone.now() - timedelta(seconds=1))
        response = self.put_chunk(self.alice, session['id'], 0, data)
        self.assertEqual(response.status_code, 410)

    def test_name_conflicts_get_numbered(self):
        names = [self.upload(self.alice, blob(10, seed=i), name='report.pdf')[0]['name'] for i in range(3)]
        self.assertEqual(names, ['report.pdf', 'report (2).pdf', 'report (3).pdf'])

    def test_names_are_sanitized(self):
        file, _ = self.upload(self.alice, b'x', name='../../etc/pa\nss\x07wd.txt')
        self.assertEqual(file['name'], 'passwd.txt')
        self.assertEqual(file['file_type'], 'text/plain')

    def test_upload_into_folder(self):
        folder = self.alice.post('/api/folders/', {'name': 'docs'}, format='json').json()
        file, _ = self.upload(self.alice, b'hello', name='a.txt', folder=folder['id'])
        self.assertEqual(file['folder'], folder['id'])
        listing = self.alice.get('/api/files/', {'folder': folder['id']}).json()
        self.assertEqual([f['id'] for f in listing['results']], [file['id']])


class QuotaTests(VaultAPITestCase):
    def setUp(self):
        super().setUp()
        self.alice = self.signup('alice')
        with self.as_owner():
            from django.contrib.auth import get_user_model
            get_user_model().objects.filter(username='alice').update(quota_bytes=3 * CS)

    def test_quota_enforced_at_start(self):
        self.upload(self.alice, blob(2 * CS), name='a')
        response = self.start_upload(self.alice, blob(2 * CS, seed=1))
        self.assertEqual(response.status_code, 507)
        self.assertEqual(response.json()['code'], 'quota_exceeded')

    def test_open_uploads_reserve_quota(self):
        self.assertEqual(self.start_upload(self.alice, blob(2 * CS)).status_code, 201)
        self.assertEqual(self.start_upload(self.alice, blob(2 * CS, seed=1)).status_code, 507)

    def test_dedup_still_counts_logical_size(self):
        data = blob(CS)
        self.upload(self.alice, data, name='a')
        self.upload(self.alice, data, name='b')
        stats = self.alice.get('/api/files/stats/').json()
        self.assertEqual(stats['used_bytes'], 2 * CS)

    def test_delete_frees_quota(self):
        file, _ = self.upload(self.alice, blob(3 * CS), name='a')
        self.assertEqual(self.start_upload(self.alice, b'x').status_code, 507)
        self.alice.delete(f"/api/files/{file['id']}/")
        self.assertEqual(self.alice.get('/api/files/stats/').json()['used_bytes'], 0)
        self.assertEqual(self.start_upload(self.alice, b'x').status_code, 201)
