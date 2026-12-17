"""
Django settings for the file vault.

Every deployment-specific value comes from an environment variable (see the
root .env.example). Postgres and Redis are required; there is no SQLite
fallback.
"""
import os
from pathlib import Path

import dj_database_url
from django.core.exceptions import ImproperlyConfigured

BASE_DIR = Path(__file__).resolve().parent.parent


def env(name, default=None):
    return os.environ.get(name, default)


def env_bool(name, default=False):
    value = os.environ.get(name)
    if value is None or value == '':
        return default
    return value.strip().lower() in ('1', 'true', 'yes', 'on')


def env_int(name, default):
    value = os.environ.get(name)
    return int(value) if value not in (None, '') else default


def env_list(name, default=''):
    return [item.strip() for item in os.environ.get(name, default).split(',') if item.strip()]


DEBUG = env_bool('DJANGO_DEBUG', False)
TESTING = env_bool('DJANGO_TESTING', False)

SECRET_KEY = env('DJANGO_SECRET_KEY', '')
if not SECRET_KEY:
    if DEBUG or TESTING:
        SECRET_KEY = 'django-insecure-dev-only-key'
    else:
        raise ImproperlyConfigured('DJANGO_SECRET_KEY must be set when DJANGO_DEBUG is off.')

ALLOWED_HOSTS = env_list('DJANGO_ALLOWED_HOSTS', '*')
# The container healthcheck calls http://127.0.0.1:8000 from inside; keep it
# working when ALLOWED_HOSTS is restricted to the public domain.
if '*' not in ALLOWED_HOSTS:
    ALLOWED_HOSTS += ['127.0.0.1', 'localhost']
CSRF_TRUSTED_ORIGINS = env_list('DJANGO_CSRF_TRUSTED_ORIGINS')

INSTALLED_APPS = [
    'django.contrib.admin',
    'django.contrib.auth',
    'django.contrib.contenttypes',
    'django.contrib.sessions',
    'django.contrib.messages',
    'django.contrib.staticfiles',
    'django.contrib.postgres',
    'rest_framework',
    'django_filters',
    'accounts',
    'chunkstore',
    'vault',
]

MIDDLEWARE = [
    # Outermost, so WhiteNoise responses (the SPA) get security headers too.
    'vault.middleware.SecurityHeadersMiddleware',
    'django.middleware.security.SecurityMiddleware',
    'whitenoise.middleware.WhiteNoiseMiddleware',
    'django.contrib.sessions.middleware.SessionMiddleware',
    'django.middleware.common.CommonMiddleware',
    'django.middleware.csrf.CsrfViewMiddleware',
    'django.contrib.auth.middleware.AuthenticationMiddleware',
    'accounts.middleware.SingleSessionMiddleware',
    'vault.middleware.RLSContextMiddleware',
    'django.contrib.messages.middleware.MessageMiddleware',
    'django.middleware.clickjacking.XFrameOptionsMiddleware',
]

ROOT_URLCONF = 'core.urls'

TEMPLATES = [
    {
        'BACKEND': 'django.template.backends.django.DjangoTemplates',
        'DIRS': [],
        'APP_DIRS': True,
        'OPTIONS': {
            'context_processors': [
                'django.template.context_processors.debug',
                'django.template.context_processors.request',
                'django.contrib.auth.context_processors.auth',
                'django.contrib.messages.context_processors.messages',
            ],
        },
    },
]

WSGI_APPLICATION = 'core.wsgi.application'

# ---------------------------------------------------------------------------
# Database: PostgreSQL. DATABASE_URL is the runtime role (vault_app, subject
# to row-level security). Migrations and the maintenance worker run with
# DATABASE_URL set to the owner role instead (see start.sh).
# ---------------------------------------------------------------------------
DATABASE_URL = env('DATABASE_URL', 'postgres://vault_owner:vault_owner@localhost:5432/vault')
DATABASES = {
    'default': dj_database_url.parse(
        DATABASE_URL,
        conn_max_age=env_int('DB_CONN_MAX_AGE', 60),
        conn_health_checks=True,
    ),
}
DATABASES['default'].setdefault('OPTIONS', {})
DATABASES['default']['OPTIONS'].setdefault('connect_timeout', 5)
if env('DB_TEST_NAME'):
    DATABASES['default']['TEST'] = {'NAME': env('DB_TEST_NAME')}

# Name of the runtime role that gets table privileges after each migrate.
DB_APP_ROLE = env('DB_APP_ROLE', 'vault_app')

# ---------------------------------------------------------------------------
# Redis: cache, sessions (cached_db), throttles, locks, download-cache index.
# ---------------------------------------------------------------------------
REDIS_URL = env('REDIS_URL', 'redis://localhost:6379/0')
CACHES = {
    'default': {
        'BACKEND': 'django.core.cache.backends.redis.RedisCache',
        'LOCATION': REDIS_URL,
        'KEY_PREFIX': env('CACHE_KEY_PREFIX', 'vault'),
        'TIMEOUT': 300,
    },
}

AUTH_USER_MODEL = 'accounts.User'

SESSION_ENGINE = 'django.contrib.sessions.backends.cached_db'
SESSION_COOKIE_AGE = env_int('SESSION_COOKIE_AGE', 14 * 24 * 3600)
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = 'Lax'
# Turn on when the site is served over HTTPS (the Caddy "tls" profile).
SECURE_COOKIES = env_bool('DJANGO_SECURE_COOKIES', False)
SESSION_COOKIE_SECURE = SECURE_COOKIES
CSRF_COOKIE_SECURE = SECURE_COOKIES
CSRF_COOKIE_HTTPONLY = False  # the SPA reads it to send X-CSRFToken
CSRF_COOKIE_SAMESITE = 'Lax'
SECURE_PROXY_SSL_HEADER = ('HTTP_X_FORWARDED_PROTO', 'https') if env_bool('DJANGO_BEHIND_TLS_PROXY', False) else None
SECURE_CONTENT_TYPE_NOSNIFF = True
SECURE_REFERRER_POLICY = 'same-origin'
X_FRAME_OPTIONS = 'DENY'

AUTH_PASSWORD_VALIDATORS = [
    {'NAME': 'django.contrib.auth.password_validation.UserAttributeSimilarityValidator'},
    {'NAME': 'django.contrib.auth.password_validation.MinimumLengthValidator', 'OPTIONS': {'min_length': 8}},
    {'NAME': 'django.contrib.auth.password_validation.CommonPasswordValidator'},
    {'NAME': 'django.contrib.auth.password_validation.NumericPasswordValidator'},
]

LANGUAGE_CODE = 'en-us'
TIME_ZONE = 'UTC'
USE_I18N = True
USE_TZ = True

# ---------------------------------------------------------------------------
# Static files. WhiteNoise serves Django's own static files under
# /django-static/ and the built React app (FRONTEND_BUILD_DIR) at the site
# root; the SPA's hashed assets live under /static/.
# ---------------------------------------------------------------------------
STATIC_URL = '/django-static/'
STATIC_ROOT = os.path.join(BASE_DIR, 'staticfiles')
STORAGES = {
    'default': {'BACKEND': 'django.core.files.storage.FileSystemStorage'},
    'staticfiles': {'BACKEND': 'whitenoise.storage.CompressedManifestStaticFilesStorage'},
}
FRONTEND_BUILD_DIR = env('FRONTEND_BUILD_DIR', os.path.join(BASE_DIR, 'frontend_build'))
WHITENOISE_ROOT = FRONTEND_BUILD_DIR if os.path.isdir(FRONTEND_BUILD_DIR) else None
WHITENOISE_INDEX_FILE = True
WHITENOISE_IMMUTABLE_FILE_TEST = r'^/static/.+\.[0-9a-f]{8,}\..+$|^/django-static/.+\.[0-9a-f]{12}\..+$'


def _whitenoise_headers(headers, path, url):
    # index.html must be revalidated so a new deploy is picked up at once;
    # hashed assets are marked immutable by WHITENOISE_IMMUTABLE_FILE_TEST.
    if url in ('/', '/index.html') or path.endswith('index.html'):
        headers['Cache-Control'] = 'no-cache'


WHITENOISE_ADD_HEADERS_FUNCTION = _whitenoise_headers

DEFAULT_AUTO_FIELD = 'django.db.models.BigAutoField'

# ---------------------------------------------------------------------------
# REST framework
# ---------------------------------------------------------------------------
REST_FRAMEWORK = {
    'EXCEPTION_HANDLER': 'vault.exceptions.exception_handler',
    'DEFAULT_AUTHENTICATION_CLASSES': ['accounts.authentication.VaultSessionAuthentication'],
    'DEFAULT_PERMISSION_CLASSES': ['rest_framework.permissions.IsAuthenticated'],
    'DEFAULT_PARSER_CLASSES': ['rest_framework.parsers.JSONParser'],
    'DEFAULT_RENDERER_CLASSES': ['rest_framework.renderers.JSONRenderer'],
    'DEFAULT_FILTER_BACKENDS': [
        'django_filters.rest_framework.DjangoFilterBackend',
        'rest_framework.filters.OrderingFilter',
    ],
    'DEFAULT_THROTTLE_CLASSES': ['accounts.throttles.UserDefaultThrottle'],
    'DEFAULT_PAGINATION_CLASS': 'vault.pagination.StandardPagination',
    'PAGE_SIZE': 50,
    # 0: trust REMOTE_ADDR only. Set to 1 behind Caddy so X-Forwarded-For
    # (appended by Caddy) identifies clients for throttling.
    'NUM_PROXIES': env_int('TRUSTED_PROXY_COUNT', 0),
}

# Rates per scope; read on every request so tests can override them.
VAULT_THROTTLE_RATES = {
    'login_ip': env('THROTTLE_LOGIN_IP', '10/min'),
    'login_user': env('THROTTLE_LOGIN_USER', '20/hour'),
    'signup_ip': env('THROTTLE_SIGNUP_IP', '10/hour'),
    'chunk_upload': env('THROTTLE_CHUNK_UPLOAD', '1200/min'),
    'user': env('THROTTLE_USER', '600/min'),
}

# ---------------------------------------------------------------------------
# Accounts
# ---------------------------------------------------------------------------
SIGNUP_ENABLED = env_bool('SIGNUP_ENABLED', True)
ADMIN_ENABLED = env_bool('ADMIN_ENABLED', False)
DEFAULT_USER_QUOTA = env_int('DEFAULT_USER_QUOTA', 500 * 1024 ** 2)

# ---------------------------------------------------------------------------
# Storage. All three directories must be on one filesystem so finished temp
# files can be moved into place atomically with os.replace().
# ---------------------------------------------------------------------------
VAULT_DATA_ROOT = env('VAULT_DATA_ROOT', os.path.join(BASE_DIR, 'vaultdata'))
CHUNK_ROOT = os.path.join(VAULT_DATA_ROOT, 'chunks')
DLCACHE_ROOT = os.path.join(VAULT_DATA_ROOT, 'dlcache')
UPLOAD_TMP = os.path.join(VAULT_DATA_ROOT, 'tmp')

CHUNK_SIZE = env_int('CHUNK_SIZE', 4 * 1024 * 1024)
MAX_FILE_SIZE = env_int('MAX_FILE_SIZE', 500 * 1024 ** 2)
MAX_NAME_LENGTH = 255
UPLOAD_SESSION_TTL = env_int('UPLOAD_SESSION_TTL', 24 * 3600)
CHUNK_GC_GRACE_SECONDS = env_int('CHUNK_GC_GRACE_SECONDS', 3600)
DLCACHE_MAX_BYTES = env_int('DLCACHE_MAX_BYTES', 10 * 1024 ** 3)
DLCACHE_KEY_TTL = env_int('DLCACHE_KEY_TTL', 7 * 24 * 3600)
# Refuse new bytes when the data disk is this full.
STORAGE_MAX_USAGE_PERCENT = float(env('STORAGE_MAX_USAGE_PERCENT', '95'))

# Request bodies: chunk PUTs are streamed and never read via request.body,
# but keep JSON bodies (upload manifests of up to ~1300 hashes) bounded.
DATA_UPLOAD_MAX_MEMORY_SIZE = 2 * 1024 * 1024
FILE_UPLOAD_MAX_MEMORY_SIZE = 2 * 1024 * 1024

# Encryption at rest (chunkstore/crypto.py): base64-encoded 32-byte key.
FILE_ENCRYPTION_KEY = env('FILE_ENCRYPTION_KEY', '')
FILE_ENCRYPTION_OLD_KEYS = env_list('FILE_ENCRYPTION_OLD_KEYS')
if not FILE_ENCRYPTION_KEY and not (DEBUG or TESTING):
    raise ImproperlyConfigured('FILE_ENCRYPTION_KEY must be set (openssl rand -base64 32).')

LOGGING = {
    'version': 1,
    'disable_existing_loggers': False,
    'formatters': {
        'plain': {'format': '%(asctime)s %(levelname)s %(name)s %(message)s'},
    },
    'handlers': {'console': {'class': 'logging.StreamHandler', 'formatter': 'plain'}},
    'root': {'handlers': ['console'], 'level': env('LOG_LEVEL', 'INFO')},
    'loggers': {
        'django.request': {'level': 'ERROR'},
    },
}

# JUnit XML output for run_tests.py.
TEST_OUTPUT_DIR = env('DJANGO_TEST_OUTPUT_DIR', '.')
TEST_OUTPUT_FILE_NAME = env('DJANGO_TEST_OUTPUT_FILE_NAME') or None
