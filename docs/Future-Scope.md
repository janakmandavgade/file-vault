> **Note:** this document describes v1 (shared vault on SQLite, whole-file dedup, no accounts). For the current design see [System-Design.md](System-Design.md), [Flow.md](Flow.md) and the root README.

# File Vault: future scope

This document describes how the vault could grow from a single-host take-home into a multi-tenant production service. Each section starts from what the code does today and proposes specific changes: models, services, endpoints, rollout and risks.

## Contents

1. [Baseline: what exists today](#0-baseline-what-exists-today)
2. [Malware scanning](#1-malware-scanning)
3. [Sanitizing documents](#2-sanitizing-documents)
4. [Soft delete](#3-soft-delete-of-files)
5. [Deployment: EC2, then EKS](#4-deployment-on-aws-ec2-then-kubernetes-eks)
6. [Authentication and per-file RBAC](#5-authentication-and-per-file-rbac)
7. [Sharing (Google Drive style)](#6-share-functionality)
8. [Centralised storage: PostgreSQL, S3, ClickHouse](#7-centralised-storage-postgresql-s3-clickhouse)
9. [CI/CD and zero-downtime migrations](#8-cicd-test-then-staging-then-production)
10. [Agent-friendly vault: MCP server](#9-agent-friendly-filevault-mcp-server)
11. [Other recommended items](#10-other-recommended-items)
12. [Logging and metrics](#11-logging-and-metrics)
13. [Prioritised roadmap](#12-prioritised-roadmap)

---

## 0. Baseline: what exists today

| Area | Current behaviour (verified in code) |
|---|---|
| Stack | Django 4.2 + DRF on gunicorn (`gthread`, 4 workers x 4 threads, `start.sh`). React 18 + TypeScript + React Query, built by CRA and served by `frontend/server.js`, which also streams `/api/*` to the backend. Two services in `docker-compose.yml` with named volumes `backend_storage` (`/app/media`) and `backend_data` (`/app/data`). |
| Data model | `StoredBlob(sha256 unique, file, size, encrypted, created_at)` holds content once. `File(id UUID, blob FK PROTECT, original_filename ≤10000, file_type, size, uploaded_at, is_duplicate)` is the user-facing record, with indexes on `uploaded_at`, `(file_type, uploaded_at)`, `size`, `original_filename`. |
| Dedup | `services.store_upload` hashes plaintext with SHA-256 in chunks. A hit creates a new `File` only. A miss writes encrypted bytes to `uploads/<h[:2]>/<h>` (no extension) before opening the transaction, then commits blob and record together. The `sha256` unique constraint resolves races, with up to 3 retries on concurrent delete. |
| Delete | `services.delete_file` deletes by query (the row count decides the winner), removes the blob row when nothing references it, and deletes bytes in `transaction.on_commit`. It is a hard delete. |
| Search | `FileFilter`: `search`, `file_type` (IN list), `min_size`/`max_size` (inclusive), `uploaded_after`/`uploaded_before` (converted to datetime ranges). Terms of 3+ chars use the FTS5 trigram table `files_file_fts`, kept in sync by triggers (migration `0003`). Shorter terms use `icontains`. Page-number pagination, max 100. |
| Encryption | `crypto.py`: AES-256-GCM, 64 KiB chunks, header `AFV1 + key_id + nonce_prefix`, last-chunk flag in the AAD. Keyring = `FILE_ENCRYPTION_KEY` + `FILE_ENCRYPTION_OLD_KEYS`, with an HKDF fallback from `SECRET_KEY`. Downloads verify the whole blob, then stream through `DecryptingReader`. |
| Capacity | `ensure_capacity` rejects with `507` when disk usage, or the optional `STORAGE_QUOTA_BYTES`, would exceed 98%. It runs under an `fcntl.flock` on `MEDIA_ROOT/.capacity.lock`, so it is per host. |
| Concurrency | SQLite in WAL mode with a 20s busy timeout. `OperationalError('database is locked')` becomes `503` with `Retry-After: 1` (`exceptions.py`). |
| Multi-user | No auth (`AllowAny`). One shared vault. The UI polls list, stats and types every 5s. |
| Type detection | `detect_file_type` guesses from the filename extension via `mimetypes` (with pinned common types), falling back to the client header. Content is never inspected. |
| Health | `GET /api/health/` (`HealthView`) runs `SELECT 1` on the DB and checks that `MEDIA_ROOT` exists and is writable. It returns 200 with `{"status":"ok","checks":{...}}` or 503 with the failing check marked `"error"`, sends `Cache-Control: no-store`, and keeps paths and error details out of the body. The backend Docker `HEALTHCHECK` calls it. The frontend checks `GET /`. |
| Maintenance | `cleanup_orphan_blobs [--delete]` and `encrypt_blobs [--apply]` management commands. |
| CI | None in the repo yet (no `.github/`). Tests: backend unit suite, `concurrency`-tagged gunicorn tests, frontend Jest unit tests (`npm test`), Playwright E2E against Docker, Locust. |

Several items below depend on this baseline. Dedup identity (the plaintext SHA-256) affects scanning, CDR and tenancy. The single-host locks (SQLite writer, `flock`) block horizontal scaling. The lack of auth blocks RBAC, sharing and MCP.

---

## 1. Malware scanning

Problem: the vault accepts any bytes, including `.exe` (it is in `COMMON_TYPES`). Once sharing exists, the vault can be used to distribute malware. `nosniff` plus `attachment` keeps content from running on our origin, but does nothing for the person who downloads the file.

Proposed design:
- Run a ClamAV `clamd` sidecar: a separate container in compose, a sidecar container in the same pod on EKS. Talk to it over TCP 3310 with `INSTREAM` (the `clamd` Python client or a small socket client). `freshclam` updates signatures, either in the clamd image or as its own sidecar sharing the signature volume.
- Scan once per blob. The scan result belongs to the content, so it lives on `StoredBlob`. A duplicate upload of clean content needs no rescan, and rescans after a signature update can be batched per blob.
- Two modes, chosen by setting:

| Mode | Flow | Pros | Cons |
|---|---|---|---|
| Scan-before-commit (`SCAN_MODE=sync`) | Hash, stream plaintext to clamd, and only if `OK` write and commit. `FOUND` gives `422 {"code":"malware_detected"}`. | Simple. Nothing bad is ever stored. | Adds clamd latency (~50 to 500 ms per 10 MB) to every new-content upload. clamd downtime blocks uploads (fail closed). |
| Async with quarantine (`SCAN_MODE=async`, the default once uploads get large) | Commit the blob with `scan_status=pending` and enqueue `scan_blob(blob_id)`. Download is refused (`409 scan_pending`) until `clean`. | Fast uploads. Survives clamd outages. Scales with large files. | Needs a worker queue and UI states. Files exist but cannot be used for a while. |

- Stream instead of buffering: decrypt with `crypto.DecryptingReader` and send 64 KiB chunks to `INSTREAM`. Raise clamd `StreamMaxLength` and `MaxFileSize` above `MAX_UPLOAD_SIZE`. A result of `size limit exceeded` counts as `error`, never as `clean`.
- Archives: clamd scans inside zip/rar up to `MaxScanSize` and `MaxRecursion`. Treat encrypted archives as `unscannable` and apply a policy (block, or allow with a warning).

Components and data-model changes:
```python
class StoredBlob(models.Model):
    ...
    scan_status = models.CharField(max_length=16, default='pending', db_index=True,
        choices=[('pending',)*2, ('clean',)*2, ('infected',)*2, ('error',)*2, ('unscannable',)*2])
    scan_signature = models.CharField(max_length=255, blank=True)   # e.g. "Eicar-Test-Signature"
    scanned_at = models.DateTimeField(null=True)
    scanner_db_version = models.CharField(max_length=64, blank=True) # from clamd VERSION
```
- `files/scanning.py`: `scan_stream(fileobj) -> ScanResult`, `scan_blob(blob)`.
- Worker: Celery or RQ with Redis (later SQS), task `scan_blob`. For a first cut without new infrastructure, a `manage.py scan_pending --loop` command polls `scan_status='pending'`.
- `services.store_upload` sets `pending` (async) or calls `scan_stream` before `_store_new_blob` (sync). A dedup hit on an `infected` blob is rejected straight away, which also blocks a re-upload of known malware cheaply.
- `views.download`: refuse unless `blob.scan_status == 'clean'` (`409` for pending, `451`/`403` for infected).
- `FileSerializer` gains `scan_status`. The UI shows a "Scanning…" or "Blocked" badge.
- `manage.py rescan_blobs --since-db-version` for periodic rescans after signature updates.
- Health: add clamd `PING` to the readiness probe when `SCAN_MODE=sync`.

Rollout: (1) A migration adds the columns with the default `pending`, plus a backfill command that scans existing blobs in batches. (2) Ship in async mode with downloads not yet gated (observe only, through metrics and logs). (3) Turn on download gating. (4) Optionally use sync mode for small files (`SCAN_SYNC_MAX_BYTES`).

Testing: use the EICAR test string in a unit test (mocked clamd) and in a docker-compose integration test (real clamd). Upload gives `infected`, download is blocked, a duplicate upload of EICAR is rejected without a rescan, and a clean file goes from `pending` to `clean`. Add a concurrency test where 100 identical uploads cause exactly one scan.

Risks and trade-offs: clamd takes about 1 to 1.5 GB of RAM for signatures, so size the instance and pod for it. False positives need an admin override (`scan_status='clean'` with an audit entry). Signature lag means "clean" is a point-in-time verdict. Fail-open versus fail-closed is a product decision; I recommend fail-closed for download. Scanning needs a job queue, which items 2, 3, 6 and 7 share, and it gets easier after item 7 (S3 event triggers).

---

## 2. Sanitizing documents

Problem: `detect_file_type` trusts the extension, so `evil.pdf` holding a PE executable is labelled `application/pdf`. `sanitize_filename` strips control characters, path components and surrounding whitespace, but bidi overrides (`invoice‮fdp.exe`) and Unicode look-alikes (non-NFC forms) get through and confuse search and the UI.

Proposed design:
1. Magic-byte verification. Sniff the first 8 KiB with `python-magic` (libmagic, most accurate, needs `libmagic1` in the slim image) or `filetype` (pure Python, signatures only). Store both `declared_type` (from the extension) and `detected_type` (from content).
2. Mismatch policy (setting `TYPE_MISMATCH_POLICY`):
   - `reject`: `422 type_mismatch` when the families differ (e.g. extension PDF, content PE/ELF/Mach-O).
   - `relabel` (default): keep the user's name but serve `file_type=detected_type`, and flag `type_mismatch=True` in the API and UI.
   - Executables disguised as documents are always blocked, whatever the policy.
3. Filename normalisation in `sanitize_filename`: `unicodedata.normalize('NFC', name)`; remove bidi controls (U+202A to U+202E, U+2066 to U+2069; C0/C1 controls are already stripped); collapse whitespace; on download, prefix reserved Windows names (`CON`, `NUL`…) with `_`; keep the 10,000-char limit. The FTS trigram index then sees normalised text, so search becomes consistent.
4. Content Disarm and Reconstruction (CDR) for PDF and Office: rebuild the document without active content (JavaScript, OpenAction, embedded files, VBA macros, OLE objects, external links). Options: Dangerzone-style render-to-pixels (safest, loses text), `qpdf`/`pikepdf` object stripping, `oletools` (detect) plus a LibreOffice headless round-trip, or a commercial CDR (Glasswall, OPSWAT).

Why CDR conflicts with dedup: dedup identity is `sha256(plaintext as uploaded)`. CDR output differs from the input and changes across tool versions. If the blob were replaced with its sanitised version, the next upload of the original would hash to something we no longer hold, and the user's "download what I uploaded" contract (and integrity check) would break. Decision: never mutate the content-addressed blob. Store the sanitised derivative as a separate blob and link it.

Components and data-model changes:
```python
class StoredBlob(models.Model):
    ...
    detected_type = models.CharField(max_length=100, blank=True)

class BlobDerivative(models.Model):
    source = models.ForeignKey(StoredBlob, on_delete=models.CASCADE, related_name='derivatives')
    kind = models.CharField(max_length=32)               # 'cdr', later 'thumbnail', 'preview'
    tool_version = models.CharField(max_length=64)        # e.g. 'pikepdf-9.0/policy-v2'
    blob = models.ForeignKey(StoredBlob, on_delete=models.PROTECT, related_name='derived_from')
    status = models.CharField(max_length=16)              # pending/done/failed/not_applicable
    class Meta:
        unique_together = [('source', 'kind', 'tool_version')]

class File(models.Model):
    ...
    type_mismatch = models.BooleanField(default=False)
```
- `files/sanitize.py`: `sniff_type(fileobj)`, `normalize_filename(name)`, `cdr_pdf(src, dst)`, `cdr_office(src, dst)`.
- Endpoint: `GET /api/files/{id}/download/?variant=sanitized`, the default for viewers once RBAC exists (item 5). `?variant=original` is restricted to owners and editors.
- The derivative blob goes through the same encryption, scanning and capacity guard. Its sha256 is real, so identical derivatives dedupe too.
- Orphan GC (`cleanup_orphan_blobs`) must treat `derived_from` as a reference.

Rollout: ship filename normalisation and magic-byte detection first, in observe mode (log mismatches), with a backfill of `detected_type` over existing blobs. Then turn on the policy. CDR comes later, behind a flag, async on the same worker as scanning, PDF first.

Risks and trade-offs: libmagic misdetects some formats (CSV versus text, OOXML as zip), so use `python-magic` with an allowlist that maps OOXML zip to the declared Office type after checking `[Content_Types].xml`. CDR can break documents (forms, signatures) and doubles storage for affected files. NFC normalisation changes stored names for existing rows; apply it only to new uploads, or backfill in batches and rebuild FTS. CDR runs on the item 1 job queue.

---

## 3. Soft delete of files

Problem: delete is irreversible. `delete_file` removes the row and, for the last reference, the bytes after commit. In a shared, unauthenticated vault, anyone can wipe anyone's work.

Proposed design: deleting sets `deleted_at`. The record moves to a Trash view and can be restored for `TRASH_RETENTION_DAYS` (default 30). A scheduled purge then hard-deletes through the existing `delete_file` path. The blob is only collected when no record, trashed or alive, references it. This works without auth today as a shared trash, and gains `deleted_by` and ACLs once item 5 lands.

Components and data-model changes:
```python
class FileQuerySet(models.QuerySet):
    def alive(self):   return self.filter(deleted_at__isnull=True)
    def trashed(self): return self.filter(deleted_at__isnull=False)

class File(models.Model):
    ...
    deleted_at = models.DateTimeField(null=True, blank=True)
    # deleted_by = models.ForeignKey(User, null=True, on_delete=models.SET_NULL)  # after item 5
    objects = FileQuerySet.as_manager()
    class Meta:
        indexes = [..., models.Index(fields=['deleted_at'], name='file_deleted_at_idx')]
```
| Endpoint | Behaviour |
|---|---|
| `DELETE /api/files/{id}/` | Soft delete: `UPDATE ... SET deleted_at=now() WHERE id=? AND deleted_at IS NULL`. A zero row count gives `404`, keeping today's "only one 204" semantics. |
| `GET /api/files/?trash=true` (or `/api/trash/`) | Lists trashed records, ordered by `deleted_at`. |
| `POST /api/files/{id}/restore/` | `deleted_at=NULL`. `404` if purged or not trashed. |
| `DELETE /api/files/{id}/?permanent=true` | Immediate purge through `services.delete_file` (admin-only after item 5). |

- `FileViewSet.get_queryset` uses `.alive()` for list, retrieve and download, so a trashed file cannot be downloaded.
- `manage.py purge_trash --older-than 30d --batch 500` loops over `deleted_at < cutoff` and calls `services.delete_file`, reusing the blob and bytes `on_commit` logic and the race handling. Schedule it with cron on EC2 or a Kubernetes `CronJob`.

Impact on existing features:
- FTS: the triggers only fire on insert, delete and filename update, so trashed rows stay in `files_file_fts`. That is fine because the filter still ANDs with `deleted_at IS NULL` on the main table. Purge removes them through the delete trigger.
- Stats: this needs a decision and documentation. Recommendation: `total_files` and `logical_size` count alive records only; `physical_size` still includes blobs held by trashed records (they occupy disk), with a new `trash_size` field. "Saved" must then use alive logical size minus the physical size of blobs referenced by alive records, or the dedup maths goes negative.
- Dedup: a trashed record still references its blob (PROTECT), so uploading the same content reuses it, and `is_duplicate=True` stays correct.
- Capacity: trashed bytes count against quota until purge. The `507` message should suggest emptying the trash.
- Types endpoint: filter `.alive()`.
- Polling UI: trashed items disappear from other users' lists within 5s, as deletes do today.
- Concurrency tests: extend `test_delete` and the concurrency suite. 100 concurrent deletes still give exactly one 204. Restore racing purge gives either a restored record or 404, never a dangling record.

Rollout: one additive nullable column, which is backwards compatible. Deploy code that filters `.alive()` before switching `DELETE` to soft delete (expand/contract, item 8). Add the Trash tab in the UI. Enable the purge job last.

Risks and trade-offs: "deleted" data persists for 30 days, which has privacy and legal implications; offer `permanent=true` and tie it to retention policy (item 10). Every query must remember `.alive()`. Mitigate that with a default manager that excludes trashed rows, an `all_objects` manager, and tests.

---

## 4. Deployment on AWS: EC2, then Kubernetes (EKS)

Problem: today the vault runs with compose on a laptop. State lives in two Docker volumes on one host, and SQLite and the `flock` capacity guard both assume one host.

### Phase 1: single EC2 with compose
- One `t3.large`/`m6i.large` instance (Amazon Linux 2023) running the existing `docker-compose.yml`.
- An EBS gp3 volume mounted at `/var/lib/docker/volumes` (or bind mounts for `/app/media`, `/app/data`). Daily EBS snapshots via Data Lifecycle Manager, plus an hourly `sqlite3 .backup` to S3 (a consistent backup in WAL mode).
- An ALB in front, with an ACM TLS certificate, a target group on port 3000 (`server.js`), and a health check on `/`. Backend port 8000 is not exposed: remove `0.0.0.0:8000` from compose and keep it on the compose network.
- Secrets: `DJANGO_SECRET_KEY` and `DJANGO_FILE_ENCRYPTION_KEY` come from AWS Secrets Manager, pulled at boot by a systemd unit into an env file with `0600`. Never bake them into the AMI.
- Settings: `DJANGO_DEBUG=False`, `DJANGO_ALLOWED_HOSTS=www.filevault.<yourname>.dedyn.io`, `DJANGO_CORS_ALLOWED_ORIGINS` set, and `x-forwarded-proto` honoured (`SECURE_PROXY_SSL_HEADER`), because `server.js` currently hard-codes `'http'`.
- CloudWatch agent for logs and disk metrics, with an alarm at 90% disk (ahead of the 98% guard).
- Limit: this cannot scale past one instance. SQLite and `flock` are host-local, and two hosts on a shared EFS volume would break SQLite locking.

### Phase 2: EKS (after item 7 replaces SQLite and the local volume)
Item 7 has to come first because pods are ephemeral and multi-replica. SQLite on a `ReadWriteOnce` EBS PVC pins the backend to one replica, and `fcntl.flock` does not coordinate across pods. Moving to RDS PostgreSQL and S3 makes the backend stateless.

| Kubernetes object | Spec |
|---|---|
| `Deployment/backend` | gunicorn image, 3+ replicas, `resources` (cpu 500m/2, mem 512Mi/1Gi), `securityContext.runAsNonRoot`, read-only rootfs with an `emptyDir` for `/tmp` (upload spooling and `SpooledTemporaryFile`). |
| `Deployment/frontend` | `server.js`, 2+ replicas. `BACKEND_URL=http://backend:8000`. |
| `Deployment/clamd` (or sidecar) | Item 1. Signature PVC or `freshclam` init container. |
| `Deployment/worker` | Celery/RQ worker for scan, CDR, purge and outbox jobs. |
| `Service` | ClusterIP for backend, frontend and clamd. |
| `Ingress` | AWS Load Balancer Controller (`ingressClassName: alb`), ACM cert annotation, `/` to frontend. Optionally route `/api` straight to backend and drop the Node proxy hop. |
| `HPA` | backend: CPU 60% plus a custom metric (in-flight requests via Prometheus Adapter), min 3, max 20. frontend: CPU. |
| `PodDisruptionBudget` | `minAvailable: 2` (backend), `1` (frontend). |
| Probes | Build on the existing `GET /api/health/` (DB `SELECT 1`, storage writable). Readiness: `GET /api/health/ready`, the same checks with S3 `HeadBucket` in place of the local storage check, and optionally clamd `PING`. Liveness: `GET /api/health/live`, process only with no dependency checks, so a DB blip does not restart pods. |
| `Job/migrate` | `python manage.py migrate` as a Helm `pre-upgrade` hook, taken out of `start.sh` (item 8). |
| `CronJob` | `purge_trash`, `cleanup_orphan_blobs`, `rescan_blobs`. |
| Secrets | External Secrets Operator syncing from AWS Secrets Manager. IRSA service accounts for S3, KMS and Secrets Manager access. The file encryption key is either a KMS-wrapped data key (envelope encryption: `crypto._current_key()` unwraps via `kms:Decrypt` at start-up) or replaced by SSE-KMS (item 7). |
| NetworkPolicy | Only frontend/ingress reaches backend; only backend/worker reach clamd and RDS. |

Helm chart outline:
```
charts/filevault/
  Chart.yaml
  values.yaml              # image.tag/digest, replicas, resources, env, featureFlags
  values-staging.yaml
  values-production.yaml
  templates/
    backend-deployment.yaml   backend-service.yaml   backend-hpa.yaml   backend-pdb.yaml
    frontend-deployment.yaml  frontend-service.yaml  ingress.yaml
    worker-deployment.yaml    clamd-deployment.yaml
    migrate-job.yaml          # helm.sh/hook: pre-install,pre-upgrade
    cronjobs.yaml             externalsecret.yaml    serviceaccount.yaml (IRSA)
    networkpolicy.yaml        configmap.yaml
```
Infrastructure (VPC, EKS, RDS, S3, KMS, ClickHouse, MSK) lives in Terraform, one workspace per environment.

Rollout: phase 1 takes about a day. Phase 2 follows items 7 and 8: run EKS staging in parallel, migrate data (section 7 rollout), switch Route 53 weighted records 10/50/100%, and keep the EC2 host as a rollback target for one week.

Risks and trade-offs: EKS cost and operational overhead (about $73/month for the control plane, plus nodes) is significant for a small team; ECS Fargate is a reasonable alternative. Large uploads through ALB to Node to gunicorn tie up a worker thread; presigned S3 uploads (item 10) remove that.

---

## 5. Authentication and per-file RBAC

Problem: `DEFAULT_PERMISSION_CLASSES = AllowAny`, so anyone can list, download and delete anything. Dedup is global, so once there are accounts the duplicate signal (`is_duplicate`, stats deltas, upload latency) becomes a cross-tenant existence oracle: it answers "does anyone else hold this exact file?"

Proposed design:
- Identity: OIDC with an external IdP (Cognito for self-serve, Okta/Azure AD for enterprise SSO), using Authorization Code + PKCE in the SPA.
  - Recommended: a BFF session. `server.js` (or Django via `mozilla-django-oidc`) does the code exchange and sets an `HttpOnly; Secure; SameSite=Lax` session cookie, and Django keeps a server-side session. Tokens never reach JS. This fits the existing same-origin `/api` proxy and CSP `connect-src 'self'`.
  - API and MCP clients: JWT bearer access tokens validated against the IdP JWKS (`djangorestframework-simplejwt` with an RS256 JWKS backend, or `drf-oidc-auth`), with scopes (`files:read`, `files:write`, `files:admin`).
- Tenancy: `Organization` is the tenant. Every `File` belongs to one org and one owner.
- Roles: org-level `admin`/`member`; file-level `owner`/`editor`/`viewer`.

| Action | viewer | editor | owner | org admin |
|---|---|---|---|---|
| list/see metadata, download | yes | yes | yes | yes |
| rename, upload new version | | yes | yes | yes |
| soft delete / restore | | | yes | yes |
| share / change ACL | | | yes | yes |
| permanent delete, legal hold | | | | yes |

Components and data-model changes:
```python
class Organization(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4)
    name = models.CharField(max_length=200)
    idp_issuer = models.URLField(blank=True)   # SSO binding

class Membership(models.Model):
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    org = models.ForeignKey(Organization, on_delete=models.CASCADE)
    role = models.CharField(max_length=16, choices=[('admin',)*2, ('member',)*2])
    class Meta: unique_together = [('user', 'org')]

class File(models.Model):
    ...
    org = models.ForeignKey(Organization, on_delete=models.PROTECT, null=True)   # expand: nullable first
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True)

class FilePermission(models.Model):                     # object-level ACL
    file = models.ForeignKey(File, on_delete=models.CASCADE, related_name='acl')
    principal_user = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.CASCADE)
    principal_group = models.ForeignKey('auth.Group', null=True, on_delete=models.CASCADE)
    role = models.CharField(max_length=8, choices=[('viewer',)*2, ('editor',)*2, ('owner',)*2])
    granted_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)
    class Meta:
        constraints = [models.UniqueConstraint(fields=['file', 'principal_user'], name='uniq_file_user_acl')]
        indexes = [models.Index(fields=['principal_user', 'file'])]

class StoredBlob(models.Model):
    ...
    org = models.ForeignKey(Organization, on_delete=models.PROTECT, null=True)
    class Meta:
        constraints = [models.UniqueConstraint(fields=['org', 'sha256'], name='uniq_blob_per_org')]
        # replaces sha256 unique=True
```
- Tenant-scoped dedup: dedup lookups become `StoredBlob.objects.filter(org=request.org, sha256=...)`. The same bytes in two orgs give two blobs. That costs storage and removes the oracle. Blob keys become `orgs/<org_id>/<h[:2]>/<h>`. Per-org data keys (KMS) would also let an org be crypto-shredded.
- DRF:
  - `authentication_classes`: `SessionAuthentication` + `JWTAuthentication`.
  - `DEFAULT_PERMISSION_CLASSES = [IsAuthenticated]`.
  - A `FilePermission`-aware `HasFileRole(required='viewer'|'editor'|'owner')` implementing `has_object_permission`.
  - Scoped `get_queryset`: `File.objects.filter(org=request.org).filter(Q(owner=u) | Q(acl__principal_user=u) | Q(acl__principal_group__in=u.groups.all())).distinct()`. Scoping in the queryset makes a file outside your access return `404` instead of `403`, so its existence does not leak.
  - `stats` and `types` are computed over the visible queryset, and `is_duplicate` only reflects your org.
- Audit trail: `AuditEvent(id, org, actor, action, file_id, ip, user_agent, metadata JSON, created_at)`, written in the same transaction as the action (upload, download, delete, restore, share, permission change, login). It is append-only (no update or delete grants at the DB level), exportable, and also feeds item 7's outbox.

Rollout: (1) Add the models with nullable FKs. (2) Create a "Default" org and move every existing `File`/`StoredBlob` into it in a batched data migration, owned by a bootstrap admin. (3) Deploy auth in permissive mode (`AUTH_ENFORCE=False`, logging who would be denied). (4) Enforce. (5) Contract: make the FKs `NOT NULL` and swap the unique constraint. The UI adds a login redirect, a user menu, and the role on each row.

Risks and trade-offs: per-tenant dedup lowers savings, though within-org savings remain. ACL joins on list queries need the `(principal_user, file)` index and, at scale, a denormalised `visible_to` approach or caching. JWT revocation is hard, so keep access tokens short (5 to 15 min). Session auth needs CSRF: the existing `CsrfViewMiddleware` applies once `SessionAuthentication` is on, so the SPA must send `X-CSRFToken`. Auth is the prerequisite for items 6 and 9 and for `deleted_by` in item 3, and it is best done on PostgreSQL (item 7).

---

## 6. Share functionality

Problem: once files are private (item 5), users need Drive-style sharing with specific people, with roles, and through links.

Proposed design:
- Share with a person by email and role. If the email maps to an existing user, create a `FilePermission` immediately. Otherwise create a pending invite with a signed, single-use token sent by email. Accepting after sign-in binds it to the account, but only if the authenticated email matches (or the domain policy allows it).
- Link sharing: an unguessable token (`secrets.token_urlsafe(32)`, stored hashed), a scope (`anyone_with_link` or `org_only`), a role (`viewer` only by default), and optional `expires_at`, password (argon2 hash) and `max_downloads`.
- Any grant, invite or link can be revoked. The effect is immediate because every download re-checks the ACL.
- Notifications go through Amazon SES, sent async from the worker with templated emails ("X shared 'report.pdf' with you"), with bounce and complaint handling via SNS.

Components and data-model changes:
```python
class ShareInvite(models.Model):
    file = models.ForeignKey(File, on_delete=models.CASCADE, related_name='invites')
    email = models.EmailField(db_index=True)
    role = models.CharField(max_length=8)
    token_hash = models.CharField(max_length=64, unique=True)   # sha256 of token
    invited_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    expires_at = models.DateTimeField()
    accepted_at = models.DateTimeField(null=True); revoked_at = models.DateTimeField(null=True)

class ShareLink(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4)
    file = models.ForeignKey(File, on_delete=models.CASCADE, related_name='links')
    token_hash = models.CharField(max_length=64, unique=True)
    scope = models.CharField(max_length=16, choices=[('anyone',)*2, ('org',)*2])
    role = models.CharField(max_length=8, default='viewer')
    password_hash = models.CharField(max_length=128, blank=True)
    expires_at = models.DateTimeField(null=True); revoked_at = models.DateTimeField(null=True)
    max_downloads = models.PositiveIntegerField(null=True); download_count = models.PositiveIntegerField(default=0)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
```
| Endpoint | Purpose |
|---|---|
| `GET /api/files/{id}/shares/` | List grants, invites and links (owner/admin). |
| `POST /api/files/{id}/shares/` `{email, role, notify}` | Grant or invite. |
| `PATCH/DELETE /api/files/{id}/shares/{share_id}/` | Change role or revoke. |
| `POST /api/files/{id}/links/` `{scope, expires_at, password, max_downloads}` | Returns the URL with the token once. |
| `DELETE /api/files/{id}/links/{link_id}/` | Revoke. |
| `POST /api/invites/accept/` `{token}` | Authenticated accept. |
| `GET /api/s/{token}/` and `POST /api/s/{token}/download/` `{password?}` | Public link resolution. A correct password gives a short-lived signed cookie. Rate-limited. |
| `GET /api/files/?shared_with_me=true` | "Shared with me" view. |

- The ACL check on download happens in one place, `services.authorize_download(user, file, link=None)`. It requires an alive file (item 3), a `clean` scan (item 1), an unrevoked and unexpired grant or link, and a passing password check. It then increments `download_count` atomically (`F('download_count') + 1` with a conditional `UPDATE ... WHERE download_count < max_downloads`) and writes an `AuditEvent`.
- Tokens: `django.core.signing.TimestampSigner` for invite emails, or random tokens with hashed storage. The second is preferred, because revocation needs a DB lookup anyway.
- UI: a share dialog (people picker, role dropdown, link toggle with expiry and password), a "Shared with me" tab, and share icons on rows.

Rollout: behind the `sharing` feature flag. Start with internal (org-only) sharing and person grants, then invites, then public links (after a security review, rate limits and abuse reporting). Sharing needs item 5; public links also need item 1, and notifications need SES and the worker.

Risks and trade-offs: public links can be used for data exfiltration and malware distribution, so require item 1's `clean` status, default to org-only, enforce a maximum expiry, and give org admins a "disable public links" policy. To avoid email enumeration through invite responses, always answer "invite sent". Sharing across orgs reintroduces cross-tenant reads, which is safe because access goes through the ACL and not through dedup.

---

## 7. Centralised storage: PostgreSQL, S3, ClickHouse

Problem: SQLite allows one writer, its file must sit on local disk, and FTS5 is SQLite-only. Media lives on one volume, and `flock` is per host. Analytics questions ("top downloaded files", "dedup savings per org over time") would hit the transactional DB.

### 7a. PostgreSQL (Amazon RDS / Aurora) as system of record
| SQLite today | PostgreSQL replacement |
|---|---|
| FTS5 trigram `files_file_fts` + triggers (migration `0003`, which is skipped on non-SQLite) | `CREATE EXTENSION pg_trgm;` plus `GinIndex(fields=['original_filename'], opclasses=['gin_trgm_ops'])` via `django.contrib.postgres` (`TrigramExtension`). `filter_search` keeps the `connection.vendor` branch: on Postgres, `original_filename__icontains` (an ILIKE) uses the trigram GIN index directly. Optional `TrigramSimilarity` for fuzzy ranking. |
| Writer serialisation by the SQLite lock | Real concurrency. `delete_file` must lock with `StoredBlob.objects.select_for_update().get(pk=blob.pk)` inside the transaction before the reference check. Uploads attaching to an existing blob take `FOR SHARE` (or rely on the FK check plus retry as today). That closes the "last reference deleted while a new one is attached" race, which SQLite currently prevents by serialising writers. |
| `fcntl.flock` capacity lock | A DB row lock: `StorageQuota(org, limit_bytes, used_bytes)`, `select_for_update()` on the org's row around check + insert, and `used_bytes` updated in the same transaction (which also gives O(1) stats). With S3 there is no disk-full condition, so the guard becomes a pure quota. |
| `503` on `database is locked` | Map `OperationalError` serialisation and deadlock errors (`40001`, `40P01`) to a retry inside the service (tenacity, 3 attempts), then `503`. |
| `DJANGO_DB_TIMEOUT` | `statement_timeout`, `lock_timeout` per connection. PgBouncer (transaction mode) or RDS Proxy for many gunicorn workers. |

Settings: `dj-database-url` from `DATABASE_URL`, `CONN_MAX_AGE=60`, `CONN_HEALTH_CHECKS=True`. Run the concurrency suite against Postgres in CI (as a service container).

### 7b. S3 for blobs
- `django-storages` `S3Boto3Storage` replaces `FileSystemStorage`. Keys stay content-addressed (`blobs/<org_id>/<h[:2]>/<h>`) and never include the user's name or extension, which keeps today's "no executable extension" property.
- Encryption choice:
  - Keep app-level AES-GCM (recommended initially): no format change, `crypto.py` keeps working, keys stay out of AWS's hands, and migration is a byte copy.
  - Switch to SSE-KMS: allows presigned direct download (S3 decrypts), per-org CMKs and CloudTrail auditing of key use, but trusts AWS with plaintext access.
  - Hybrid: SSE-KMS plus app-level encryption, with downloads streamed through the app. Presigned URLs are then impossible for encrypted blobs.
  - Recommended end state: SSE-KMS with a per-org CMK and app-level encryption retired, which allows presigned GETs. Do this only after the threat model accepts it.
- Presigned URLs: `GET /api/files/{id}/download/` authorises (item 6), then returns `302` to a presigned S3 URL (60s TTL, `ResponseContentDisposition=attachment; filename*=UTF-8''…`, `ResponseContentType`). This removes the Django streaming bottleneck noted in Known Limitations.
- Write ordering: keep the current pattern of writing bytes, then committing rows, and deleting bytes `on_commit` on failure. S3 `PutObject` with `If-None-Match: *` makes concurrent writers of the same key safe. Bucket settings: Block Public Access, versioning on, a lifecycle rule to expire non-current versions after 30 days, and Object Lock (governance) for legal hold (item 10).
- `cleanup_orphan_blobs` becomes an S3 Inventory diff job.

### 7c. ClickHouse for analytics
Postgres is a poor fit here. Analytics are append-only, high-volume (every download and search) and scan-heavy (group by time × org × type), so they would compete with OLTP for I/O and buffer cache. ClickHouse's columnar MergeTree compresses events about 10x and answers aggregates over 10^9 rows in under a second.

Event schema:
```sql
CREATE TABLE filevault.events (
  event_id      UUID,
  event_time    DateTime64(3, 'UTC'),
  event_type    LowCardinality(String),  -- upload, download, delete, restore, search, share, link_access
  org_id        UUID,
  user_id       Nullable(UUID),
  file_id       Nullable(UUID),
  blob_sha256   Nullable(FixedString(64)), -- internal only; never exposed via API
  file_type     LowCardinality(String),
  size_bytes    UInt64,
  is_duplicate  UInt8,
  search_query_hash Nullable(String),       -- hash, not raw text (privacy)
  result_count  Nullable(UInt32),
  latency_ms    UInt32,
  client        LowCardinality(String),    -- web, api, mcp
  ip_prefix     String                     -- /24 truncated
) ENGINE = MergeTree
PARTITION BY toYYYYMM(event_time)
ORDER BY (org_id, event_type, event_time)
TTL event_time + INTERVAL 400 DAY;
```
Ingestion uses a transactional outbox:
- `OutboxEvent(id, payload JSONB, created_at, published_at NULL)` is inserted in the same DB transaction as the action, so no events are lost or invented.
- A relay (worker) reads `published_at IS NULL ... FOR UPDATE SKIP LOCKED LIMIT 500` and publishes to Kafka (MSK) or Kinesis. ClickHouse consumes via a Kafka engine table plus a materialised view, or via Kinesis Firehose to S3 and then the `s3()` table function.
- A simpler start is a batch job every minute that `INSERT`s outbox rows into ClickHouse over HTTP and marks them published, with idempotency through `ReplacingMergeTree(event_id)` or an insert dedup token.

Example dashboards and queries (Grafana ClickHouse datasource):
```sql
-- Dedup savings per org per day
SELECT org_id, toDate(event_time) d,
       sumIf(size_bytes, is_duplicate=1) AS saved_bytes,
       sum(size_bytes) AS logical_bytes
FROM events WHERE event_type='upload' GROUP BY org_id, d ORDER BY d;

-- Top downloaded files last 7 days
SELECT file_id, count() n FROM events
WHERE event_type='download' AND event_time > now() - INTERVAL 7 DAY
GROUP BY file_id ORDER BY n DESC LIMIT 20;

-- Search quality: zero-result rate and p95 latency
SELECT toStartOfHour(event_time) h, avg(result_count=0) zero_rate, quantile(0.95)(latency_ms) p95
FROM events WHERE event_type='search' GROUP BY h ORDER BY h;
```
Other dashboards: uploads and downloads per hour by type, storage growth versus quota, link-share access by country (to spot anomalies such as a public link suddenly hit 10k times), and malware detections over time.

Rollout (SQLite to Postgres, disk to S3):
1. CI runs the full test suite on Postgres. Add the `pg_trgm` migration (Postgres-only `RunSQL`/`TrigramExtension`) and the `select_for_update` change.
2. Copy blobs to S3 (`aws s3 sync` of `media/uploads/` to the bucket, keys identical). They are already encrypted, so this is a byte copy.
3. In a maintenance window (writes off via a read-only flag): `dumpdata`/`loaddata` or `pgloader`, verify row counts and run the storage-consistency check from the concurrency harness, switch `DATABASE_URL` and `STORAGES`, and re-enable writes. Zero downtime would need dual-write plus backfill, which is more work and only worth it with real users.
4. Analytics: deploy the outbox first (it only inserts), then the relay, then ClickHouse. Analytics can lag without affecting the product.

Risks and trade-offs: more moving parts (RDS, S3, MSK, ClickHouse) and more cost. Start with RDS + S3 and add ClickHouse when product analytics are needed. Postgres `icontains` on 1 or 2 char terms uses the trigram GIN index poorly (the same limitation as today's fallback). Presigned URLs leak if pasted; the 60s TTL limits the damage. 7a and 7b are required for item 4 phase 2, and item 5 tenancy is easiest after 7a.

---

## 8. CI/CD: test, then staging, then production

Problem: there is no pipeline. `start.sh` runs `migrate` on every container start, which with multiple replicas means racing migrations and schema changes landing before old pods drain.

Branch model: `feature/* → test → staging → production`. Promotion is a fast-forward PR between long-lived branches. Images are built once (on merge to `test`) and promoted by digest; nothing is rebuilt for staging or prod.

```mermaid
flowchart LR
  PR[PR to test] --> L[Lint: ruff, eslint, prettier]
  L --> T[Type-check: mypy, tsc --noEmit]
  T --> U[Unit tests: backend excl. concurrency, jest]
  U --> C[Concurrency tests: gunicorn x Postgres + SQLite]
  C --> M[Migration checks: makemigrations --check, squawk/lint-migrations]
  M --> SEC[Security: pip-audit, npm audit, trivy, gitleaks]
  SEC --> MERGE{Merge to test}
  MERGE --> B[Build backend + frontend images once, push to ECR, sign with cosign]
  B --> EPH[Ephemeral env: helm install pr-ns]
  EPH --> E2E[Playwright E2E incl. multi-user, drag-drop, client-access]
  E2E --> PST{PR test to staging}
  PST --> DBS[Snapshot staging DB]
  DBS --> MIG1[Migrate job: expand only]
  MIG1 --> DS[Deploy staging by digest]
  DS --> SM[Smoke tests + Locust load test, SLO gates]
  SM --> PPR{PR staging to production}
  PPR --> APP[[Manual approval: GitHub environment reviewers]]
  APP --> DBP[RDS snapshot + PITR mark]
  DBP --> MIG2[Migrate job]
  MIG2 --> BG[Blue-green or rolling deploy by digest]
  BG --> PSM[Prod smoke + canary metrics]
  PSM -->|SLO breach| RB[Automatic rollback to previous digest]
```

Per-branch workflows (GitHub Actions):
| Workflow | Trigger | Jobs |
|---|---|---|
| `ci.yml` | PR to any branch | lint, type-check, unit, concurrency (Postgres service container), migration lint, security scans. Required checks. |
| `build.yml` | push to `test` | `docker buildx` with cache, push `ecr/filevault-backend@sha256:…`, SBOM (syft), cosign sign, write the digest to a release manifest artifact. |
| `deploy-test.yml` | after build | ephemeral namespace per PR (`helm upgrade --install pr-123`), Playwright E2E (reusing `frontend/e2e` with `E2E_SKIP_DOCKER=1` against the env URL), teardown. |
| `deploy-staging.yml` | push to `staging` | snapshot, migrate job, deploy, smoke, `locust --headless -u 100 -r 10 -t 5m` with gates (p95 < 500 ms, error rate < 1%, zero 5xx), using the existing `locustfile.py`. |
| `deploy-prod.yml` | push to `production` | `environment: production` (required reviewers, wait timer), snapshot, migrate, deploy, smoke, auto-rollback. |

Environments and secrets: GitHub Environments `test`, `staging` and `production`, each with its own OIDC role to AWS (`aws-actions/configure-aws-credentials`, no long-lived keys). App secrets stay in AWS Secrets Manager (synced by External Secrets) and never go into GitHub. Branch protection: required reviews, linear history, required checks, and no direct pushes to `staging`/`production`.

Deploy strategy: routine releases roll out (`maxUnavailable: 0`, `maxSurge: 25%`) behind the readiness probe. Risky releases use blue-green via Argo Rollouts (or two ALB target groups) with a canary step: 10% for 10 min, analysis on error rate and p95, then 100%.

### Zero-downtime migrations
At every moment, the running code (old and new versions together) must work with the current schema. Schema changes therefore go expand, then migrate, then contract, spread across releases.

| Change | Release N (expand) | Release N+1 | Release N+2 (contract) |
|---|---|---|---|
| Add column (`deleted_at`, `scan_status`) | Add nullable or with a DB default; code tolerates absence. | Code writes/reads it. | Optionally `NOT NULL` (after backfill). |
| Rename (`file_type` to `declared_type`) | Add new column; dual-write both. | Backfill in batches; read new. | Stop writing old; drop old in a later release. Never rename in one step. |
| Drop column | Stop reading/writing in code (keep the field, `db_column` unchanged); deploy. | Remove from the model with `SeparateDatabaseAndState`. | Drop the column. |
| Swap unique (`sha256` to `(org, sha256)`) | Add the new constraint (Postgres: `CREATE UNIQUE INDEX CONCURRENTLY`, then `ADD CONSTRAINT … USING INDEX`). | Code uses org-scoped lookups. | Drop the old unique. |
| New index | `AddIndexConcurrently` (`django.contrib.postgres.operations`) in a migration with `atomic = False`. | | |
| Add FK / NOT NULL | `NOT VALID` constraint, then `VALIDATE CONSTRAINT` in a separate migration (no long `ACCESS EXCLUSIVE` lock). | | |

Practices:
- Run backfills in batches as management commands or Celery tasks (`UPDATE … WHERE id IN (SELECT id … LIMIT 1000)`, sleep, resumable by watermark), outside schema migrations.
- Set `lock_timeout = '5s'` in migration sessions so a blocked `ALTER` fails fast instead of queueing every query behind it, then retry later.
- Run migrations as a separate Job before rollout (Helm `pre-upgrade` hook). Remove `migrate` from `start.sh` for Kubernetes and keep it for compose and local use.
- CI checks: `makemigrations --check`, `django-migration-linter` / `squawk` to flag unsafe operations (non-concurrent index, `ALTER TYPE`, rename, `NOT NULL` without default), and a backward-compatibility test that runs release N-1's test suite against release N's schema.
- Feature flags (`django-waffle` or Unleash) separate deploy from release: soft delete, scanning gates, sharing and auth enforcement all ship dark and are switched on per environment or org.
- SQLite caveat: Django rebuilds SQLite tables for many `ALTER`s, which drops the FTS triggers (noted in migration `0003`). Until Postgres, any migration touching `files_file` must recreate the triggers and run `rebuild`.

Rollback strategy:
- App: redeploy the previous image digest (`helm rollback`). This is safe because the schema is always backwards compatible with N-1.
- Schema: never auto-reverse migrations in prod. Expand migrations are harmless to leave in place. A bad contract migration is restored from the pre-migrate snapshot or PITR, which is why every staging and prod deploy takes a snapshot.
- Flags are the first lever and need no deploy.

`ci.yml` can start immediately. The environment and Postgres-specific parts follow items 4 and 7.

---

## 9. Agent-friendly FileVault: MCP server

Problem: agents (Claude, IDE assistants, internal automations) should be able to search, fetch and manage vault files safely. Exposing every endpoint as a tool bloats the model's context and widens the blast radius.

Proposed design: a separate service, `filevault-mcp` (Python `mcp` SDK / FastMCP), that is a thin client of the existing REST API. It has no business logic and no DB access, so dedup, scanning, ACLs, quota and audit stay enforced in one place.

- Transports: `stdio` for local use (e.g. `claude mcp add filevault -- filevault-mcp --api-url http://localhost:3000/api`) and Streamable HTTP for remote use (`https://www.filevault.<yourname>.dedyn.io/mcp`), with OAuth 2.1 (MCP authorization spec) against the same IdP as item 5. The MCP server exchanges or forwards the user's token to the API, so agents act as the user and never as a superuser.
- Progressive disclosure through a tool menu. Only three tools are always loaded:

| Always-loaded tool | Purpose |
|---|---|
| `list_tool_groups` | Returns groups with one-line descriptions, required scopes, and whether each is enabled. |
| `enable_tool_group(group)` | Registers that group's tools for the session and emits `notifications/tools/list_changed`. Scope-checked. |
| `describe_tool(name)` | Returns the full schema and examples for one tool without enabling the whole group. |

| Group | Tools | Required scope | Notes |
|---|---|---|---|
| `read` | `search_files`, `list_files`, `get_file_metadata`, `get_download_link` | `files:read` | Read-only, safe default. |
| `write` | `upload_file`, `rename_file`, `delete_file`, `restore_file`, `share_file` (after item 6) | `files:write` | Destructive tools need confirmation. |
| `admin` | `purge_trash`, `set_quota`, `rescan_blob`, `list_audit_events` | `files:admin` | Org admins only. |
| `analytics` | `get_stats`, `query_usage` (canned ClickHouse queries, no raw SQL) | `analytics:read` | |

Example tool schemas:
```json
{
  "name": "search_files",
  "description": "Search vault files by filename substring and filters. Returns at most `limit` files, newest first.",
  "inputSchema": {
    "type": "object",
    "properties": {
      "query":          {"type": "string", "maxLength": 10000, "description": "Substring of filename (3+ chars uses the trigram index)"},
      "file_type":      {"type": "array", "items": {"type": "string"}, "description": "MIME types, e.g. application/pdf"},
      "min_size":       {"type": "integer", "minimum": 0},
      "max_size":       {"type": "integer", "minimum": 0},
      "uploaded_after": {"type": "string", "format": "date"},
      "uploaded_before":{"type": "string", "format": "date"},
      "ordering":       {"type": "string", "enum": ["-uploaded_at", "uploaded_at", "size", "-size", "original_filename", "-original_filename"]},
      "limit":          {"type": "integer", "minimum": 1, "maximum": 100, "default": 20}
    }
  },
  "annotations": {"readOnlyHint": true, "openWorldHint": false}
}
```
```json
{
  "name": "delete_file",
  "description": "Move a file to trash (restorable for 30 days). Call once without confirm to get a preview; repeat with the returned confirm_token to execute.",
  "inputSchema": {
    "type": "object",
    "required": ["file_id"],
    "properties": {
      "file_id":       {"type": "string", "format": "uuid"},
      "confirm_token": {"type": "string", "description": "Token from the preview call; valid 60s"}
    }
  },
  "annotations": {"destructiveHint": true, "idempotentHint": true}
}
```
```json
{
  "name": "upload_file",
  "description": "Upload a file. Provide content_base64 (≤10MB, the current server limit) or a local path (stdio transport only).",
  "inputSchema": {
    "type": "object",
    "required": ["filename"],
    "properties": {
      "filename":       {"type": "string", "maxLength": 10000},
      "content_base64": {"type": "string"},
      "path":           {"type": "string"}
    }
  }
}
```
How tools map to the REST API:
| Tool | REST call |
|---|---|
| `search_files` / `list_files` | `GET /api/files/?search=&file_type=a,b&min_size=&max_size=&uploaded_after=&uploaded_before=&ordering=&page_size=` (`file_type` is a comma-separated IN list) |
| `get_file_metadata` | `GET /api/files/{id}/` |
| `get_stats` | `GET /api/files/stats/` (+ `GET /api/files/types/`) |
| `upload_file` | `POST /api/files/` multipart `file` + `filename` (the separate field the API already uses for names longer than 255) |
| `get_download_link` | `GET /api/files/{id}/` returns `download_url`; after item 7, a presigned URL. The MCP never streams file bytes into the model context by default. |
| `delete_file` | `DELETE /api/files/{id}/` (soft delete after item 3) |
| `share_file` | `POST /api/files/{id}/shares/` (item 6) |

Safety controls:
- Destructive tools use a two-step preview and `confirm_token` (an HMAC of tool + args + session, 60s TTL), plus the MCP `destructiveHint` so clients prompt the human. Soft delete (item 3) makes mistakes recoverable.
- `enable_tool_group` fails if the token lacks the group's scope, and the API re-checks anyway.
- Rate limits per token and per tool (e.g. 60 reads/min, 10 writes/min, 1 bulk delete/min) in the MCP server, plus DRF throttles on the API (item 10). MCP errors carry `retry_after`.
- Output hygiene: truncate lists, never return blob hashes (consistent with the API), and mark file contents and filenames as untrusted data in tool descriptions, since filenames can carry prompt injection.
- Audit: an `X-Client: mcp` header, recorded as `client=mcp` in `AuditEvent` and ClickHouse events.

Rollout: the `read` group over stdio first, which needs no API changes today because the API has no auth. Remote HTTP with OAuth follows item 5, `write` follows item 3 (and `share_file` item 6), and `analytics` follows item 7c.

Risks and trade-offs: an agent acting with the user's full rights can exfiltrate data, so offer narrower agent-specific tokens (read-only, folder-scoped). Not every client supports the dynamic `tools/list_changed` flow; for those, fall back to a static, read-only tool set.

---

## 10. Other recommended items

| Item | Design sketch |
|---|---|
| Resumable/chunked uploads (tus) and larger limits | `tusd` sidecar or `django-tus`, or S3 multipart. Hash incrementally per chunk (`hashlib.sha256` state per upload session) so dedup still works without re-reading. Raise `MAX_UPLOAD_SIZE` per plan; the Content-Length pre-check in `views.create` becomes a per-session limit. |
| Presigned direct-to-S3 uploads | `POST /api/uploads/` returns a presigned POST to `staging/<uuid>`; the client uploads directly; `POST /api/uploads/{id}/complete` triggers a worker that hashes, scans and moves to `blobs/<org>/<h>` (or dedups and deletes the staging object). Removes upload traffic from Node and gunicorn. Hashing stays server-side (no client-supplied hash, keeping today's security rule). |
| File versioning | `FileVersion(file, blob FK PROTECT, version_no, created_by, created_at)`; `File.current_version`. Versions dedupe against blobs. Restore = new version pointing at an old blob. |
| Audit log | `AuditEvent` (item 5), append-only, admin UI and CSV export, shipped to ClickHouse and S3 (Object Lock) for tamper evidence. |
| Rate limiting / throttling | DRF `ScopedRateThrottle` with a Redis cache (`upload: 30/min`, `download: 300/min`, `search: 120/min`), per user, or per IP before auth; ALB/WAF rate rules at the edge. The SPA should honour `Retry-After` on both `429` and the existing `503` (it does not retry today). |
| Observability | Tracing: OpenTelemetry (`opentelemetry-instrumentation-django`, `-psycopg`, `-botocore`) to Tempo/X-Ray, with `server.js` forwarding `traceparent`. Logs and metrics are covered in [item 11](#11-logging-and-metrics). Alerts: 5xx > 1%, p95 > 1s, any integrity failure, disk/quota > 90%, clamd down, outbox lag > 5 min. |
| Backups and DR | RDS automated backups + PITR (RPO ≤ 5 min), cross-region snapshot copy; S3 versioning + Cross-Region Replication (RPO ~15 min); encryption keys in KMS multi-region keys (losing the key = losing all data, so test restores). Target RTO 1h. Quarterly restore drill that runs the storage-consistency check from the concurrency harness on the restored copy. Until then (SQLite): hourly `sqlite3 .backup` + media sync to S3. |
| Retention / legal hold | `RetentionPolicy(org, days, applies_to_type)`, `File.legal_hold` (blocks soft/hard delete and purge, enforced in `services.delete_file`); S3 Object Lock for held blobs. The purge job respects both. |
| Push updates (SSE/WebSockets) | Replace 5s polling: Django Channels or a small SSE endpoint (ASGI via uvicorn) fed by Postgres `LISTEN/NOTIFY` or Redis pub/sub; events `file.created/deleted/restored` scoped per org/ACL. React Query `invalidateQueries` on each event; keep polling as a fallback (e.g. 60s). |
| OpenAPI / Swagger | `drf-spectacular`: `/api/schema/`, `/api/docs/`. Annotate custom actions (`download`, `stats`, `types`) and the error codes (`507`, `503`, `409`, `422`). Generate the TS client for the frontend and the MCP tool schemas from it. |
| Accessibility and i18n | axe-core in Playwright, keyboard-operable drop zone, ARIA live region for upload status, focus management in dialogs; `react-i18next` with ICU plurals; `Intl.NumberFormat` for sizes and `Intl.DateTimeFormat` for dates; RTL check (connects to the bidi filename normalisation in item 2). |
| Cursor pagination and cached stats | `CursorPagination` on `(-uploaded_at, id)` for the list (no `COUNT(*)`), keeping page numbers only for small filtered sets. Stats from counters maintained in the same transaction (`OrgStorageCounters`: files, logical_bytes, physical_bytes, unique_blobs), or ClickHouse for historical trends. Addresses the Known Limitations in the README. |

---

## 11. Logging and metrics

Problem: the backend modules call `logging.getLogger(__name__)` (lock timeouts in `exceptions.py`, capacity rejections and blob restores in `services.py`, missing content and integrity failures in `views.py`), but there is no `LOGGING` setting. Output is Django's default plain text on the console, with no request ID to tie a log line to a request, and nothing exports metrics. With several replicas behind a load balancer (item 4), finding why one upload failed means searching unstructured text across pods.

Common groundwork, needed whichever backend is chosen:
- A `LOGGING` dict in `core/settings.py` that uses `python-json-logger` (`pythonjsonlogger.jsonlogger.JsonFormatter`) to write one JSON object per line to stdout, with `timestamp`, `level`, `logger`, `message`, `request_id`, `method`, `path`, `status`, `duration_ms` and, after item 5, `org_id` and `user_id`.
- A shared module, `files/logging.py` or `core/logging.py`, that holds the request-ID context (`contextvars`), a logging filter that adds it to every record, and a `get_logger(name)` helper so modules do not configure logging themselves.
- Request-ID middleware: read `X-Request-ID` from `server.js` (which should generate one when it is missing and forward it), or create a UUID, and echo it in the response header so a user-reported error can be matched to its log lines. Later this can come from the OpenTelemetry trace ID (item 10, Observability).
- Log levels per environment through `DJANGO_LOG_LEVEL`: `DEBUG` locally, `INFO` in test and staging, `WARNING` for noisy libraries (`django.db.backends`) and `INFO` for the app in production.
- Never log secrets or file contents: no `SECRET_KEY` or encryption keys, no request bodies, no `Authorization` or cookie headers, no presigned URLs or share tokens. Blob hashes stay internal, as they are in the API. A redaction filter that drops known sensitive keys, plus a unit test that greps captured logs for a test key, guards against regressions.

Option A: ship logs to ELK (Elasticsearch, Logstash or Filebeat, Kibana).
- Filebeat runs as a DaemonSet on EKS (or as a compose service on EC2), reads container stdout, and ships JSON lines to Logstash for parsing and enrichment, or straight to Elasticsearch through an ingest pipeline. Kibana provides search, saved queries per `request_id`, and dashboards. Amazon OpenSearch Service is the managed equivalent.
- Pros: full-text search over every event, which suits incident debugging and audit-style questions ("every request from this IP yesterday"). Structured fields make filtering by status, path or org cheap. One place for backend, `server.js` and worker logs.
- Cons: Elasticsearch is heavy to run (memory, shard sizing, index lifecycle management for retention) and storage cost grows with log volume. Counts and latency percentiles derived from logs are slower and less precise than real metrics, and alerting needs extra setup (Kibana alerting or ElastAlert).

Option B: metrics with Prometheus and Grafana.
- `django-prometheus` adds a `/metrics` endpoint with request counts, latency histograms by view, and DB query metrics. Custom counters cover vault behaviour: `filevault_upload_bytes_total{dedup="hit|miss"}`, `capacity_rejections_total`, `db_lock_timeouts_total` (today's 503s), `integrity_failures_total` (today's `ContentIntegrityError`), `scan_results_total`. gunicorn runs several worker processes, so the exporter needs multiprocess mode (`PROMETHEUS_MULTIPROC_DIR`).
- Prometheus scrapes the pods (ServiceMonitor on EKS), Grafana shows dashboards (request rate, p95 latency, dedup hit rate, capacity headroom), and Alertmanager sends the alerts listed under Observability in item 10. `/metrics` must not be reachable through the public ingress.
- Pros: cheap to store, fast queries, and alerting on rates and percentiles works out of the box. It fits the HPA custom metric in item 4 (Prometheus Adapter). The load-test SLO gates in item 8 can read the same numbers.
- Cons: metrics say that something is wrong but not which request; there is no per-event detail. High-cardinality labels (file IDs, user IDs, filenames) must be avoided or Prometheus memory grows quickly.

Recommendation: the two answer different questions, so the end state uses both, with JSON logs and Prometheus metrics joined by `request_id` and trace IDs. Order of work: the groundwork first (it is cheap and useful even with plain `docker compose logs`), then Prometheus + Grafana because alerting matters most once the service has users, then ELK or OpenSearch when log search across replicas becomes a daily need. On phase 1 EC2, CloudWatch Logs can take the JSON lines before either stack exists.

Rollout: (1) `LOGGING` config, shared logger module, request-ID middleware and redaction test, deployed with no behaviour change. (2) `django-prometheus` and the custom counters, with `/metrics` on an internal port or path. (3) Grafana dashboards and alerts. (4) Filebeat/Logstash and Kibana, with an index lifecycle policy (for example 14 days hot, 90 days total).

Risks and trade-offs: JSON logs are harder to read locally, so keep a plain-text formatter when `DEBUG=True`. Logging per request adds a little latency and a lot of volume at the load-test rates (about 700 req/s at saturation), so sample or drop successful health-check and `/metrics` requests. Two observability stacks mean two systems to operate; a managed service (Amazon OpenSearch, Amazon Managed Prometheus and Grafana) reduces that at a cost.

---

## 12. Prioritised roadmap

| Phase | Items | Rationale |
|---|---|---|
| 0. Hardening (weeks 1-2) | 8 (CI part: `ci.yml`, lint, tests, image build), 10 OpenAPI, 2 (magic bytes + filename normalisation), 3 soft delete, 4 phase 1 (EC2 + ALB + TLS + Secrets Manager + backups), 11 logging groundwork (JSON logs, request IDs, redaction) | Cheap, low risk, no new infrastructure. Soft delete removes the worst failure (irreversible deletes in a shared, unauthenticated vault). CI protects everything after it. |
| 1. Safety (weeks 3-5) | 1 malware scanning (async + quarantine), job queue, rate limiting, 11 Prometheus + Grafana metrics and alerts | Scanning must exist before files are shared outside the uploader. The queue is shared infrastructure for 1, 2 (CDR), 3 (purge), 6 (email) and 7c (outbox). |
| 2. Identity (weeks 5-9) | 7a PostgreSQL, 5 auth + RBAC + tenant-scoped dedup + audit | Postgres first, so tenancy migrations (constraint swaps, concurrent indexes) use the safe Postgres patterns. Auth closes the `AllowAny` hole and the dedup existence oracle. |
| 3. Scale-out (weeks 9-13) | 7b S3 + presigned downloads, 4 phase 2 EKS + Helm, 8 full pipeline (ephemeral envs, staging load tests, blue-green), backups and DR, 11 central log search (ELK or OpenSearch) | A stateless backend is only possible after 7a and 7b; horizontal scaling and zero-downtime deploys follow. Central logs matter once there are several replicas. |
| 4. Collaboration (weeks 13-17) | 6 sharing (org, then invites, then public links), 9 MCP server (read, then write), push updates, cursor pagination/counters | Builds on ACLs and scanning. MCP read tools could ship earlier over stdio as a demo. |
| 5. Depth (later) | 7c ClickHouse + outbox, 2 CDR, versioning, resumable/presigned uploads, retention/legal hold, a11y/i18n | Useful once usage, file sizes or compliance needs justify the extra systems. |
