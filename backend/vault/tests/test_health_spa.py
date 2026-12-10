import os
import tempfile

from django.test import override_settings
from rest_framework.test import APIClient

from vault.tests.base import VaultAPITestCase


class HealthTests(VaultAPITestCase):
    def test_health_ok(self):
        response = APIClient().get('/api/health/')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['checks'], {'database': 'ok', 'redis': 'ok', 'storage': 'ok'})
        self.assertEqual(response['Cache-Control'], 'no-store')


class SpaAndHeadersTests(VaultAPITestCase):
    def test_client_routes_serve_index(self):
        build = tempfile.mkdtemp()
        with open(os.path.join(build, 'index.html'), 'w') as fh:
            fh.write('<html>vault</html>')
        with override_settings(FRONTEND_BUILD_DIR=build):
            for path in ['/login', '/signup', '/f/123']:
                response = self.client.get(path)
                self.assertEqual(response.status_code, 200, path)
                self.assertIn(b'vault', b''.join(response.streaming_content))
                self.assertIn("script-src 'self' 'wasm-unsafe-eval'", response['Content-Security-Policy'])
                self.assertEqual(response['X-Frame-Options'], 'DENY')

    def test_unknown_api_path_is_404_not_spa(self):
        self.assertEqual(self.client.get('/api/nope/').status_code, 404)

    def test_admin_hidden_by_default(self):
        self.assertNotEqual(self.client.get('/admin/login/').status_code, 200)
