"""Multi-user harness: a real multi-process gunicorn server on the test
database (connecting as the runtime role when its password is known, so RLS
is in force), and N HTTP clients released together by a barrier."""
import hashlib
import http.cookiejar
import json
import os
import socket
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from urllib.error import HTTPError
from urllib.parse import quote, urlencode
from urllib.request import HTTPCookieProcessor, Request, build_opener

from django.conf import settings
from django.db import connection
from django.test import TransactionTestCase, override_settings, tag

from vault.tests.base import PASSWORD, StorageMixin

USERS = int(os.environ.get('CONCURRENCY_USERS', 20))
WORKERS, THREADS = 3, 8
CHUNK = 8192
TIMEOUT = 120


def sha(data):
    return hashlib.sha256(data).hexdigest()


def _free_port():
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        return sock.getsockname()[1]


@dataclass
class Result:
    status: int
    body: bytes
    headers: dict

    def json(self):
        return json.loads(self.body)


class Client:
    """One browser: its own cookie jar (session + CSRF)."""

    def __init__(self, base_url):
        self.base = base_url
        self.jar = http.cookiejar.CookieJar()
        self.opener = build_opener(HTTPCookieProcessor(self.jar))
        self.username = None

    def csrf(self):
        for cookie in self.jar:
            if cookie.name == 'csrftoken':
                return cookie.value
        return ''

    def request(self, method, path, body=None, params=None, content_type=None):
        url = self.base + path + (f'?{urlencode(params)}' if params else '')
        data = None
        headers = {'X-CSRFToken': self.csrf(), 'Referer': self.base + '/'}
        if isinstance(body, (dict, list)):
            data = json.dumps(body).encode()
            headers['Content-Type'] = 'application/json'
        elif body is not None:
            data = body
            headers['Content-Type'] = content_type or 'application/octet-stream'
        req = Request(url, data=data, method=method, headers=headers)
        try:
            with self.opener.open(req, timeout=TIMEOUT) as resp:
                return Result(resp.status, resp.read(), dict(resp.headers))
        except HTTPError as err:
            return Result(err.code, err.read(), dict(err.headers))

    def get(self, path, **kw):
        return self.request('GET', path, **kw)

    def signup(self, username):
        self.get('/api/auth/me/')
        result = self.request('POST', '/api/auth/signup/', {'username': username, 'password': PASSWORD})
        assert result.status == 201, result.body
        self.username = username
        return result

    def login(self, username):
        self.get('/api/auth/me/')
        result = self.request('POST', '/api/auth/login/', {'username': username, 'password': PASSWORD})
        self.username = username
        return result

    def upload(self, data, name, folder=None):
        chunks = [data[i:i + CHUNK] for i in range(0, len(data), CHUNK)]
        manifest = {'name': name, 'size': len(data), 'chunk_size': CHUNK,
                    'chunk_hashes': [sha(c) for c in chunks]}
        if folder:
            manifest['folder'] = folder
        start = self.request('POST', '/api/uploads/', manifest)
        if start.status != 201:
            return start, []
        session = start.json()
        sent = []
        for index in session['missing']:
            put = self.request('PUT', f"/api/uploads/{session['id']}/chunks/{index}/", chunks[index])
            if put.status != 200:
                return put, sent
            sent.append(index)
        return self.request('POST', f"/api/uploads/{session['id']}/complete/"), sent

    def download(self, file_id):
        return self.get(f'/api/files/{quote(file_id)}/download/')

    def list_files(self, **params):
        return self.get('/api/files/', params=dict({'page_size': 200}, **params))


@tag('concurrency')
class ConcurrencyTestCase(StorageMixin, TransactionTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.port = _free_port()
        cls.base_url = f'http://127.0.0.1:{cls.port}'

    def setUp(self):
        super().setUp()
        self._chunk = override_settings(CHUNK_SIZE=CHUNK)
        self._chunk.enable()
        self.log_path = os.path.join(settings.VAULT_DATA_ROOT, 'gunicorn.log')
        self._start_server()

    def tearDown(self):
        self._stop_server()
        self._chunk.disable()
        super().tearDown()

    def _database_url(self):
        s = connection.settings_dict
        password = os.environ.get('TEST_APP_DB_PASSWORD')
        user = settings.DB_APP_ROLE if password else s['USER']
        password = password or s['PASSWORD']
        return f"postgres://{user}:{quote(password)}@{s['HOST'] or 'localhost'}:{s['PORT'] or 5432}/{s['NAME']}"

    def _start_server(self):
        env = dict(
            os.environ, DATABASE_URL=self._database_url(), VAULT_DATA_ROOT=settings.VAULT_DATA_ROOT,
            CHUNK_SIZE=str(CHUNK), DJANGO_TESTING='true', DJANGO_DEBUG='false', PYTHONUNBUFFERED='1',
            THROTTLE_LOGIN_IP='100000/min', THROTTLE_LOGIN_USER='100000/min', THROTTLE_SIGNUP_IP='100000/min',
            THROTTLE_CHUNK_UPLOAD='1000000/min', THROTTLE_USER='1000000/min',
        )
        self._log = open(self.log_path, 'ab')
        self.server = subprocess.Popen(
            [sys.executable, '-m', 'gunicorn', 'core.wsgi:application', '-w', str(WORKERS),
             '--threads', str(THREADS), '-k', 'gthread', '-b', f'127.0.0.1:{self.port}',
             '--timeout', '120', '--log-level', 'warning'],
            cwd=settings.BASE_DIR, env=env, stdout=self._log, stderr=subprocess.STDOUT,
        )
        deadline = time.monotonic() + 30
        probe = Client(self.base_url)
        while time.monotonic() < deadline:
            if self.server.poll() is not None:
                raise RuntimeError(f'gunicorn exited early, see {self.log_path}')
            try:
                if probe.get('/api/health/').status == 200:
                    return
            except OSError:
                pass
            time.sleep(0.2)
        raise RuntimeError('gunicorn did not become ready')

    def _stop_server(self):
        self.server.terminate()
        try:
            self.server.wait(timeout=10)
        except subprocess.TimeoutExpired:
            self.server.kill()
        self._log.close()

    def _fixture_teardown(self):
        # Django's flush only sees tables in the search_path; the catalog and
        # chunkstore schemas are emptied here instead.
        with connection.cursor() as cursor:
            cursor.execute('TRUNCATE accounts_user, chunkstore.chunk, django_session '
                           'RESTART IDENTITY CASCADE')

    def http_client(self):
        return Client(self.base_url)

    def run_concurrently(self, tasks):
        barrier = threading.Barrier(len(tasks))

        def run(task):
            barrier.wait()
            return task()

        with ThreadPoolExecutor(max_workers=len(tasks)) as pool:
            return list(pool.map(run, tasks))

    def assert_no_server_errors(self):
        with open(self.log_path, 'rb') as fh:
            log = fh.read().decode(errors='replace')
        self.assertNotIn('Traceback', log)
        self.assertNotIn('Internal Server Error', log)
