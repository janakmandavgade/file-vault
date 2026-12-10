import os
import threading

from chunkstore import gc, store
from chunkstore.models import Chunk
from vault import dlcache
from vault.models import File, FileChunk
from vault.tests.concurrency.base import CHUNK, USERS, ConcurrencyTestCase, sha


def payload(n, seed):
    out = bytearray()
    i = 0
    while len(out) < n:
        out += sha(f'{seed}:{i}'.encode()).encode()
        i += 1
    return bytes(out[:n])


SHARED = payload(40 * CHUNK + 100, 'shared')   # every user uploads this


class MultiUserTests(ConcurrencyTestCase):
    def signup_all(self, n=USERS):
        clients = [self.http_client() for _ in range(n)]
        results = self.run_concurrently([lambda c=c, i=i: c.signup(f'user{i:03d}') for i, c in enumerate(clients)])
        self.assertTrue(all(r.status == 201 for r in results))
        return clients

    def test_concurrent_users_upload_list_download(self):
        clients = self.signup_all()
        unique = {c.username: payload(10 * CHUNK + 7, c.username) for c in clients}

        def work(c):
            shared, _ = c.upload(SHARED, 'shared.bin')
            own, _ = c.upload(unique[c.username], f'{c.username}.bin')
            return shared, own

        results = self.run_concurrently([lambda c=c: work(c) for c in clients])
        for shared, own in results:
            self.assertEqual(shared.status, 201, shared.body[:200])
            self.assertEqual(own.status, 201, own.body[:200])

        # Every user sees exactly their own two files.
        listings = self.run_concurrently([lambda c=c: c.list_files() for c in clients])
        for c, listing in zip(clients, listings):
            names = sorted(f['name'] for f in listing.json()['results'])
            self.assertEqual(names, sorted(['shared.bin', f'{c.username}.bin']))

        # Downloads, concurrently, are byte-identical.
        files = {c.username: {f['name']: f['id'] for f in l.json()['results']} for c, l in zip(clients, listings)}

        def fetch(c):
            a = c.download(files[c.username]['shared.bin'])
            b = c.download(files[c.username][f'{c.username}.bin'])
            return a, b

        for c, (a, b) in zip(clients, self.run_concurrently([lambda c=c: fetch(c) for c in clients])):
            self.assertEqual(a.status, 200)
            self.assertEqual(a.body, SHARED)
            self.assertEqual(b.body, unique[c.username])

        # Storage: one copy of each distinct chunk, rows == files on disk.
        distinct = {sha(SHARED[i:i + CHUNK]) for i in range(0, len(SHARED), CHUNK)}
        for data in unique.values():
            distinct |= {sha(data[i:i + CHUNK]) for i in range(0, len(data), CHUNK)}
        self.assertEqual(set(Chunk.objects.values_list('hash', flat=True)), distinct)
        self.assertEqual(sorted(self.chunk_files()), sorted(distinct))
        self.assertEqual(File.objects.count(), 2 * len(clients))
        # One shared cache entry for the common file.
        self.assertIn(File.objects.filter(name='shared.bin').first().content_hash, self.cache_files())
        self.assert_no_server_errors()

    def test_users_cannot_see_each_other_under_load(self):
        clients = self.signup_all(10)
        for c in clients:
            c.upload(payload(3 * CHUNK, c.username), 'private.bin')
        ids = {c.username: c.list_files().json()['results'][0]['id'] for c in clients}

        def probe(c, i):
            victim = clients[(i + 1) % len(clients)]
            return [c.download(ids[victim.username]).status,
                    c.request('DELETE', f'/api/files/{ids[victim.username]}/').status]

        results = self.run_concurrently([lambda c=c, i=i: probe(c, i) for i, c in enumerate(clients)])
        self.assertEqual(results, [[404, 404]] * len(clients))
        self.assertEqual(File.objects.count(), len(clients))
        self.assert_no_server_errors()

    def test_same_user_parallel_uploads_of_same_content(self):
        owner = self.signup_all(1)[0]
        tabs = [self.http_client() for _ in range(8)]
        for tab in tabs:  # share the owner's session (same browser, many tabs)
            for cookie in owner.jar:
                tab.jar.set_cookie(cookie)
        data = payload(12 * CHUNK, 'tabs')
        results = self.run_concurrently([lambda t=t: t.upload(data, 'same.bin')[0] for t in tabs])
        self.assertTrue(all(r.status == 201 for r in results), [r.body[:100] for r in results])
        names = sorted(r.json()['name'] for r in results)
        self.assertIn('same.bin', names)
        self.assertEqual(len(set(names)), 8)
        self.assertEqual(Chunk.objects.count(), 12)
        self.assertEqual(len(self.chunk_files()), 12)
        self.assert_no_server_errors()

    def test_gc_racing_uploads_and_deletes_never_loses_data(self):
        clients = self.signup_all(8)
        stop = threading.Event()
        removed = []

        def collector():
            from django.db import connection
            try:
                while not stop.is_set():
                    removed.append(gc.collect_garbage(grace_seconds=0))
            finally:
                connection.close()

        def churn(c):
            kept = []
            for round_ in range(4):
                data = payload(6 * CHUNK, f'churn-{round_}')  # overlaps across users
                result, _ = c.upload(data, f'r{round_}.bin')
                assert result.status == 201, result.body
                if round_ % 2:
                    c.request('DELETE', f"/api/files/{result.json()['id']}/")
                else:
                    kept.append((result.json()['id'], data))
            return kept

        thread = threading.Thread(target=collector)
        thread.start()
        try:
            kept_per_client = self.run_concurrently([lambda c=c: churn(c) for c in clients])
        finally:
            stop.set()
            thread.join()
        for c, kept in zip(clients, kept_per_client):
            for file_id, data in kept:
                result = c.download(file_id)
                self.assertEqual(result.status, 200, result.body[:200])
                self.assertEqual(result.body, data)
        referenced = set(FileChunk.objects.values_list('chunk_id', flat=True))
        for digest in referenced:
            self.assertTrue(os.path.exists(store.chunk_path(digest)), digest)
        self.assert_no_server_errors()

    def test_concurrent_logins_leave_exactly_one_session(self):
        self.signup_all(1)
        devices = [self.http_client() for _ in range(10)]
        results = self.run_concurrently([lambda d=d: d.login('user000') for d in devices])
        # A login that loses the race can see its brand-new session deleted
        # by a newer one before its response is sent (Django answers 400).
        self.assertTrue(all(r.status in (200, 400) for r in results), [r.status for r in results])
        statuses = [d.get('/api/files/').status for d in devices]
        self.assertEqual(statuses.count(200), 1, statuses)
        self.assertEqual(statuses.count(401), 9, statuses)
        # The survivor keeps working.
        survivor = devices[statuses.index(200)]
        self.assertEqual(survivor.get('/api/auth/me/').status, 200)
        self.assert_no_server_errors()

    def test_concurrent_first_downloads_build_one_cache_entry(self):
        clients = self.signup_all(1)
        data = payload(30 * CHUNK, 'hot')
        result, _ = clients[0].upload(data, 'hot.bin')
        file_id = result.json()['id']
        tabs = [self.http_client() for _ in range(12)]
        for tab in tabs:
            for cookie in clients[0].jar:
                tab.jar.set_cookie(cookie)
        downloads = self.run_concurrently([lambda t=t: t.download(file_id) for t in tabs])
        self.assertTrue(all(d.status == 200 and d.body == data for d in downloads))
        self.assertEqual(len(self.cache_files()), 1)
        self.assertEqual(sum(1 for d in downloads if d.headers.get('X-Vault-Cache') == 'miss'), 12 - sum(
            1 for d in downloads if d.headers.get('X-Vault-Cache') == 'hit'))
        self.assertTrue(dlcache.client().exists(dlcache.LRU_KEY))
        self.assert_no_server_errors()
