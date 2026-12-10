from datetime import timedelta
from io import StringIO

from django.core.management import call_command
from django.utils import timezone

from chunkstore.models import Chunk
from vault.models import UploadSession
from vault.tests.base import VaultAPITestCase


class MaintenanceCommandTests(VaultAPITestCase):
    run_as_app_role = False  # the worker runs as the owner role

    def test_full_cycle(self):
        alice = self.signup('alice')
        dead, _ = self.upload(alice, b'old' * 500, name='old')
        live, _ = self.upload(alice, b'new' * 500, name='new')
        self.download(alice, dead['id'])
        self.download(alice, live['id'])
        alice.delete(f"/api/files/{dead['id']}/")
        stale = self.start_upload(alice, b'z' * 10).json()
        self.put_chunk(alice, stale['id'], 0, b'z' * 10)
        UploadSession.objects.filter(pk=stale['id']).update(expires_at=timezone.now() - timedelta(minutes=1))
        Chunk.objects.update(last_ref_at=timezone.now() - timedelta(hours=2))

        out = StringIO()
        call_command('maintenance', stdout=out)
        self.assertIn('expired_sessions=1', out.getvalue())
        self.assertIn('cache_dropped=1', out.getvalue())
        self.assertFalse(UploadSession.objects.filter(pk=stale['id']).exists())
        self.assertEqual(self.cache_files(), [live['content_hash']])
        _, body = self.download(alice, live['id'])
        self.assertEqual(body, b'new' * 500)
        self.assertEqual(Chunk.objects.count(), len(self.chunk_files()))
