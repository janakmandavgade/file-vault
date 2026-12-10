# File Vault backend

Django 5.2 + Django REST Framework on PostgreSQL 16 and Redis 7. The root
[README](../README.md) covers architecture, setup, configuration and the API.

## Apps

| App | Role |
|---|---|
| `accounts` | Custom user model (`used_bytes`, `quota_bytes`, `active_session_key`), signup/login/logout/password views, `SingleSessionMiddleware` (newest login wins), Redis-backed throttles, 401-returning session auth |
| `chunkstore` | DB2 (schema `chunkstore`): `Chunk` rows, encrypted chunk files (`store.py`), AES-256-GCM streams (`crypto.py`), garbage collection and orphan sweep (`gc.py`) |
| `vault` | DB1 (schema `catalog`): `Folder`, `File`, `FileChunk`, `UploadSession`, `UploadSessionChunk`; upload protocol (`uploads.py`), downloads (`downloads.py`) and the download cache (`dlcache.py`), RLS middleware, `maintenance` command, SPA fallback view |

## Database roles

`deploy/postgres/initdb/01-roles.sh` creates two roles:

- `vault_owner` owns the tables. Migrations and the worker run as this role.
- `vault_app` is used by gunicorn and has `NOBYPASSRLS`. Each API request sets `app.user_id`, and row-level security policies (migration `vault/0003`) limit it to that user's rows.

After every `migrate`, a `post_migrate` hook grants `vault_app` its table privileges.

## Commands

```bash
python manage.py migrate                 # as vault_owner
python manage.py maintenance             # one run: expire uploads, chunk GC, cache trim (--loop for the worker)
python manage.py test                    # needs Postgres + Redis; DJANGO_TESTING=true
python manage.py test --exclude-tag concurrency
```

The easiest way to run the tests is `docker compose -f docker-compose.test.yml run --rm --build tests` from the repo root.
