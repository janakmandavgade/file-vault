"""Users only ever see their own data: view-level owner filters, and Postgres
row-level security underneath them."""
from django.conf import settings
from django.db import connection

from vault.models import File, Folder
from vault.tests.base import VaultAPITestCase, app_role_exists


class IsolationTests(VaultAPITestCase):
    def setUp(self):
        super().setUp()
        self.alice = self.signup('alice')
        self.bob = self.signup('bob')
        self.folder = self.alice.post('/api/folders/', {'name': 'private'}, format='json').json()
        self.file, _ = self.upload(self.alice, b'alice secret', name='secret.txt', folder=self.folder['id'])
        session = self.start_upload(self.alice, b'pending data', name='pending.txt').json()
        self.session_id = session['id']

    def test_listing_shows_only_own_files(self):
        self.upload(self.bob, b'bob data', name='bob.txt')
        alice_names = [f['name'] for f in self.alice.get('/api/files/').json()['results']]
        bob_names = [f['name'] for f in self.bob.get('/api/files/').json()['results']]
        self.assertEqual(alice_names, ['secret.txt'])
        self.assertEqual(bob_names, ['bob.txt'])
        self.assertEqual(self.bob.get('/api/files/', {'search': 'secret'}).json()['count'], 0)
        self.assertEqual(self.bob.get('/api/files/types/').json(), ['text/plain'])
        self.assertEqual(self.bob.get('/api/folders/', {'all': 1}).json(), [])

    def test_other_users_objects_are_404(self):
        fid, folder, sid = self.file['id'], self.folder['id'], self.session_id
        checks = [
            self.bob.get(f'/api/files/{fid}/'),
            self.bob.get(f'/api/files/{fid}/download/'),
            self.bob.patch(f'/api/files/{fid}/', {'name': 'mine.txt'}, format='json'),
            self.bob.delete(f'/api/files/{fid}/'),
            self.bob.get(f'/api/folders/{folder}/'),
            self.bob.patch(f'/api/folders/{folder}/', {'name': 'x'}, format='json'),
            self.bob.delete(f'/api/folders/{folder}/'),
            self.bob.get(f'/api/uploads/{sid}/'),
            self.bob.post(f'/api/uploads/{sid}/complete/'),
            self.bob.delete(f'/api/uploads/{sid}/'),
            self.put_chunk(self.bob, sid, 0, b'pending data'),
        ]
        self.assertEqual([r.status_code for r in checks], [404] * len(checks))
        _, body = self.download(self.alice, fid)
        self.assertEqual(body, b'alice secret')

    def test_cannot_target_other_users_folder(self):
        upload = self.start_upload(self.bob, b'x', folder=self.folder['id'])
        self.assertEqual(upload.status_code, 400)
        made = self.bob.post('/api/folders/', {'name': 'sneaky', 'parent': self.folder['id']}, format='json')
        self.assertEqual(made.status_code, 400)
        bob_file, _ = self.upload(self.bob, b'y', name='y.txt')
        moved = self.bob.patch(f"/api/files/{bob_file['id']}/", {'folder': self.folder['id']}, format='json')
        self.assertEqual(moved.status_code, 400)

    def test_stats_are_per_user(self):
        alice = self.alice.get('/api/files/stats/').json()
        bob = self.bob.get('/api/files/stats/').json()
        self.assertEqual(alice['file_count'], 1)
        self.assertEqual(bob['file_count'], 0)
        self.assertEqual(bob['used_bytes'], 0)
        self.assertNotIn('global', bob)

    def test_row_level_security_blocks_raw_sql(self):
        if not app_role_exists():
            self.skipTest('runtime role not present')
        alice_id, bob_id = self.alice.me['id'], self.bob.me['id']
        with connection.cursor() as cursor:
            cursor.execute('SELECT current_user')
            self.assertEqual(cursor.fetchone()[0], settings.DB_APP_ROLE)
            cursor.execute("SELECT set_config('app.user_id', %s, false)", [str(bob_id)])
            cursor.execute('SELECT count(*) FROM catalog.file')
            self.assertEqual(cursor.fetchone()[0], 0)
            cursor.execute('SELECT count(*) FROM catalog.file_chunk')
            self.assertEqual(cursor.fetchone()[0], 0)
            cursor.execute('SELECT count(*) FROM catalog.upload_session')
            self.assertEqual(cursor.fetchone()[0], 0)
            cursor.execute('UPDATE catalog.file SET name = %s', ['pwned'])
            self.assertEqual(cursor.rowcount, 0)
            cursor.execute('DELETE FROM catalog.folder WHERE owner_id = %s', [alice_id])
            self.assertEqual(cursor.rowcount, 0)
            cursor.execute("SELECT set_config('app.user_id', %s, false)", [str(alice_id)])
            cursor.execute('SELECT count(*) FROM catalog.file')
            self.assertEqual(cursor.fetchone()[0], 1)
            cursor.execute("SELECT set_config('app.user_id', '', false)")
            cursor.execute('SELECT count(*) FROM catalog.folder')
            self.assertEqual(cursor.fetchone()[0], 0)

    def test_row_level_security_blocks_inserting_for_someone_else(self):
        if not app_role_exists():
            self.skipTest('runtime role not present')
        from django.db import DatabaseError, transaction
        with connection.cursor() as cursor:
            cursor.execute("SELECT set_config('app.user_id', %s, false)", [str(self.bob.me['id'])])
        with self.assertRaises(DatabaseError):
            with transaction.atomic():
                Folder.objects.create(owner_id=self.alice.me['id'], parent_id=self.folder['id'], name='planted')
        with self.as_owner():
            self.assertFalse(Folder.objects.filter(name='planted').exists())
            self.assertEqual(File.objects.count(), 1)
