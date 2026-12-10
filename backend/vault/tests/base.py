"""Shared test helpers.

API tests run with the database role switched to the runtime role
(DB_APP_ROLE, NOBYPASSRLS), so row-level security is exercised exactly as in
production. Use `self.as_owner()` for setup or assertions that must see
every user's rows.
"""
import hashlib
import os
import shutil
import tempfile
from contextlib import contextmanager

from django.conf import settings
from django.db import connection
from django.test import override_settings
from rest_framework.test import APIClient, APITestCase

from vault import dlcache

TEST_CHUNK_SIZE = 1024
PASSWORD = 'correct-horse-battery'

FAST_THROTTLES = {
    'login_ip': '10000/min', 'login_user': '10000/min', 'signup_ip': '10000/min',
    'chunk_upload': '100000/min', 'user': '100000/min',
}


def sha(data):
    return hashlib.sha256(data).hexdigest()


def split(data, size=TEST_CHUNK_SIZE):
    return [data[i:i + size] for i in range(0, len(data), size)]


def app_role_exists():
    with connection.cursor() as cursor:
        cursor.execute('SELECT 1 FROM pg_roles WHERE rolname = %s', [settings.DB_APP_ROLE])
        return cursor.fetchone() is not None


def reset_redis():
    if not settings.TESTING:
        raise RuntimeError('Refusing to flush Redis outside the test settings (DJANGO_TESTING=true).')
    dlcache.client().flushdb()


class StorageMixin:
    """Fresh data directories per test and an empty Redis."""

    def setUp(self):
        super().setUp()
        self._data_root = tempfile.mkdtemp(prefix='vault-test-')
        self._storage = override_settings(
            VAULT_DATA_ROOT=self._data_root,
            CHUNK_ROOT=os.path.join(self._data_root, 'chunks'),
            DLCACHE_ROOT=os.path.join(self._data_root, 'dlcache'),
            UPLOAD_TMP=os.path.join(self._data_root, 'tmp'),
            CHUNK_SIZE=TEST_CHUNK_SIZE,
            VAULT_THROTTLE_RATES=FAST_THROTTLES,
        )
        self._storage.enable()
        reset_redis()

    def tearDown(self):
        self._storage.disable()
        shutil.rmtree(self._data_root, ignore_errors=True)
        super().tearDown()

    def chunk_files(self):
        found = []
        for dirpath, _, names in os.walk(settings.CHUNK_ROOT):
            found.extend(names)
        return sorted(found)

    def cache_files(self):
        found = []
        for dirpath, _, names in os.walk(settings.DLCACHE_ROOT):
            found.extend(names)
        return sorted(found)


class VaultAPITestCase(StorageMixin, APITestCase):
    run_as_app_role = True

    def setUp(self):
        super().setUp()
        self._app_role = self.run_as_app_role and app_role_exists()
        if self._app_role:
            self._set_role(settings.DB_APP_ROLE)

    def _set_role(self, role):
        with connection.cursor() as cursor:
            if role is None:
                cursor.execute('RESET ROLE')
            else:
                cursor.execute(f'SET ROLE {connection.ops.quote_name(role)}')

    @contextmanager
    def as_owner(self):
        """Run ORM code as the owner role (bypasses row-level security)."""
        if not self._app_role:
            yield
            return
        self._set_role(None)
        try:
            yield
        finally:
            self._set_role(settings.DB_APP_ROLE)

    # ---- accounts -------------------------------------------------------

    def new_client(self):
        return APIClient()

    def signup(self, username, password=PASSWORD, client=None):
        client = client or self.new_client()
        response = client.post('/api/auth/signup/', {'username': username, 'password': password}, format='json')
        self.assertEqual(response.status_code, 201, response.content)
        client.me = response.json()
        return client

    def login(self, username, password=PASSWORD, client=None):
        client = client or self.new_client()
        response = client.post('/api/auth/login/', {'username': username, 'password': password}, format='json')
        self.assertEqual(response.status_code, 200, response.content)
        client.me = response.json()
        return client

    # ---- uploads --------------------------------------------------------

    def start_upload(self, client, data, name='file.bin', folder=None, hashes=None):
        chunks = split(data)
        body = {
            'name': name, 'size': len(data), 'chunk_size': TEST_CHUNK_SIZE,
            'chunk_hashes': hashes if hashes is not None else [sha(c) for c in chunks],
        }
        if folder:
            body['folder'] = str(folder)
        return client.post('/api/uploads/', body, format='json')

    def put_chunk(self, client, upload_id, index, payload):
        return client.put(f'/api/uploads/{upload_id}/chunks/{index}/', data=payload,
                          content_type='application/octet-stream')

    def upload(self, client, data, name='file.bin', folder=None):
        """Full protocol; returns (file_json, chunk indexes actually sent)."""
        response = self.start_upload(client, data, name, folder)
        self.assertEqual(response.status_code, 201, response.content)
        session = response.json()
        chunks = split(data)
        sent = []
        for index in session['missing']:
            put = self.put_chunk(client, session['id'], index, chunks[index])
            self.assertEqual(put.status_code, 200, put.content)
            sent.append(index)
        done = client.post(f"/api/uploads/{session['id']}/complete/")
        self.assertEqual(done.status_code, 201, done.content)
        return done.json(), sent

    def download(self, client, file_id, **extra):
        response = client.get(f'/api/files/{file_id}/download/', **extra)
        body = b''.join(response.streaming_content) if getattr(response, 'streaming', False) else response.content
        return response, body
