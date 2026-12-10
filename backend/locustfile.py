"""Locust load test for the File Vault (auth + chunked uploads + downloads).

    pip install locust
    locust -f backend/locustfile.py --host http://127.0.0.1:8000

Each simulated user signs up its own account (set THROTTLE_SIGNUP_IP and
THROTTLE_LOGIN_IP high on the server for big runs), then lists, searches,
uploads through the resumable chunk protocol (mixing shared content, which
the server deduplicates, with unique content) and downloads.
"""
import hashlib
import os
import random
import uuid

from locust import HttpUser, between, task

PASSWORD = 'locust-password-123'
SHARED = os.urandom(3 * 1024 * 1024)  # identical for every user: exercises dedup


def sha(data):
    return hashlib.sha256(data).hexdigest()


class VaultUser(HttpUser):
    wait_time = between(1, 3)

    def on_start(self):
        self.client.get('/api/auth/me/', name='/api/auth/me/')
        self.username = f'locust-{uuid.uuid4().hex[:10]}'
        response = self.client.post('/api/auth/signup/', json={'username': self.username, 'password': PASSWORD},
                                    headers=self._csrf(), name='/api/auth/signup/')
        me = response.json() if response.ok else {}
        self.chunk_size = me.get('limits', {}).get('chunk_size', 4 * 1024 * 1024)
        self.file_ids = []

    def _csrf(self):
        return {'X-CSRFToken': self.client.cookies.get('csrftoken', '')}

    def _upload(self, data, name):
        parts = [data[i:i + self.chunk_size] for i in range(0, len(data), self.chunk_size)]
        start = self.client.post('/api/uploads/', json={
            'name': name, 'size': len(data), 'chunk_size': self.chunk_size,
            'chunk_hashes': [sha(p) for p in parts]}, headers=self._csrf(), name='/api/uploads/')
        if start.status_code != 201:
            return
        session = start.json()
        for index in session['missing']:
            self.client.put(f"/api/uploads/{session['id']}/chunks/{index}/", data=parts[index],
                            headers={**self._csrf(), 'Content-Type': 'application/octet-stream'},
                            name='/api/uploads/[id]/chunks/[i]/')
        done = self.client.post(f"/api/uploads/{session['id']}/complete/", headers=self._csrf(),
                                name='/api/uploads/[id]/complete/')
        if done.status_code == 201:
            self.file_ids.append(done.json()['id'])

    @task(10)
    def list_files(self):
        self.client.get('/api/files/', name='/api/files/')

    @task(4)
    def search(self):
        self.client.get('/api/files/', params={'search': random.choice(['bin', 'shared', 'zzz'])},
                        name='/api/files/?search=')

    @task(3)
    def upload_shared(self):
        self._upload(SHARED, f'shared-{uuid.uuid4().hex[:6]}.bin')

    @task(2)
    def upload_unique(self):
        self._upload(os.urandom(random.randint(10_000, 6 * 1024 * 1024)), f'unique-{uuid.uuid4().hex[:6]}.bin')

    @task(6)
    def download(self):
        if self.file_ids:
            file_id = random.choice(self.file_ids)
            self.client.get(f'/api/files/{file_id}/download/', name='/api/files/[id]/download/')

    @task(1)
    def stats(self):
        self.client.get('/api/files/stats/', name='/api/files/stats/')
