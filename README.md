# File Vault

A self-hosted, Dropbox-style file vault. It is built to run on a free Oracle Cloud Ampere VM and also runs on any x86_64 PC.

- **Chunked, deduplicated storage.** Every file is split into 4 MiB chunks, each identified by its SHA-256.
  - A chunk is stored once no matter how many files or users contain it.
  - Files are lists of references to chunks.
- **Resumable uploads.** The browser hashes chunks locally and sends only the ones the server asks for, three at a time with retries.
  - Pause, resume and cancel are supported.
  - An interrupted upload continues after a network drop, a tab close or a page reload.
- **Download cache.** The first download of a file assembles it into an encrypted cache file. Later downloads stream that one file, and HTTP `Range` requests are supported.
- **Accounts.**
  - Sign up and log in with session cookies and CSRF protection.
  - Rate limits apply to login and sign-up, and each user has a storage quota.
  - **One active session per user:** a new login signs out every other device.
- **Per-user data.** Every file, folder and upload belongs to one user. The API filters by owner, and **Postgres row-level security** enforces the same rule underneath it.
- **Folders.** Create, rename, move and recursively delete folders. Search covers every folder, and you can filter by type, size and date.
- **Encrypted at rest.** Chunks and cache files are encrypted with AES-256-GCM in authenticated 64 KiB blocks, and key rotation is supported.
- **Small footprint.** PostgreSQL 16 and Redis 7, plus one Django/gunicorn container that also serves the React app through WhiteNoise. Total memory is about 350 MB at idle.

## Contents

1. [Architecture](#architecture)
2. [Database choices](#database-choices)
3. [Setup on an Oracle Cloud Always Free VM](#setup-on-an-oracle-cloud-always-free-vm)
4. [Setup on a local PC (x86_64)](#setup-on-a-local-pc-x86_64)
5. [Configuration reference](#configuration-reference)
6. [Operations: admin, backups, upgrades, key rotation](#operations)
7. [Tests](#tests)
8. [API reference](#api-reference)
9. [Troubleshooting](#troubleshooting)

---

## Architecture

```
Browser ──HTTPS──> caddy (optional "tls" profile; automatic Let's Encrypt)    network: edge
                      │
                      └──> app: gunicorn + Django
                              ├─ WhiteNoise: the built React app + Django static files
                              ├─ /api/*: Django REST Framework (session auth)
                              └─ /data volume: chunks/  dlcache/  tmp/
                                   │                                        network: backend (internal)
                                   ├──> postgres:16  schema catalog (DB1), schema chunkstore (DB2)
                                   └──> redis:7      sessions cache, rate limits, locks, download-cache index
       worker (same image): every 10 min, expires stale uploads, garbage-collects chunks, trims the cache
```

**DB1, the user-facing catalog** (Postgres schema `catalog`) has these tables:
- `folder`, `file`
- `file_chunk`: the file → chunk references
- `upload_session`, `upload_session_chunk`

Every row has an owner, and row-level security is on.

**DB2, the chunk index** (Postgres schema `chunkstore`):
- `chunk(hash, size, stored_size, created_at, last_ref_at)`, one row per distinct chunk.
- The bytes live at `/data/chunks/ab/cd/<sha256>`, encrypted.

Both schemas live in one Postgres database. The references are real foreign keys and every write commits atomically, so DB1 and DB2 cannot drift apart.

### Upload flow (chunk check → reference or store)

```
browser                                        server
───────                                        ──────
hash each 4 MiB chunk (SHA-256, WebAssembly)
POST /api/uploads/ {name,size,chunk_hashes}  → check quota; open upload session
                                             ← {id, missing:[indexes]}
     missing = chunks THIS user doesn't already hold
PUT  /api/uploads/{id}/chunks/{i}  (raw bytes, x3 in parallel, retried)
                                             → hash while encrypting to a temp file
                                               hash ≠ manifest  → 422
                                               chunk row exists → drop the temp file (duplicate not stored)
                                               new chunk        → move file into place, INSERT chunk row (DB2)
                                               pin chunk to the session
POST /api/uploads/{id}/complete/             → lock chunks, create file + file_chunk refs (DB1)
                                             ← file
```

**Resume.** `GET /api/uploads/{id}/` returns the indexes still missing. The browser keeps `{upload id, chunk hashes}` in localStorage under user + folder + name + size + mtime. Picking the same file again continues the upload without re-hashing it.

**Why other users' chunks are still uploaded.** If the server told a client "already have it" for content held by *another* user:
- anyone who knew a file's hashes could claim that file, which is the classic "Dropship" attack;
- anyone could probe whether some content exists on the server.

So the skip list covers only chunks the same user already holds. Across users, deduplication still happens on the server: the bytes are hashed, found to exist, and discarded instead of stored twice.

### Download flow (cache keyed by user and file)

- **Lookup.** Redis maps `dl:u:{user_id}:{file_id}` to the content hash. The cached copy lives at `/data/dlcache/<content_hash>`, so identical files of different users share one copy.
- **Hit.** The server decrypts one sequential file. A `Range` request seeks straight to the right 64 KiB block.
- **Miss.** The chunks are streamed in order. The request that holds the assembly lock (`SET NX` in Redis) also writes the cache entry as it streams. Other requests at the same moment stream from the chunks without waiting.
- **Eviction.** The worker evicts least-recently-used entries above `DLCACHE_MAX_BYTES` and drops entries whose content no file uses any more. If Redis loses its data, the index is rebuilt from disk.

### WhiteNoise

WhiteNoise serves the compiled React app (`/`, `/static/...`, with immutable cache headers for hashed assets) and Django's own static files (`/django-static/...`).

WhiteNoise cannot serve user files: it indexes a fixed set of files at startup and has no authentication. Downloads therefore go through an authenticated streaming Django view, which reads the disk cache described above. Serving the SPA from Django also removes the old Node proxy container.

### Deletion and garbage collection

- Deleting a file removes its references at once and gives back the quota.
- The worker deletes a chunk only when no file and no open upload references it, and only after a 1-hour grace period.
- GC takes `FOR UPDATE SKIP LOCKED` on the chunk rows. Uploads that are finishing take `FOR SHARE` on the same rows, so the two serialize. The test suite races GC against live uploads to check this.

---

## Database choices

The constraints: free, small CPU and RAM footprint, multi-arch (arm64 and amd64), and production-grade concurrency.

| Need | Choice | Why |
|---|---|---|
| Catalog (DB1) + chunk index (DB2) | **PostgreSQL 16** (`postgres:16-alpine`) | MVCC with row locks (`FOR SHARE`, `FOR UPDATE SKIP LOCKED`), `INSERT … ON CONFLICT` for chunk upserts, row-level security for per-user isolation, `pg_trgm` for indexed substring search. Tuned to `shared_buffers=256MB`, it idles at about 50 MB. |
| Sessions, rate limits, locks, cache index | **Redis 7** (`redis:7-alpine`) | Capped at 128 MB with `volatile-lru`, about 5 MB at idle. Sessions use Django's `cached_db` engine, so they survive a Redis loss. |
| Chunk bytes | Local disk volume | Fast, free, and nothing extra to run. Oracle's Always Free tier includes 200 GB of block storage. |

Both are official images published for linux/amd64 and linux/arm64, so the same compose file runs on the Ampere VM and on a PC.

Hosted free tiers also work if you'd rather not run databases on the VM:
- Point `DATABASE_URL` / `MIGRATE_DATABASE_URL` at a managed Postgres such as Neon or Supabase.
- Point `REDIS_URL` at a managed Redis such as Upstash.
- Remove those services from the compose file.

Expect extra latency per request, and some free tiers pause when idle.

**Memory budget on the 2 OCPU / 12 GB VM** (compose `mem_limit`s):

| Service | Limit | Idle usage |
|---|---|---|
| postgres | 1 GB | ~50 MB |
| redis | 192 MB | ~5 MB |
| app | 1 GB | ~200 MB |
| worker | 256 MB | ~50 MB |
| caddy | 128 MB | ~15 MB |

The rest of the RAM goes to the page cache for chunks.

---

## Setup on an Oracle Cloud Always Free VM

The examples assume Ubuntu 24.04 (aarch64) on `VM.Standard.A1.Flex` with 2 OCPU and 12 GB.

### 1. Create the VM

1. In the OCI console, go to **Compute → Instances → Create instance**.
2. Choose the image **Canonical Ubuntu 24.04** and the shape **Ampere VM.Standard.A1.Flex** with 2 OCPUs and 12 GB memory.
3. Add your SSH public key. Keep the default boot volume (50 GB), or raise it; Always Free covers 200 GB in total.
4. Optionally, under **Storage → Block volumes**, create a volume (for example 100 GB), attach it to the instance as paravirtualized, and mount it (step 4).
5. Open the ports in **Networking → Virtual cloud network → Security list → Add ingress rules**:
   - TCP 80 and TCP 443 from `0.0.0.0/0`, for HTTPS with Caddy;
   - or TCP 8000 if you will test over plain HTTP first.

### 2. Open the same ports in the VM's own firewall

Oracle's Ubuntu images ship with `iptables` rules that reject everything except SSH. This step is easy to miss.

```bash
sudo iptables -I INPUT 6 -m state --state NEW -p tcp --dport 80 -j ACCEPT
sudo iptables -I INPUT 6 -m state --state NEW -p tcp --dport 443 -j ACCEPT
sudo iptables -I INPUT 6 -m state --state NEW -p udp --dport 443 -j ACCEPT
# optional, plain-HTTP testing only:
# sudo iptables -I INPUT 6 -m state --state NEW -p tcp --dport 8000 -j ACCEPT
sudo netfilter-persistent save
```

### 3. Install Docker Engine and the compose plugin

```bash
sudo apt-get update
sudo apt-get install -y ca-certificates curl git
sudo install -m 0755 -d /etc/apt/keyrings
sudo curl -fsSL https://download.docker.com/linux/ubuntu/gpg -o /etc/apt/keyrings/docker.asc
echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.asc] \
  https://download.docker.com/linux/ubuntu $(. /etc/os-release && echo $VERSION_CODENAME) stable" \
  | sudo tee /etc/apt/sources.list.d/docker.list
sudo apt-get update
sudo apt-get install -y docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
sudo usermod -aG docker $USER && newgrp docker
docker compose version
```

Add a swap file as a safety net:

```bash
sudo fallocate -l 4G /swapfile && sudo chmod 600 /swapfile && sudo mkswap /swapfile && sudo swapon /swapfile
echo '/swapfile none swap sw 0 0' | sudo tee -a /etc/fstab
```

### 4. (Optional) Keep data on the block volume

```bash
lsblk                                   # find the new disk, e.g. /dev/sdb
sudo mkfs.ext4 /dev/sdb
sudo mkdir -p /srv/vault
echo '/dev/sdb /srv/vault ext4 defaults,_netdev,nofail 0 2' | sudo tee -a /etc/fstab
sudo mount -a
# Put Docker's data (images and volumes) on it:
sudo systemctl stop docker
echo '{ "data-root": "/srv/vault/docker" }' | sudo tee /etc/docker/daemon.json
sudo systemctl start docker
```

### 5. Get the code and create `.env`

```bash
git clone <your repo url> filevault && cd filevault
cp .env.example .env
# Fill in the secrets:
sed -i "s|^DJANGO_SECRET_KEY=.*|DJANGO_SECRET_KEY=$(openssl rand -hex 32)|" .env
sed -i "s|^FILE_ENCRYPTION_KEY=.*|FILE_ENCRYPTION_KEY=$(openssl rand -base64 32)|" .env
for v in POSTGRES_PASSWORD VAULT_OWNER_PASSWORD VAULT_APP_PASSWORD REDIS_PASSWORD; do
  sed -i "s|^$v=.*|$v=$(openssl rand -hex 24)|" .env
done
chmod 600 .env
```

> **Back up `FILE_ENCRYPTION_KEY`** somewhere safe, such as a password manager. Without it, the stored files cannot be decrypted.

### 6a. Start with HTTPS (recommended; needs a domain)

Any domain works. The steps below use a free [deSEC](https://desec.io) `dedyn.io` name, written here as `<yourname>.dedyn.io`, with the app on the subdomain `filevault.<yourname>.dedyn.io`. Substitute your own name everywhere.

1. **Give the VM a stable IP.** In the OCI console, open the instance's VNIC → **IPv4 addresses** → edit the public IP and switch it to a **reserved** public IP (free in Always Free). An ephemeral IP can change if the instance is recreated, and the DNS record would then point nowhere.
2. **Create the DNS record.** Sign in at [desec.io](https://desec.io), open the `<yourname>.dedyn.io` domain and add a record set:
   - Type `A`, Subname `filevault`, Value: the VM's public IP, TTL: the minimum offered (3600 is fine).
   - Optional: also add `A` for subname `www.filevault` (same IP) if you want the `www.` name to work too (see step 3).

   Because `dedyn.io` is on the Public Suffix List, `<yourname>.dedyn.io` counts as your own registered domain, so Let's Encrypt issues certificates for any name under it. No DNS-01 plugin or API token is needed: Caddy uses the HTTP-01 challenge on port 80.

   Check that it resolves before going on (it can take a few minutes):

   ```bash
   dig +short filevault.<yourname>.dedyn.io     # must print the VM's public IP
   ```

3. Set these in `.env`:

```dotenv
DOMAIN=filevault.<yourname>.dedyn.io
DJANGO_ALLOWED_HOSTS=filevault.<yourname>.dedyn.io
DJANGO_CSRF_TRUSTED_ORIGINS=https://filevault.<yourname>.dedyn.io
DJANGO_SECURE_COOKIES=true
DJANGO_BEHIND_TLS_PROXY=true
TRUSTED_PROXY_COUNT=1
APP_BIND=127.0.0.1
```

   To serve both names, list them comma-separated in every one of those three variables, for example `DOMAIN=filevault.<yourname>.dedyn.io, www.filevault.<yourname>.dedyn.io` and `DJANGO_CSRF_TRUSTED_ORIGINS=https://filevault.<yourname>.dedyn.io,https://www.filevault.<yourname>.dedyn.io`. Caddy gets a certificate for each.

4. Start the stack. Ports 80 and 443 must be open in both the security list (step 1) and `iptables` (step 2), or certificate issuance fails.

```bash
docker compose --profile tls up -d --build    # builds natively on arm64; the first build takes a few minutes
docker compose ps                             # all services should be "healthy" or "running"
docker compose logs -f caddy                  # wait for "certificate obtained successfully"
```

5. Open `https://filevault.<yourname>.dedyn.io` and create your account.

### 6b. Or start over plain HTTP (testing only)

Set `APP_BIND=0.0.0.0` in `.env`, run `docker compose up -d --build`, and open `http://<vm-ip>:8000`.

Passwords and session cookies then cross the internet unencrypted, so switch to 6a before real use.

### 7. Lock down sign-ups (optional)

Sign-up is open but rate-limited (`THROTTLE_SIGNUP_IP`, default 10 per hour per IP), and every account has a quota (`DEFAULT_USER_QUOTA`).

To close sign-ups after creating your accounts, set `SIGNUP_ENABLED=false` and run `docker compose up -d`.

### 8. Host other apps on the same VM (optional)

Caddy owns ports 80 and 443 but can front any number of apps, one subdomain each, each with its own certificate. No extra firewall ports are needed.

1. Add a DNS `A` record for the new name (e.g. subname `otherapp` in deSEC) pointing at the VM.
2. Copy the sample and edit the name and upstream:

   ```bash
   cp deploy/caddy/sites/example.caddy.sample deploy/caddy/sites/otherapp.caddy
   ```

   The upstream is either a container on the `filevault_edge` network (`reverse_proxy otherapp:3000`) or a process on the VM itself (`reverse_proxy host.docker.internal:3001`, listening on the Docker bridge, not only `127.0.0.1`).
3. Reload Caddy:

   ```bash
   docker compose exec caddy caddy reload --config /etc/caddy/Caddyfile
   ```

`deploy/caddy/sites/*.caddy` is git-ignored, so `git pull` never touches your per-server sites.

---

## Setup on a local PC (x86_64)

Install Docker Desktop on Windows or macOS, or Docker Engine on Linux, then:

```bash
cp .env.example .env     # fill in the secrets as in step 5 above (Git Bash or WSL on Windows)
docker compose up -d --build
```

open http://127.0.0.1:8000


### Development without Docker for the app

Postgres and Redis still run in containers:

```bash
docker run -d --name fv-pg -p 127.0.0.1:5432:5432 -e POSTGRES_PASSWORD=pw \
  -e VAULT_OWNER_PASSWORD=owner -e VAULT_APP_PASSWORD=app -e VAULT_OWNER_CREATEDB=true \
  -v "$PWD/deploy/postgres/initdb:/docker-entrypoint-initdb.d:ro" postgres:16-alpine
docker run -d --name fv-redis -p 127.0.0.1:6379:6379 redis:7-alpine

cd backend && python3 -m venv .venv && . .venv/bin/activate && pip install -r requirements-dev.txt
export DJANGO_DEBUG=true DATABASE_URL=postgres://vault_owner:owner@127.0.0.1:5432/vault REDIS_URL=redis://127.0.0.1:6379/0
python manage.py migrate
DATABASE_URL=postgres://vault_app:app@127.0.0.1:5432/vault python manage.py runserver   # run as the RLS role

cd ../frontend && npm install --legacy-peer-deps && npm start   # http://localhost:3000, /api proxied to :8000
```

### Building for both architectures from one machine

Optional. You can push to a registry and pull on the VM:

```bash
docker buildx create --use
docker buildx build --platform linux/amd64,linux/arm64 -f backend/Dockerfile --target app \
  -t <registry>/filevault-app:latest --push .
```

---

## Configuration reference

All settings are environment variables, read from `.env` by compose.

| Variable | Default | Meaning |
|---|---|---|
| `DJANGO_SECRET_KEY` | **required** | Session signing key |
| `FILE_ENCRYPTION_KEY` | **required** | Base64 32-byte AES key for chunks and cache |
| `FILE_ENCRYPTION_OLD_KEYS` | empty | Retired keys that can still decrypt (comma-separated) |
| `POSTGRES_PASSWORD`, `VAULT_OWNER_PASSWORD`, `VAULT_APP_PASSWORD`, `REDIS_PASSWORD` | **required** | Database passwords. The owner role runs migrations and the worker; the app role is subject to RLS. |
| `APP_BIND` / `APP_PORT` | `127.0.0.1` / `8000` | Where the app's HTTP port is published |
| `DOMAIN` | `localhost` | Caddy's site address (tls profile), e.g. `filevault.<yourname>.dedyn.io` |
| `DJANGO_ALLOWED_HOSTS` | `*` | Host header allow-list |
| `DJANGO_CSRF_TRUSTED_ORIGINS` | empty | e.g. `https://filevault.<yourname>.dedyn.io` |
| `DJANGO_SECURE_COOKIES` | `false` | `true` behind HTTPS |
| `DJANGO_BEHIND_TLS_PROXY` | `false` | Trust `X-Forwarded-Proto` from Caddy |
| `TRUSTED_PROXY_COUNT` | `0` | `1` behind Caddy, so rate limits use the client IP |
| `SIGNUP_ENABLED` | `true` | Allow new accounts |
| `ADMIN_ENABLED` | `false` | Mount Django admin at `/admin/` |
| `DEFAULT_USER_QUOTA` | 500 MiB | Logical bytes per new user |
| `MAX_FILE_SIZE` | 500 MiB | Largest single file |
| `CHUNK_SIZE` | 4 MiB | Chunk size for new uploads |
| `DLCACHE_MAX_BYTES` | 10 GiB | Download cache budget |
| `STORAGE_MAX_USAGE_PERCENT` | `95` | Refuse new bytes when the data disk is this full (507) |
| `THROTTLE_LOGIN_IP`, `THROTTLE_LOGIN_USER`, `THROTTLE_SIGNUP_IP`, `THROTTLE_CHUNK_UPLOAD`, `THROTTLE_USER` | `10/min`, `20/hour`, `10/hour`, `1200/min`, `600/min` | Rate limits |
| `GUNICORN_WORKERS` / `GUNICORN_THREADS` | `3` / `8` | Request concurrency (24 threads) |
| `MAINTENANCE_INTERVAL` | `600` | Seconds between worker runs |

---

## Operations

**Make an admin (staff) account.** Staff users also see the global deduplication savings in the Storage panel.

```bash
docker compose exec app python manage.py createsuperuser
# or promote an existing user:
docker compose exec app python manage.py shell -c "from accounts.models import User; User.objects.filter(username='alice').update(is_staff=True, is_superuser=True)"
```

To use `/admin/`, set `ADMIN_ENABLED=true` and run `docker compose up -d`.

**Change a user's quota:**

```bash
docker compose exec app python manage.py shell -c "from accounts.models import User; User.objects.filter(username='alice').update(quota_bytes=20*1024**3)"
```

**Back up.** You need both the database and the data volume, plus your `.env`.

```bash
mkdir -p ~/backups && cd ~/backups
docker compose -f ~/filevault/docker-compose.yml exec -T postgres pg_dump -U postgres -Fc vault > vault-$(date +%F).dump
docker run --rm -v filevault_vaultdata:/data:ro -v "$PWD":/backup alpine \
  tar czf /backup/vaultdata-$(date +%F).tgz -C /data chunks        # dlcache/ is rebuildable, skip it
```

Run this from cron nightly and copy the results off the VM, for example to Oracle Object Storage (20 GB free) with `rclone`.

**Restore** onto a fresh stack:

```bash
docker compose up -d postgres redis
docker compose exec -T postgres pg_restore -U postgres -d vault --clean --if-exists < vault-YYYY-MM-DD.dump
docker run --rm -v filevault_vaultdata:/data -v "$PWD":/backup alpine tar xzf /backup/vaultdata-YYYY-MM-DD.tgz -C /data
docker compose up -d
```

**Upgrade.** Run `git pull && docker compose up -d --build` (add `--profile tls` if you use it). Migrations run automatically when the app starts.

**Rotate the encryption key.**
1. Move the current value of `FILE_ENCRYPTION_KEY` into `FILE_ENCRYPTION_OLD_KEYS`.
2. Set a new `FILE_ENCRYPTION_KEY`.
3. Run `docker compose up -d`.

New chunks use the new key and old chunks stay readable.

**Logs and resources:** `docker compose logs -f app worker` and `docker stats`.

**Maintenance on demand:** `docker compose exec worker python manage.py maintenance`.

---

## Tests

| Suite | What | Run |
|---|---|---|
| Backend (Django, 100 tests) | Auth, sign-up and login throttles, CSRF, newest-login-wins, per-user isolation including raw-SQL row-level-security checks, chunk protocol (dedup, resume, hash mismatch, length checks, idempotency, quota, expiry), downloads and cache (hits, Range, eviction, rescan, abandoned streams, corruption fallback), encryption (tamper, truncation, key rotation), GC races, maintenance | `docker compose -f docker-compose.test.yml run --rm --build tests` |
| Concurrency (inside the backend suite) | Real gunicorn (3×8 threads) running as the RLS role: 20 users uploading shared and unique content at once, cross-user probes, 8 tabs uploading the same file, GC running continuously during uploads and deletes, 10 simultaneous logins of one user, 12 simultaneous first downloads | Part of the above. Add `--exclude-tag concurrency` to skip it. |
| Frontend (Jest, 71 tests) | API client (CSRF, 401 handling), chunked uploader (skips, resume, retries, 409 re-send, pause), hashing, auth pages and route guards, file browser, upload queue UI, stats, filters | `cd frontend && npm test` |
| End-to-end (Playwright, 13 tests) | A fresh Docker stack on :8800 in a real browser: sign-up/login/logout, wrong password, newest login wins across two browsers, upload and download byte-for-byte, folders, search, pause → reload → resume sending only the missing chunks, dedup re-upload sends 0 chunks, isolation between users, five users uploading at once | `cd frontend && npx playwright test` |
| All, with an HTML/JUnit report in `test_reports/` | | `python3 run_tests.py` (`--fast`, `--skip-e2e`) |

The test stack runs Postgres and Redis on tmpfs and is removed with `docker compose -f docker-compose.test.yml down -v`.

**Load testing:**

```bash
pip install locust
locust -f backend/locustfile.py --host http://127.0.0.1:8000
```

Raise `THROTTLE_SIGNUP_IP` and `THROTTLE_LOGIN_IP` for large runs.

---

## API reference

Every endpoint is under `/api/`.

- **Authentication:** a session cookie. Requests that change data send `X-CSRFToken` with the value of the `csrftoken` cookie. `GET /api/auth/me/` sets that cookie.
- **Errors:** JSON with `detail`, and a `code` where one applies.

| Method | Path | Notes |
|---|---|---|
| GET | `/auth/me/` | Current user, quota, limits and root folder id; 401 when signed out |
| POST | `/auth/signup/` | `{username, password}`: creates the account and signs in (201) |
| POST | `/auth/login/` | `{username, password}`: ends the user's other session |
| POST | `/auth/logout/` | |
| POST | `/auth/password/` | `{current_password, new_password}` |
| GET | `/folders/?parent=<id>` | Child folders (root by default); `?all=1` returns every folder |
| POST | `/folders/` | `{name, parent?}`. A name clash returns 409. |
| GET / PATCH / DELETE | `/folders/<id>/` | Detail with breadcrumb `path`; rename/move `{name?, parent?}`; recursive delete |
| GET | `/files/` | `folder`, `search`, `file_type` (comma list), `min_size`, `max_size`, `uploaded_after`, `uploaded_before`, `ordering` (`uploaded_at`, `size`, `name`, `-…`), `page`, `page_size` |
| GET / PATCH / DELETE | `/files/<id>/` | Rename/move `{name?, folder?}` |
| GET | `/files/<id>/download/` | Streams the file. Supports `Range`. Response header `X-Vault-Cache: hit\|miss`. |
| GET | `/files/stats/` | `file_count`, `folder_count`, `used_bytes`, `quota_bytes` (+ `global` dedup stats for staff) |
| GET | `/files/types/` | The user's distinct file types |
| GET | `/uploads/` | Open uploads (to resume) |
| POST | `/uploads/` | `{name, size, chunk_size, chunk_hashes[], folder?, file_type?}`. Returns 201 `{id, missing[], …}`. Returns 507 when over quota or the disk is full. |
| GET / DELETE | `/uploads/<id>/` | Status with `missing[]` / abort |
| PUT | `/uploads/<id>/chunks/<i>/` | Raw body of exactly that chunk's length. Errors: 422 hash mismatch, 413 or 400 wrong length, 410 expired. |
| POST | `/uploads/<id>/complete/` | Returns 201 with the file. 409 with `missing[]` if chunks are absent. Idempotent. |
| GET | `/health/` | Postgres, Redis and storage checks (200/503) |

---

## Troubleshooting

- **`password authentication failed for user "vault_owner"`.** The Postgres volume was created with different passwords. Postgres only runs `deploy/postgres/initdb/` on an empty volume, so the `db-roles` one-shot service resets the role passwords from `.env` on every `docker compose up`. Run `docker compose up -d` again and check `docker compose logs db-roles`.
- **`docker compose` says a variable must be set.** `.env` is missing a required secret. See step 5.
- **The VM page doesn't load.**
  - Check both the VCN security list and the instance's `iptables` (step 2).
  - Check `docker compose ps` and `docker compose logs app`.
- **Login returns 403 "CSRF verification failed" over HTTPS.** Set `DJANGO_CSRF_TRUSTED_ORIGINS=https://filevault.<yourname>.dedyn.io` (your `DOMAIN`, with `https://`), `DJANGO_BEHIND_TLS_PROXY=true` and `DJANGO_SECURE_COOKIES=true`.
- **Everyone gets rate-limited together behind Caddy.** Set `TRUSTED_PROXY_COUNT=1`.
- **"You signed in on another device".** This is expected: each username may be signed in on one device at a time.
- **Uploads fail with 507.** The user is over quota, or the data disk is above `STORAGE_MAX_USAGE_PERCENT`.
- **Slow first build on the VM.** `npm ci` and the pip installs run natively on arm64. Later builds use the layer cache.

## Repository layout

```
backend/
  core/         settings, URLs (Django 5.2)
  accounts/     user model (quota, active session), signup/login/logout, single-session middleware, throttles
  chunkstore/   DB2: Chunk model, encrypted chunk files (store.py), AES-GCM streams (crypto.py), GC (gc.py)
  vault/        DB1: folders, files, upload sessions; upload protocol, downloads + cache, RLS middleware,
                maintenance command, SPA serving
  Dockerfile    multi-stage: builds the React app, then the Django image (amd64 + arm64)
  start.sh      entrypoint: web | worker | migrate
frontend/       React 18 + TypeScript SPA (router, auth pages, uploader, file browser), Jest and Playwright tests
deploy/         Postgres role/DB bootstrap, Caddyfile (+ caddy/sites/ for extra apps)
docker-compose.yml        production stack;  docker-compose.test.yml  backend test stack
```
