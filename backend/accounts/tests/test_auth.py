from django.contrib.auth import get_user_model
from django.test import override_settings
from rest_framework.test import APIClient

from vault.tests.base import FAST_THROTTLES, PASSWORD, VaultAPITestCase


class SignupTests(VaultAPITestCase):
    def test_signup_logs_in_and_creates_root_folder(self):
        client = self.signup('alice')
        self.assertEqual(client.me['username'], 'alice')
        self.assertIn('root_folder_id', client.me)
        self.assertEqual(client.me['limits']['chunk_size'], 1024)
        me = client.get('/api/auth/me/')
        self.assertEqual(me.status_code, 200)
        self.assertEqual(me.json()['root_folder_id'], client.me['root_folder_id'])

    def test_password_is_hashed(self):
        self.signup('alice')
        with self.as_owner():
            user = get_user_model().objects.get(username='alice')
        self.assertNotEqual(user.password, PASSWORD)
        self.assertTrue(user.check_password(PASSWORD))

    def test_duplicate_username_case_insensitive(self):
        self.signup('alice')
        response = APIClient().post('/api/auth/signup/', {'username': 'ALICE', 'password': PASSWORD}, format='json')
        self.assertEqual(response.status_code, 400)
        self.assertIn('username', response.json())

    def test_invalid_usernames(self):
        for name in ['ab', 'has space', 'x' * 33, 'semi;colon', '']:
            response = APIClient().post('/api/auth/signup/', {'username': name, 'password': PASSWORD}, format='json')
            self.assertEqual(response.status_code, 400, name)

    def test_weak_password_rejected(self):
        for password in ['short', '12345678901', 'password']:
            response = APIClient().post('/api/auth/signup/', {'username': 'bob', 'password': password}, format='json')
            self.assertEqual(response.status_code, 400, password)
            self.assertIn('password', response.json())

    @override_settings(SIGNUP_ENABLED=False)
    def test_signup_can_be_disabled(self):
        response = APIClient().post('/api/auth/signup/', {'username': 'bob', 'password': PASSWORD}, format='json')
        self.assertEqual(response.status_code, 403)

    def test_signup_requires_csrf(self):
        client = APIClient(enforce_csrf_checks=True)
        response = client.post('/api/auth/signup/', {'username': 'bob', 'password': PASSWORD}, format='json')
        self.assertEqual(response.status_code, 403)
        client.get('/api/auth/me/')  # sets csrftoken
        token = client.cookies['csrftoken'].value
        response = client.post('/api/auth/signup/', {'username': 'bob', 'password': PASSWORD}, format='json',
                               HTTP_X_CSRFTOKEN=token)
        self.assertEqual(response.status_code, 201, response.content)

    def test_signup_throttled_per_ip(self):
        rates = dict(FAST_THROTTLES, signup_ip='3/hour')
        with override_settings(VAULT_THROTTLE_RATES=rates):
            codes = [APIClient().post('/api/auth/signup/', {'username': f'user{i}', 'password': PASSWORD},
                                      format='json').status_code for i in range(5)]
        self.assertEqual(codes, [201, 201, 201, 429, 429])


class LoginTests(VaultAPITestCase):
    def setUp(self):
        super().setUp()
        self.signup('alice')

    def test_login_and_logout(self):
        client = self.login('alice')
        self.assertEqual(client.get('/api/files/').status_code, 200)
        self.assertEqual(client.post('/api/auth/logout/').status_code, 204)
        self.assertEqual(client.get('/api/files/').status_code, 401)

    def test_login_username_case_insensitive(self):
        self.login('ALICE')

    def test_wrong_password(self):
        response = APIClient().post('/api/auth/login/', {'username': 'alice', 'password': 'nope-nope-nope'},
                                    format='json')
        self.assertEqual(response.status_code, 400)
        response = APIClient().post('/api/auth/login/', {'username': 'nobody', 'password': PASSWORD}, format='json')
        self.assertEqual(response.status_code, 400)

    def test_inactive_user_cannot_login(self):
        with self.as_owner():
            get_user_model().objects.filter(username='alice').update(is_active=False)
        response = APIClient().post('/api/auth/login/', {'username': 'alice', 'password': PASSWORD}, format='json')
        self.assertEqual(response.status_code, 400)

    def test_anonymous_requests_get_401(self):
        client = APIClient()
        for method, url in [('get', '/api/files/'), ('get', '/api/folders/'), ('post', '/api/uploads/'),
                            ('get', '/api/files/stats/')]:
            self.assertEqual(getattr(client, method)(url).status_code, 401, url)
        me = client.get('/api/auth/me/')
        self.assertEqual(me.status_code, 401)
        self.assertIn('csrftoken', client.cookies)

    def test_login_throttled(self):
        rates = dict(FAST_THROTTLES, login_ip='5/min')
        with override_settings(VAULT_THROTTLE_RATES=rates):
            codes = [APIClient().post('/api/auth/login/', {'username': 'alice', 'password': 'wrong-password'},
                                      format='json').status_code for _ in range(7)]
        self.assertEqual(codes[:5], [400] * 5)
        self.assertEqual(codes[5:], [429, 429])

    def test_login_throttled_per_username(self):
        rates = dict(FAST_THROTTLES, login_user='3/hour')
        with override_settings(VAULT_THROTTLE_RATES=rates):
            codes = [APIClient(REMOTE_ADDR=f'10.0.0.{i}').post(
                '/api/auth/login/', {'username': 'Alice', 'password': 'wrong-password'}, format='json').status_code
                for i in range(5)]
        self.assertEqual(codes, [400, 400, 400, 429, 429])

    def test_authenticated_api_requires_csrf(self):
        client = APIClient(enforce_csrf_checks=True)
        client.get('/api/auth/me/')
        token = client.cookies['csrftoken'].value
        client.post('/api/auth/login/', {'username': 'alice', 'password': PASSWORD}, format='json',
                    HTTP_X_CSRFTOKEN=token)
        token = client.cookies['csrftoken'].value
        no_token = client.post('/api/folders/', {'name': 'x'}, format='json')
        self.assertEqual(no_token.status_code, 403)
        ok = client.post('/api/folders/', {'name': 'x'}, format='json', HTTP_X_CSRFTOKEN=token)
        self.assertEqual(ok.status_code, 201, ok.content)

    def test_password_change(self):
        client = self.login('alice')
        bad = client.post('/api/auth/password/', {'current_password': 'nope', 'new_password': 'another-long-pass'},
                          format='json')
        self.assertEqual(bad.status_code, 400)
        ok = client.post('/api/auth/password/', {'current_password': PASSWORD,
                                                 'new_password': 'another-long-pass'}, format='json')
        self.assertEqual(ok.status_code, 204)
        self.assertEqual(client.get('/api/files/').status_code, 200)  # still signed in
        self.login('alice', password='another-long-pass')


class SingleSessionTests(VaultAPITestCase):
    """Only one session per username: the newest login wins."""

    def setUp(self):
        super().setUp()
        self.signup('alice')

    def test_new_login_ends_previous_session(self):
        first = self.login('alice')
        self.assertEqual(first.get('/api/files/').status_code, 200)
        second = self.login('alice')
        response = first.get('/api/files/')
        self.assertEqual(response.status_code, 401)
        self.assertEqual(response.json()['code'], 'session_replaced')
        # The first client is now fully signed out, not just refused once.
        self.assertEqual(first.get('/api/files/').status_code, 401)
        self.assertEqual(second.get('/api/files/').status_code, 200)

    def test_signup_session_replaced_by_login(self):
        signup_client = self.signup('bob')
        self.login('bob')
        self.assertEqual(signup_client.get('/api/auth/me/').status_code, 401)

    def test_other_users_unaffected(self):
        bob = self.signup('bob')
        self.login('alice')
        self.login('alice')
        self.assertEqual(bob.get('/api/files/').status_code, 200)

    def test_logout_then_login_elsewhere(self):
        first = self.login('alice')
        first.post('/api/auth/logout/')
        second = self.login('alice')
        self.assertEqual(second.get('/api/files/').status_code, 200)

    def test_three_devices_only_last_survives(self):
        clients = [self.login('alice') for _ in range(3)]
        codes = [c.get('/api/files/').status_code for c in clients]
        self.assertEqual(codes, [401, 401, 200])
