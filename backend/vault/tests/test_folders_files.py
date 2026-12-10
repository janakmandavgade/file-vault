from datetime import timedelta

from django.utils import timezone

from vault.models import File, Folder
from vault.tests.base import VaultAPITestCase


class FolderTests(VaultAPITestCase):
    def setUp(self):
        super().setUp()
        self.alice = self.signup('alice')
        self.root = self.alice.me['root_folder_id']

    def mkdir(self, name, parent=None):
        body = {'name': name}
        if parent:
            body['parent'] = parent
        response = self.alice.post('/api/folders/', body, format='json')
        self.assertEqual(response.status_code, 201, response.content)
        return response.json()

    def test_create_list_and_breadcrumbs(self):
        docs = self.mkdir('docs')
        taxes = self.mkdir('taxes', docs['id'])
        self.assertEqual([f['name'] for f in self.alice.get('/api/folders/').json()], ['docs'])
        self.assertEqual([f['name'] for f in self.alice.get('/api/folders/', {'parent': docs['id']}).json()],
                         ['taxes'])
        detail = self.alice.get(f"/api/folders/{taxes['id']}/").json()
        self.assertEqual([p['name'] for p in detail['path']], ['', 'docs', 'taxes'])
        self.assertFalse(detail['is_root'])
        root = self.alice.get(f'/api/folders/{self.root}/').json()
        self.assertTrue(root['is_root'])
        self.assertEqual(len(self.alice.get('/api/folders/', {'all': 1}).json()), 2)

    def test_duplicate_names_conflict(self):
        self.mkdir('docs')
        self.assertEqual(self.alice.post('/api/folders/', {'name': 'docs'}, format='json').status_code, 409)
        self.upload(self.alice, b'x', name='notes')
        self.assertEqual(self.alice.post('/api/folders/', {'name': 'notes'}, format='json').status_code, 409)

    def test_rename_and_move(self):
        a, b = self.mkdir('a'), self.mkdir('b')
        renamed = self.alice.patch(f"/api/folders/{a['id']}/", {'name': 'a2'}, format='json')
        self.assertEqual(renamed.json()['name'], 'a2')
        moved = self.alice.patch(f"/api/folders/{a['id']}/", {'parent': b['id']}, format='json')
        self.assertEqual(moved.json()['parent'], b['id'])

    def test_no_cycles_and_root_protected(self):
        a = self.mkdir('a')
        b = self.mkdir('b', a['id'])
        self.assertEqual(self.alice.patch(f"/api/folders/{a['id']}/", {'parent': b['id']}, format='json')
                         .status_code, 409)
        self.assertEqual(self.alice.patch(f"/api/folders/{a['id']}/", {'parent': a['id']}, format='json')
                         .status_code, 409)
        self.assertEqual(self.alice.delete(f'/api/folders/{self.root}/').status_code, 409)
        self.assertEqual(self.alice.patch(f'/api/folders/{self.root}/', {'name': 'x'}, format='json')
                         .status_code, 409)

    def test_recursive_delete_frees_quota(self):
        a = self.mkdir('a')
        b = self.mkdir('b', a['id'])
        self.upload(self.alice, b'1' * 100, name='x', folder=a['id'])
        self.upload(self.alice, b'2' * 200, name='y', folder=b['id'])
        keep, _ = self.upload(self.alice, b'3' * 50, name='z')
        self.assertEqual(self.alice.get('/api/files/stats/').json()['used_bytes'], 350)
        self.assertEqual(self.alice.delete(f"/api/folders/{a['id']}/").status_code, 204)
        stats = self.alice.get('/api/files/stats/').json()
        self.assertEqual(stats['used_bytes'], 50)
        self.assertEqual(stats['file_count'], 1)
        self.assertEqual(stats['folder_count'], 0)
        with self.as_owner():
            self.assertEqual(list(File.objects.values_list('name', flat=True)), ['z'])
            self.assertEqual(Folder.objects.count(), 1)


class FileApiTests(VaultAPITestCase):
    def setUp(self):
        super().setUp()
        self.alice = self.signup('alice')

    def test_rename_move_delete(self):
        folder = self.alice.post('/api/folders/', {'name': 'docs'}, format='json').json()
        file, _ = self.upload(self.alice, b'abc', name='a.txt')
        renamed = self.alice.patch(f"/api/files/{file['id']}/", {'name': 'b.txt'}, format='json').json()
        self.assertEqual(renamed['name'], 'b.txt')
        moved = self.alice.patch(f"/api/files/{file['id']}/", {'folder': folder['id']}, format='json').json()
        self.assertEqual(moved['folder'], folder['id'])
        self.upload(self.alice, b'zzz', name='c.txt', folder=folder['id'])
        clash = self.alice.patch(f"/api/files/{file['id']}/", {'name': 'c.txt'}, format='json')
        self.assertEqual(clash.status_code, 409)
        self.assertEqual(self.alice.delete(f"/api/files/{file['id']}/").status_code, 204)
        self.assertEqual(self.alice.delete(f"/api/files/{file['id']}/").status_code, 404)

    def test_filters_search_and_ordering(self):
        self.upload(self.alice, b'a' * 10, name='alpha report.pdf')
        self.upload(self.alice, b'b' * 2000, name='beta.png')
        self.upload(self.alice, b'c' * 500, name='gamma report.txt')
        names = lambda r: [f['name'] for f in r.json()['results']]  # noqa: E731
        self.assertEqual(sorted(names(self.alice.get('/api/files/', {'search': 'REPORT'}))),
                         ['alpha report.pdf', 'gamma report.txt'])
        self.assertEqual(names(self.alice.get('/api/files/', {'file_type': 'image/png'})), ['beta.png'])
        self.assertEqual(names(self.alice.get('/api/files/', {'min_size': 100, 'max_size': 1000})),
                         ['gamma report.txt'])
        self.assertEqual(names(self.alice.get('/api/files/', {'ordering': 'size'})),
                         ['alpha report.pdf', 'gamma report.txt', 'beta.png'])
        self.assertEqual(names(self.alice.get('/api/files/', {'ordering': 'name'}))[0], 'alpha report.pdf')
        today = timezone.now().date()
        self.assertEqual(self.alice.get('/api/files/', {'uploaded_after': str(today)}).json()['count'], 3)
        self.assertEqual(self.alice.get('/api/files/', {'uploaded_before': str(today - timedelta(days=1))})
                         .json()['count'], 0)
        self.assertEqual(self.alice.get('/api/files/', {'min_size': 10, 'max_size': 5}).status_code, 400)
        self.assertEqual(self.alice.get('/api/files/', {'uploaded_after': str(today + timedelta(days=5))})
                         .status_code, 400)
        self.assertEqual(sorted(self.alice.get('/api/files/types/').json()),
                         ['application/pdf', 'image/png', 'text/plain'])

    def test_pagination(self):
        for i in range(5):
            self.upload(self.alice, f'{i}'.encode(), name=f'{i}.txt')
        page = self.alice.get('/api/files/', {'page_size': 2}).json()
        self.assertEqual(page['count'], 5)
        self.assertEqual(len(page['results']), 2)
        self.assertIsNotNone(page['next'])

    def test_stats_show_own_dedup_savings(self):
        data = b'chunky' * 500  # 3000 bytes = 3 chunks of 1024 in tests
        self.upload(self.alice, data, name='a')
        self.upload(self.alice, data, name='b')         # duplicate file
        self.upload(self.alice, b'x' * 100, name='c')
        bob = self.signup('bob')
        self.upload(bob, b'bob only' * 300, name='d')    # must not count for alice
        stats = self.alice.get('/api/files/stats/').json()
        self.assertEqual(stats['file_count'], 3)
        self.assertEqual(stats['logical_bytes'], 2 * len(data) + 100)
        self.assertEqual(stats['physical_bytes'], len(data) + 100)
        self.assertEqual(stats['saved_bytes'], len(data))
        self.assertEqual(stats['duplicate_files'], 1)
        self.assertEqual(stats['savings_percent'], round(len(data) / (2 * len(data) + 100) * 100, 2))
        self.assertNotIn('global', stats)

    def test_staff_sees_global_dedup_stats(self):
        data = b'shared' * 400
        self.upload(self.alice, data, name='a')
        bob = self.signup('bob')
        self.upload(bob, data, name='b')
        with self.as_owner():
            from django.contrib.auth import get_user_model
            get_user_model().objects.filter(username='alice').update(is_staff=True)
        stats = self.alice.get('/api/files/stats/').json()
        self.assertEqual(stats['global']['logical_bytes'], 2 * len(data))
        self.assertEqual(stats['global']['physical_bytes'], len(data))
        self.assertEqual(stats['global']['saved_bytes'], len(data))
