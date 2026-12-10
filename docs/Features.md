> **Note:** this document describes v1 (shared vault on SQLite, whole-file dedup, no accounts). For the current design see [System-Design.md](System-Design.md), [Flow.md](Flow.md) and the root README.

# File Vault features

This file lists every feature in the current build, checked against the source rather than the README. Each entry says what the feature does and where it lives (`path:line` or `path:function`).
Paths are relative to the repo root. `BE` = `backend/files/`, `FE` = `frontend/src/`, `E2E` = `frontend/e2e/`.

| Area | Highlights | Main code |
|---|---|---|
| Upload UI | Picker, drag and drop, 10MB client check, duplicate notice | `FE/components/FileUpload.tsx` |
| Storage savings UI | Four stat tiles with a skeleton | `FE/components/StorageStats.tsx` |
| Search & filters UI | Debounced search, type chips, size in KB (inclusive bounds), dates, ordering, clear | `FE/components/SearchFilters.tsx`, `FE/utils/format.ts`, `FE/App.tsx` |
| File list UI | Pagination, native downloads, per-row delete, notices, live polling | `FE/components/FileList.tsx`, `FE/index.tsx` |
| Frontend tests | 63 Jest/React Testing Library unit tests, 34 Playwright E2E tests | `FE/**/*.test.ts(x)`, `E2E/` |
| REST API | List/upload/retrieve/delete/download/stats/types, plus a health check | `BE/views.py` |
| Deduplication | SHA-256 content addressing, reference counting | `BE/services.py` |
| Filtering & search | django-filter + FTS5 trigram index | `BE/filters.py`, `migrations/0003` |
| Encryption at rest | AES-256-GCM chunked, key rotation, integrity check | `BE/crypto.py` |
| Capacity guard | 98% disk/quota threshold under `flock` | `BE/services.py:ensure_capacity` |
| Concurrency safety | Dedup race, delete row count, WAL, 503 Retry-After | `BE/services.py`, `BE/apps.py`, `BE/exceptions.py` |
| Maintenance | `cleanup_orphan_blobs`, `encrypt_blobs` | `BE/management/commands/` |
| Docker / multi-client | gunicorn + Node proxy, `/api/health/` healthcheck, same-origin `/api`, cached and pinned builds | `docker-compose.yml`, `frontend/server.js`, `backend/Dockerfile` |
| Load / E2E tooling | Locust with a one-command runner and committed reports (measured: about 700 req/s at saturation, 1,500 to 2,000 users sustainable, failures from 6,000 users); Playwright on an isolated compose project | `run_load_test.py`, `backend/locustfile.py`, `backend/locust_stepload.py`, `load-test-reports/`, `E2E/` |

---

## Frontend

React 18 + TypeScript + React Query v5 + Tailwind. The frontend has two test layers. Jest and React Testing Library unit tests run through `react-scripts test` (`npm test` for a single run, `npm run test:watch` to watch): 7 suites and 63 tests, about 1 minute on WSL `/mnt/d`. The Playwright E2E suite (34 tests) runs against the real Docker stack.

### Upload

| Feature | Description | Where |
|---|---|---|
| File picker | Hidden `sr-only` input inside a label ("Upload a file"). Disabled while an upload is in flight. | `FE/components/FileUpload.tsx:129-142` |
| Re-select same file | Clears `input.value` after selection so the same file can be picked again (for example to upload a duplicate on purpose). | `FileUpload.tsx:72` |
| Drag and drop zone | `onDragEnter/Over/Leave/Drop` handlers. `preventDefault` marks the zone as a valid target. | `FileUpload.tsx:75-93, 116-126` |
| Drop highlight | `dragActive` state toggles the border and background and the `data-drag-active` attribute. Leave events from child elements are ignored (`relatedTarget` check). | `FileUpload.tsx:80-83, 118-125` |
| Window-level drop guard | Global `dragover`/`drop` listeners cancel the browser's "open the file" navigation when a file lands outside the zone. | `FileUpload.tsx:25-35` |
| Multi-file notice | When several files are dropped, the first is used and the notice `Only one file at a time; using "<name>".` appears. | `FileUpload.tsx:91` |
| 10MB client-side check | `MAX_UPLOAD_SIZE` mirrors the backend. An oversized file is refused before any request, with `File is X; the limit is 10.00 MB.` | `FileUpload.tsx:9, 55-64` |
| Real filename sent separately | The file part is named `upload` and the real name goes in a `filename` field. This avoids Django's 255-char truncation and the 1024-byte part-header limit. | `FE/services/fileService.ts:27-40` |
| Upload button state | Disabled with no file selected or while pending. Shows a spinner and "Uploading..." while pending. | `FileUpload.tsx:174-210` |
| Duplicate notice | After a successful upload, shows `Duplicate detected: … only a reference was stored (saved X)` (green) or `Uploaded "<name>".` | `FileUpload.tsx:158-168` |
| Server error messages | Shows the first of `file[0]`, `filename[0]` or `detail` from the DRF response (for example the size limit, a filename that is too long, or 507), with a generic fallback. | `FileUpload.tsx:47-52` |
| Cache invalidation | A successful upload invalidates `files`, `file-stats` and `file-types` (`FILE_QUERY_KEYS`) and resets to page 1. | `FileUpload.tsx:39-46`, `fileService.ts:63`, `App.tsx:34` |

### Storage savings

| Feature | Description | Where |
|---|---|---|
| Stat tiles | Saved (bytes and % of uploaded, green when > 0), Stored on disk (with the unique count), Total uploaded (with the file count), Duplicates. | `FE/components/StorageStats.tsx:40-52` |
| Skeleton tiles | While loading, renders the same four tiles with "—"/"Loading…" (`aria-busy`), so the layout does not shift. | `StorageStats.tsx:33-39` |
| Byte formatting | `formatBytes`: B/KB/MB/GB/TB with 2 decimals (0 for bytes). | `FE/utils/format.ts:3-8` |

### Search & filters

| Feature | Description | Where |
|---|---|---|
| Filename search | `type="search"` input, `maxLength=10000` client-side (matches the server limit), trimmed before sending. | `FE/components/SearchFilters.tsx:87-95`, `fileService.ts:17` |
| Debounce | All filter state is debounced 300 ms before querying (search and size typing). | `FE/hooks/useDebounce.ts`, `FE/App.tsx:13` |
| File-type chips | Toggle buttons (`aria-pressed`) built from `GET /files/types/`. Multi-select is sent as a comma-separated list. Shows a placeholder when there are no types. | `SearchFilters.tsx:37-40, 54-59, 182-207`, `fileService.ts:18` |
| Size range (KB) | Min/max number inputs keep the raw text (so `1.` is not rewritten) and convert KB to bytes with `minKbToBytes`/`maxKbToBytes`. When the byte bounds cross, an inline error reads "Min size is larger than max size." if the typed min is larger, or "No whole-byte file size fits this range." if equal typed values round apart (for example 0.1 to 0.1). Typed min == max is otherwise allowed. | `SearchFilters.tsx:33-35, 42-45, 61-62, 98-136` |
| Inclusive size bounds | The backend bounds are inclusive (`size >= min_size`, `size <= max_size`) and files have whole-byte sizes, so the min rounds up (`Math.ceil(kb*1024)`) and the max rounds down (`Math.floor(kb*1024)`). A typed bound never lets in a file outside it: 0.1 KB is 102.4 bytes, so a min becomes 103 and a max 102. | `FE/utils/format.ts:10-27` (`minKbToBytes`, `maxKbToBytes`) |
| Date range | "Uploaded between" date inputs. `max` = today (local), the from-date's `max` = the to-date, the to-date's `min` = the from-date. Shows an inline error when start > end. | `SearchFilters.tsx:138-161` |
| Future-date clamping | `todayLocal()` (local time, since UTC `toISOString` can be a day off). Typed dates later than today snap to today. | `SearchFilters.tsx:25-30, 49-52` |
| Ordering | Newest/Oldest, Largest/Smallest, Name A–Z/Z–A. | `SearchFilters.tsx:13-20, 163-179` |
| Combined filters | Every filter can be combined. Only filters that are set are sent (`toParams`). | `fileService.ts:15-24` |
| Clear filters | Button shown only when filters differ from `DEFAULT_FILTERS`. It resets everything, including the size text boxes. | `SearchFilters.tsx:42-45, 65, 74-82`, `FE/types/file.ts:36-42` |
| Reset to page 1 | Any filter change resets pagination. | `App.tsx:15-18` |

### File list

| Feature | Description | Where |
|---|---|---|
| List rows | Name, a "Duplicate" badge (with tooltip) when `is_duplicate`, MIME type, size, local upload time. | `FE/components/FileList.tsx:202-225` |
| Count header | "N file(s)" plus " match" when filters are active. Dimmed while placeholder data shows. Rendered in every state to avoid layout shift. | `FileList.tsx:100-109` |
| Pagination | 20 per page (`PAGE_SIZE`), Previous/Next driven by the API's `previous`/`next`, "Page X of Y". Hidden when there is a single page. | `FileList.tsx:96-98, 255-275`, `fileService.ts:8` |
| Keep previous data | `placeholderData: keepPreviousData`, so the old page stays visible (dimmed) while the next loads. Background polls do not flicker. | `FileList.tsx:36-40, 200` |
| Vanished page goes to page 1 | When another user's deletes make the current page 404, the list jumps to page 1. | `FileList.tsx:42-46` |
| Step back after last delete | Deleting the only row on a page after the first moves to the previous page. | `FileList.tsx:53-56` |
| Native download links | `<a href={download_url} download>` with no blob or JS buffering, so browsers do not throttle repeated downloads. | `FileList.tsx:232-239` |
| Per-row pending state | A `Set` of pending keys disables only the row being deleted, so other rows stay usable. | `FileList.tsx:63-76, 242` |
| Delete and "already deleted" notice | A 404 on delete shows an amber `role="status"` notice ("…already deleted, possibly by another user. The list has been refreshed."). Other errors show a red notice. Both can be dismissed. The list refreshes immediately (`onSettled` invalidation). | `FileList.tsx:51-61, 78-93, 176-188` |
| DRF error messages | A 400 on list shows the first field error (for example `max_size must be…` or `Date cannot be in the future.`), with a generic fallback. | `FileList.tsx:10-14, 136-166` |
| Empty states | "No files / Get started…" or "No matching files / Try adjusting…". | `FileList.tsx:189-198` |
| Long-name truncation in notices | Names over 80 chars are shortened to 77 + "..." in notices. Rows use CSS `truncate`. | `FileList.tsx:16` |
| Skeleton loader | Two pulse rows sized like real rows (icon and three 20 px lines), `aria-busy`. | `FileList.tsx:111-134` |

### Live updates, accessibility, build, tests

| Feature | Description | Where |
|---|---|---|
| Polling every 5 s | `refetchInterval` = `staleTime` = `REFRESH_INTERVAL_MS` (5000). Polling pauses in hidden tabs (no `refetchIntervalInBackground`). | `FE/index.tsx:9-19`, `fileService.ts:12` |
| Refetch on focus | `refetchOnWindowFocus: true`. | `FE/index.tsx:16` |
| React Query Devtools | Mounted with `initialIsOpen=false` (the library strips it from production builds). | `FE/index.tsx:29` |
| Accessibility | `aria-label` on inputs, the drop zone and the dismiss button; `aria-pressed` chips; `fieldset`/`legend`; `role="status"` notices; `aria-busy` skeletons; `nav aria-label="Pagination"`; visible focus rings. E2E tests select by role and label throughout. | Components above |
| Contrast | Buttons and links use `primary-700` (#0369a1) with `primary-800` on hover, on white text. The theme colour matches. Checked manually in `LightHousePageReport.pdf`. | `frontend/tailwind.config.js`, `FileList.tsx:235`, `FileUpload.tsx:131, 180`, `public/index.html:7` |
| CSP-compliant build | `INLINE_RUNTIME_CHUNK=false` keeps the CRA runtime out of inline `<script>`, so the CSP can be `script-src 'self'`. | `frontend/package.json` `build` script |
| Security and caching headers | `serve.json`: CSP (`default-src 'self'`, `frame-ancestors 'none'`, …), `X-Frame-Options: DENY`, `nosniff`, Referrer-Policy, COOP. `no-cache` for HTML and a 1-year `immutable` cache for `static/**`. | `frontend/public/serve.json` |
| Relative API URL | `REACT_APP_API_URL` defaults to `/api` (same origin). | `fileService.ts:6` |
| Dev proxy | `npm start` proxies `/api` to `API_PROXY_TARGET` (default `localhost:8000`) with `changeOrigin:false`, so download links point back through the proxy. | `FE/setupProxy.js` |
| SEO/meta | Title, description, theme-color, manifest, icons. | `frontend/public/index.html` |
| Frontend unit tests | Jest + React Testing Library, 7 suites and 63 tests. `format.test.ts` (formatBytes, KB to bytes for inclusive bounds), `useDebounce.test.ts`, `fileService.test.ts` (query params, only set filters sent, upload part named `upload` with the real name in `filename`, delete/stats/types URLs), `SearchFilters.test.tsx`, `FileUpload.test.tsx`, `FileList.test.tsx`, `StorageStats.test.tsx`. Shared helpers are in `src/test/utils.tsx` and setup in `src/setupTests.ts`. Jest maps `axios` to `axios/dist/browser/axios.cjs` because CRA's Jest 27 cannot load the axios ESM build. | `FE/**/*.test.ts(x)`, `frontend/package.json` (`test`, `test:watch`, `jest.moduleNameMapper`) |

---

## Backend

Django 4.2, DRF, django-filter, SQLite, `cryptography`, WhiteNoise, gunicorn.

### API endpoints

All endpoints are under `/api/` (`backend/core/urls.py:24`). The DRF `DefaultRouter` in `BE/urls.py` routes `/api/files/` to `FileViewSet` (`BE/views.py:26`), and `/api/health/` goes to `HealthView` (`BE/views.py:136`). Permissions are `AllowAny`; there is no authentication.

| Method | Path | Purpose | Status codes |
|---|---|---|---|
| GET | `/api/files/` | Paginated list with filters, search and ordering | 200; 400 (invalid filter); 404 (page out of range) |
| POST | `/api/files/` | Multipart upload (`file` + optional `filename`) | 201; 400 (missing/empty/oversize/name too long/JSON body); 507 (capacity); 503 + `Retry-After: 1` (DB lock timeout) |
| GET | `/api/files/{id}/` | Retrieve one record | 200; 404 (unknown or malformed UUID) |
| DELETE | `/api/files/{id}/` | Delete a record (and its blob when it was the last reference) | 204; 404 (missing, or lost a concurrent delete) |
| GET | `/api/files/{id}/download/` | Stream content as an attachment | 200; 404 (unknown, deleted, or content missing on disk); 500 `content_integrity` |
| GET | `/api/files/stats/` | Dedup/storage statistics | 200 |
| GET | `/api/files/types/` | Distinct MIME types (sorted) | 200 |
| GET | `/api/health/` | Health check: database and storage | 200; 503 (a check failed); 405 (other methods) |
| PUT/PATCH | `/api/files/{id}/` | Not supported (no UpdateMixin) | 405 |
| n/a | `/admin/` | Stock Django admin (no models registered) | n/a |

Response fields: `id, original_filename, file_type, size, uploaded_at, is_duplicate, download_url` (an absolute URL built from the request Host). The hash is never exposed (`BE/serializers.py:8-19`; `test_dedup_stats.py:test_hash_is_not_exposed`).

### Health check

| Feature | Description | Where |
|---|---|---|
| `GET /api/health/` | Runs `SELECT 1` on the database and checks that `MEDIA_ROOT` exists and is writable. Returns 200 `{"status":"ok","checks":{"database":"ok","storage":"ok"}}`, or 503 with `"status":"error"` and the failing check set to `"error"`. Sends `Cache-Control: no-store`. The body has no paths or error details; failures are logged server side. GET only. Used by the backend Docker `HEALTHCHECK`. | `BE/views.py:HealthView` (136-157), `BE/urls.py:9`, `BE/tests/test_health.py` (4 tests) |

### Deduplication & storage stats

| Feature | Description | Where |
|---|---|---|
| Content addressing | Two models: `StoredBlob` (unique `sha256`, plaintext `size`, `encrypted`) and `File` (UUID pk, FK `PROTECT` to the blob, name, type, size, `is_duplicate`). | `BE/models.py:12-46` |
| Streaming hash | SHA-256 over `chunks()`, so memory stays flat. The plaintext is hashed before encryption. | `BE/services.py:compute_sha256` (54-60) |
| Duplicate path | An existing blob whose bytes exist on disk gets a new `File` reference only: no write, no capacity check, no lock. | `services.py:_store_once` (176-190) |
| Per-reference metadata | Each duplicate keeps its own name and type. Same name with different content is not a duplicate. | `services.py:_create_reference` |
| Safe blob path | `uploads/<sha[:2]>/<sha>`. The user's extension is dropped so content is never served as HTML/SVG by extension. | `models.py:blob_upload_path` (6-9) |
| Reference-counted delete | Bytes are removed only when the last reference goes, and only `on_commit`. | `services.py:_delete_blob_if_unreferenced`, `delete_file` (215-245) |
| Stats | `total_files, unique_files, duplicate_files, logical_size, physical_size, saved_bytes, savings_percent` (2 dp, 0 when empty). | `views.py:stats` (109-127) |

### Filters, search & validation

| Feature | Description | Where |
|---|---|---|
| `search` | Case-insensitive substring on the filename. Trimmed; blank means everything. `max_length = MAX_FILENAME_LENGTH` (10000), so longer input is 400. | `BE/filters.py:50-53, 67-81` |
| FTS5 trigram search | Terms of 3+ chars on SQLite use an FTS5 `trigram` external-content table, queried as a quoted phrase (FTS syntax, quotes and `%`/`_` stay literal). | `filters.py:71-79`, `migrations/0003_filename_search_index.py` |
| Short-term fallback | Terms of 1 or 2 chars (or a non-SQLite DB) fall back to `icontains`. | `filters.py:80-81` |
| FTS sync triggers | Insert, delete and update-of-name triggers plus an initial `rebuild`. SQLite only. | `migrations/0003:15-29, 39-47` |
| `file_type` | Comma-separated `IN` list. Exact, case-sensitive. | `filters.py:24-25, 54` |
| `min_size` / `max_size` | Bytes, `>= 0`, inclusive (`lookup_expr` `gte`/`lte`). min > max is 400. | `filters.py:33-35, 55-56` |
| `uploaded_after` / `uploaded_before` | Inclusive whole days, converted to datetime ranges so the `uploaded_at` index is used. after > before is 400. Malformed dates are 400. | `filters.py:43-45, 59-60, 83-87` |
| Future-date rule | Dates later than UTC today + 1 day are 400 `Date cannot be in the future.` The +1 allows clients in timezones ahead of UTC. | `filters.py:latest_allowed_date` (18-21), `37-41` |
| `ordering` | `uploaded_at`, `size`, `original_filename` (± prefix). Default `-uploaded_at`; unknown fields fall back to the default. | `views.py:34-35`, settings `DEFAULT_FILTER_BACKENDS` |
| Combined filters | Every filter alone, every pair, and all together are tested. | `test_filters.py:CombinedFilterTests` |
| Pagination | `page_size` 20 by default, `?page_size=` up to a max of 100. | `BE/pagination.py` |
| Indexes | `uploaded_at`, `(file_type, uploaded_at)`, `size`, `original_filename`, plus FTS5. | `models.py:38-43`, `migrations/0001` |

### Upload validation & MIME detection

| Feature | Description | Where |
|---|---|---|
| Content-Length precheck | Bodies larger than `MAX_UPLOAD_SIZE + 64 KiB` are rejected with 400 before Django parses or spools them. | `views.py:45-51` |
| Size limit | `MAX_UPLOAD_SIZE` = 10 MB exactly (configurable in settings). Empty files are rejected (DRF `FileField` default). | `serializers.py:28-32`, `core/settings.py:169` |
| `filename` field | Optional real name. A blank value falls back to the part name. Control characters, path components and surrounding whitespace are stripped (`sanitize_filename`); NUL is rejected with 400. More than 10000 chars is 400. | `serializers.py:22-40`, `services.py:sanitize_filename` |
| Field and format checks | Missing `file`, a wrong field name, or a JSON body is 400. | DRF serializer |
| MIME detection | Server-side `mimetypes` guess from the name, with 17 pinned common types for portability. Falls back to the client `Content-Type`, then `application/octet-stream`. Truncated to 100 chars. | `services.py:29-51, detect_file_type` (72-75) |

### Download & encryption at rest

| Feature | Description | Where |
|---|---|---|
| Safe download | Always `Content-Disposition: attachment` (RFC 5987 `filename*` for Unicode), the stored MIME type, `X-Content-Type-Options: nosniff` and `Content-Security-Policy: default-src 'none'; sandbox`. Filenames are re-sanitized for the header. | `views.py` `download` |
| Cipher format | AES-256-GCM in 64 KiB chunks. Header `AFV1 \| key_id(4) \| nonce_prefix(8)`. Nonce = prefix + chunk index. The AAD (header + last-chunk flag) detects flipped bytes, reordering, truncation and appended data. | `BE/crypto.py:1-15, 83-104` |
| Key derivation | `DJANGO_FILE_ENCRYPTION_KEY` (base64, 32 bytes, validated). When unset, the key is HKDF-SHA256 from `SECRET_KEY` (info `file-vault/blob-encryption/v1`). | `crypto.py:_parse_key, _current_key` (45-61) |
| Key rotation | A keyring of the current key plus `DJANGO_FILE_ENCRYPTION_OLD_KEYS`, selected by a 4-byte key id. | `crypto.py:key_id, _keyring` (64-71) |
| Integrity check on download | `crypto.verify` authenticates the whole blob before the first byte is sent. On failure the response is 500 `content_integrity` with an error log and no partial content. Otherwise it streams decrypted 64 KiB chunks with an exact `Content-Length`. | `views.py:75-76, 85-87, 94-107`, `crypto.py:107-165`, `BE/exceptions.py:18-21` |
| Legacy plaintext blobs | Blobs with `encrypted=False` (stored before migration 0004) still download as they are. | `views.py:75, 85`, `migrations/0004_blob_encrypted.py` |

### Capacity guard

| Feature | Description | Where |
|---|---|---|
| Disk threshold | Rejects (507 `insufficient_storage`) when `used + encrypted_size(new)` would exceed `STORAGE_MAX_USAGE_PERCENT` (default 98) of the disk. Landing exactly on the threshold is allowed. | `services.py:ensure_capacity` (98-107) |
| Optional quota | `DJANGO_STORAGE_QUOTA_BYTES` caps the deduplicated stored bytes at the same percentage. Duplicates do not count; deleting frees room. | `services.py:109-114` |
| Cross-process lock | `fcntl.flock` on `MEDIA_ROOT/.capacity.lock`, held from the capacity check through the write to the commit. Skipped on Windows. | `services.py:_capacity_lock` (78-95) |

### Concurrency safety

| Feature | Description | Where |
|---|---|---|
| Dedup race | Bytes are written before the transaction. The blob insert runs in a savepoint; an `IntegrityError` means another request stored the content first, so its blob is reused and our copy is deleted. | `services.py:_store_new_blob` (145-173) |
| Upload vs delete race | A FK `IntegrityError` (the blob was deleted mid-upload) retries up to 3 times. | `services.py:store_upload` (193-212) |
| Delete row count | Deletes by query and checks the count, so only one of N concurrent deletes wins; the others get 404. `ProtectedError` keeps a blob that gained a new reference. | `services.py:delete_file`, `views.py:62-64` |
| Lock timeout to 503 | SQLite `database is locked` becomes 503 `{"detail":"Server is busy, please retry."}` with `Retry-After: 1`. Other `OperationalError`s are not masked. | `BE/exceptions.py:24-31` |
| Busy timeout | SQLite `timeout` = `DJANGO_DB_TIMEOUT` (default 20 s). Writers queue instead of failing. | `core/settings.py:90` |
| WAL + FTS preload | Each connection sets `journal_mode=WAL` and `synchronous=NORMAL`, and preloads the FTS table outside any transaction to avoid read-then-write lock failures. | `BE/apps.py:6-19` |
| Single-query load | Non-list actions use `select_related('blob')`, so a concurrent delete cannot break a lazy load. | `views.py:37-43` |
| Self-healing missing content | When a blob's bytes vanish from disk, download returns 404 (instead of 500) and list, stats and delete keep working. Re-uploading the same content restores the bytes (re-encrypted, capacity-checked). | `views.py:70-74`, `services.py:_restore_missing_content` (125-132) |

### Management commands

| Command | Description | Where |
|---|---|---|
| `cleanup_orphan_blobs [--delete]` | Dry run by default. Removes blobs with no references and files under `media/uploads` that no blob points to. | `BE/management/commands/cleanup_orphan_blobs.py` |
| `encrypt_blobs [--apply]` | Dry run by default. Encrypts legacy plaintext blobs: verifies the hash, writes `<name>.enc`, switches the row with a conditional update, and deletes the plaintext on commit. Safe against a concurrent delete or convert. | `BE/management/commands/encrypt_blobs.py` |

### Settings / environment

| Variable | Default | Effect (`backend/core/settings.py`) |
|---|---|---|
| `DJANGO_SECRET_KEY` | insecure dev key | Django secret; also the fallback encryption key source |
| `DJANGO_DEBUG` | `True` (compose sets `False`) | Debug mode |
| `DJANGO_ALLOWED_HOSTS` | `*` | Comma list |
| `DJANGO_CORS_ALLOWED_ORIGINS` | empty (no cross-origin access) | Comma list; credentials never allowed |
| `DJANGO_DB_PATH` / `DJANGO_TEST_DB_PATH` | `data/db.sqlite3` / `data/test_db.sqlite3` | SQLite files. The test DB is file-based so gunicorn test servers can share it |
| `DJANGO_DB_TIMEOUT` | 20 | SQLite busy timeout (s) |
| `DJANGO_MEDIA_ROOT` | `backend/media` | Blob storage |
| `DJANGO_STORAGE_MAX_USAGE_PERCENT` | 98 | Capacity threshold |
| `DJANGO_STORAGE_QUOTA_BYTES` | unset | Optional quota |
| `DJANGO_FILE_ENCRYPTION_KEY` / `_OLD_KEYS` | unset | Encryption key / retired keys |
| `GUNICORN_WORKERS` / `_THREADS` / `_TIMEOUT` | 4 / 4 / 120 | `backend/start.sh` |

Fixed in code: `MAX_UPLOAD_SIZE` = 10 MB and `MAX_FILENAME_LENGTH` = 10000 (`settings.py:169-170`). WhiteNoise serves static files (`CompressedManifestStaticFilesStorage`).

### Logging

There is no `LOGGING` dict, so Django defaults apply. Module loggers write warnings and errors: capacity rejections, restored content, missing content, integrity failures, lock timeouts, upload retries and failed health checks (`services.py`, `views.py`, `exceptions.py`). gunicorn writes access and error logs to stdout/stderr (`start.sh:22-23`). `server.js` logs proxy errors.

### Load testing (Locust)

`backend/locustfile.py` (Locust comes from `requirements-dev.txt`, which is not installed in the image). It is named `locustfile.py` so it does not shadow the `locust` package. `FileVaultUser` waits 1 to 3 s between tasks. Tasks are tagged `read` (list 10, search 6, combined filters 5, stats 3, download 2) and `write` (unique upload 2, duplicate upload 2, delete 1). Each user cleans up its own uploads in `on_stop`. A delete that returns 404 counts as success.

| Piece | What it does | Where |
|---|---|---|
| One-command runner | Builds the production backend image, runs it isolated on `127.0.0.1:18000` with fresh volumes, seeds files, runs the standard and peak runs, writes reports, tears down. Exits non-zero if the standard run has any failure | `run_load_test.py` |
| Profiles | quick (about 1 min, `load-test-reports/`), `--stress` (about 6 min, `load-test-reports/stress/`) and `--until-failure` (ramps until requests fail, `load-test-reports/breaking/`); every value can be overridden by a flag | `run_load_test.py` `PROFILES` |
| Step load | `LoadTestShape` holding each user count for a fixed time (`STEPLOAD_STEPS`, `STEPLOAD_STEP_TIME`, `STEPLOAD_SPAWN_RATE`) | `backend/locust_stepload.py` |
| Peak analysis | Per step from `peak_stats_history.csv`: mean req/s, median p95, max p99, failure %. Sustainable = failures < 1% and p95 < 1 s | `run_load_test.py:analyse_steps` |
| Reports | `LOAD_TEST_REPORT.md`, Locust HTML (charts), CSVs, console logs | `load-test-reports/` |
| Measured peak | About 700 req/s (saturation); 1,500 users sustainable (p95 340 ms; 2,000 users is at the 1 s p95 limit); 1,000 users at p95 24 ms; 0 failures up to 5,000 users | `load-test-reports/stress/LOAD_TEST_REPORT.md` |
| Breaking point | `--until-failure`: +1,000 users per 30 s step, 30 s client timeout, stops at the first step with ≥1% failures. 0% failures up to 5,000 users; 7.1% at 6,000 (connections queued past the timeout) | `backend/locust_stepload.py` (`SteppedUser`, stop-on-failure), `load-test-reports/breaking/LOAD_TEST_REPORT.md` |

### Backend test suites

Run with `python manage.py test files`. The `concurrency` tag (`tests/concurrency/base.py:66`) starts a real 4-worker × 4-thread gunicorn and releases N client threads (default `CONCURRENCY_USERS=100`) through a barrier. Use `--exclude-tag concurrency` for the fast suite. Each test gets a temporary `MEDIA_ROOT`. Counts below are `def test_` methods.

| Module | Tests | Covers |
|---|---|---|
| `test_upload.py` | 24 | Basics, byte round-trip, 10 MB limits, filename rules, validation, MIME, no update |
| `test_filters.py` | 39 | Search/FTS, size, date, type, ordering, combined, pagination |
| `test_delete.py` | 15 | Delete, duplicate refcount, missing content, stale delete |
| `test_encryption.py` | 15 | Cipher format, at-rest, tamper, keys/rotation, legacy + `encrypt_blobs` |
| `test_capacity.py` | 11 | Disk threshold, quota |
| `test_download.py` | 10 | Download headers/content, 404s, concurrent live-server downloads |
| `test_dedup_stats.py` | 8 | Dedup, stats |
| `test_maintenance.py` | 6 | `cleanup_orphan_blobs` (incl. in-flight grace period, concurrent reference) |
| `test_security.py` | 8 | Control characters in filenames, no authenticators, CORS deny-by-default, no media URL, sandboxed downloads |
| `test_health.py` | 4 | Healthy 200, database down 503, missing storage 503 without leaking the path, GET only |
| `test_errors.py` | 2 | 503 lock-timeout mapping |
| Fast subtotal | 142 | |
| `concurrency/test_upload.py` | 10 | 100-user upload mixes, upload/delete race, write lock queueing/timeout |
| `concurrency/test_filters.py` | 10 | 100-user search/filter/order mixes, reads during writes |
| `concurrency/test_delete.py` | 4 | 100-user delete races |
| `concurrency/test_download.py` | 4 | 100-user downloads, download vs delete |
| `concurrency/test_capacity.py` | 3 | Last-space race, 100 racing for 30, full vault + duplicates |
| Concurrency subtotal | 31 | |
| Total | 173 | |

---

## Docker / multi-client

| Feature | Description | Where |
|---|---|---|
| Compose services | `backend` (Django/gunicorn, port 8000) and `frontend` (Node `server.js`, port 3000). `restart: unless-stopped`. | `docker-compose.yml` |
| Images | Backend `python:3.12.3-slim`, with `collectstatic` at build time and requirements installed in their own layer. Frontend is a multi-stage build on `node:22.23.1-slim` (`npm ci`, then build), followed by a runtime with only `serve-handler@6.1.6`, `build/` and `server.js`. | `backend/Dockerfile`, `frontend/Dockerfile` |
| Faster Docker builds | `backend/requirements.txt` pins exact versions (an unpinned DRF made pip backtrack through 5 releases). The backend `pip install` uses a BuildKit cache mount (`/root/.cache/pip`) and the frontend `npm ci` one for `/root/.npm`, so rebuilds do not re-download. Optional offline wheels: `backend/fetch_wheels.sh` downloads them on the host into `backend/wheels/` (gitignored); the build bind-mounts the context and installs with `--no-index --find-links` when `wheels/*.whl` exist, otherwise from PyPI with `--retries 10 --timeout 60`. On a machine where Docker Desktop's VM fetched PyPI at about 40 to 60 KB/s, wheels cut the pip step from about 4.5 minutes to about 3 s. The backend image copies only `manage.py`, `start.sh`, `core/` and `files/`. | `backend/requirements.txt`, `backend/Dockerfile:19-31`, `backend/fetch_wheels.sh`, `frontend/Dockerfile:8-10` |
| Lean build contexts | `.dockerignore` keeps the local DB, media, venv, `.env`, `node_modules`, `build` and E2E files out of images, so named volumes are never pre-filled with dev data. | `backend/.dockerignore`, `frontend/.dockerignore` |
| 0.0.0.0 binds | Ports are published on `0.0.0.0`. gunicorn binds `0.0.0.0:8000`; `server.js` listens on `0.0.0.0:PORT`. | `docker-compose.yml:8, 37`, `start.sh:16`, `server.js:87` |
| gunicorn config | `gthread` worker class, workers/threads/timeout from env, keep-alive 30 s, access and error logs to stdout. | `backend/start.sh:14-23` |
| Non-root | Backend: the `app` system user. `start.sh` `chown`s the volumes (fixes root-owned volumes from older images), then `setpriv` drops root for `migrate` and `gunicorn`. Frontend: `USER node`. | `backend/Dockerfile:10`, `start.sh:4-7, 14`, `frontend/Dockerfile:39` |
| Migrations on start | `migrate --noinput` (migrations are committed; nothing is generated at start). | `start.sh:9-11` |
| Healthchecks and ordering | Backend: Python `urlopen` of `/api/health/` every 10 s. Frontend: `fetch('/')`. The frontend has `depends_on: backend: condition: service_healthy`. E2E `global-setup.ts` waits on both plus the proxy path. | `backend/Dockerfile:42-43`, `frontend/Dockerfile:43-44`, `docker-compose.yml:38-40` |
| Volumes | Named `backend_storage` mounted at `/app/media` and `backend_data` at `/app/data` (SQLite). | `docker-compose.yml:21-23, 43-45` |
| `/api` proxy (same origin) | `server.js` serves the build (with `serve.json` headers and an SPA fallback) and streams `/api` and `/api/*` to `BACKEND_URL` (the `backend` service name), in both directions without buffering. | `frontend/server.js:18-22, 36-85` |
| Host forwarding | Keeps the client's `Host` so `download_url` points back through the proxy. Appends `X-Forwarded-For` and sets `X-Forwarded-Proto: http`. | `server.js:37-43` |
| Hop-by-hop stripping | Removes `connection`, `keep-alive`, `te`, `trailer`, `transfer-encoding`, `upgrade` and `proxy-connection` from requests and responses. | `server.js:25-30, 55` |
| Proxy resilience | A fresh upstream connection per request (avoids gunicorn's 2 s keep-alive close race). Upstream errors give 502 `{"detail":"API unavailable"}`, or destroy the response if headers were already sent. A client abort cancels the upstream request. | `server.js:32-34, 59-71` |
| Access from other devices | Relative `/api` plus the proxy means no IPs or hostnames are configured anywhere, and `http://<host-ip>:3000` works. `client-access.spec.ts` covers this with `vault-client.test` mapped via `--host-resolver-rules` and a LAN IPv4 test that skips when unreachable. | `fileService.ts:6`, `frontend/Dockerfile:14-15`, `server.js:1-6` |
| Absolute API URL option | When `REACT_APP_API_URL` is absolute, the Dockerfile adds its origin to the CSP `connect-src` at build time. | `frontend/Dockerfile:19-25` |
| Env configuration | Compose passes the Django, encryption, capacity and gunicorn variables with defaults. `.env.example` documents each one, including the key-generation one-liner. | `docker-compose.yml:9-20, 29-35`, `.env.example` |
| E2E isolation | Playwright `globalSetup` runs `docker compose -p filevault-e2e down -v` and checks that ports 3000/8000 are free, then runs `up -d --build` and waits for health. Teardown removes the stack and its volumes (`E2E_KEEP_STACK` / `E2E_SKIP_DOCKER` opt-outs). One worker, serial, UTC browser timezone, traces and screenshots on failure. Run with `npm run e2e`, `e2e:ui` or `e2e:report`. | `E2E/docker.ts`, `global-setup.ts`, `global-teardown.ts`, `frontend/playwright.config.ts` |
| E2E suites | `user-journey.spec.ts` (24 tests: upload, dedup, filters, downloads, deletes), `drag-drop.spec.ts` (5), `multi-user.spec.ts` (3: live updates across two browser contexts, stale delete), `client-access.spec.ts` (2). 34 in total. | `frontend/e2e/` |
| Submission zip | `create_submission_zip.py` zips the repo into `<user>_<YYYYMMDD>.zip`, respecting `.gitignore` (pathspec) plus default excludes matched per path component (so `.gitignore` and `react-app-env.d.ts` survive). Keeps mtimes, skips itself, and warns when the zip is over 100 MB or there is no `.gitignore`. | `create_submission_zip.py` |
