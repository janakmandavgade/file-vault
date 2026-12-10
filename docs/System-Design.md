# System design (v2: chunked storage, accounts, Postgres + Redis)

This document covers the design decisions. The root README has the diagrams for the upload and download flows.

## Data model

```
accounts_user (public)          id, username, password, used_bytes, quota_bytes, active_session_key
catalog.folder        (RLS)     id uuid, owner_id, parent_id, name        UNIQUE(owner,parent,name), one root per owner
catalog.file          (RLS)     id uuid, owner_id, folder_id, name, size, file_type, content_hash,
                                chunk_size, chunk_count, uploaded_at       UNIQUE(owner,folder,name), GIN trigram(name)
catalog.file_chunk    (RLS)     file_id, index, chunk_id -> chunkstore.chunk   (the DB1 -> DB2 reference)
catalog.upload_session (RLS)    id uuid, owner_id, folder_id, name, size, chunk_size, chunk_hashes text[], status, expires_at
catalog.upload_session_chunk    session_id, index, chunk_id               (pins received chunks against GC)
chunkstore.chunk                hash PK, size, stored_size, created_at, last_ref_at
```

- `content_hash` is the SHA-256 of the concatenated chunk hashes. It identifies a file's content and keys the shared download cache.
- There is no reference counter. References are rows in `file_chunk` and `upload_session_chunk`, so a popular chunk never becomes a hot row that every upload has to update.

## Invariants and how they hold under concurrency

1. **A committed chunk row has bytes on disk.**
   - A new chunk is written to a temp file, then `os.replace`d into place *inside* the transaction that inserts its row, and before the commit.
   - A crash between the two leaves at most a file with no row. The orphan sweep removes those.
2. **A referenced chunk is never collected.**
   - GC selects unreferenced rows older than the grace period with `FOR UPDATE SKIP LOCKED`.
   - Completing an upload takes `FOR SHARE` on the same rows.
   - The chunk PUT upserts the row, which locks it, and pins it in the same transaction.
   - GC deletes the files while it still holds the row locks, so a re-upload that waits on the lock writes fresh bytes afterwards.
   - If a row ever points at a missing file, the next upload of that chunk restores the bytes (self-heal).
3. **Quota is never exceeded.**
   - `UPDATE … SET used_bytes = used_bytes + n WHERE used_bytes <= quota - n` is a single conditional update.
   - Open uploads reserve their size when they are created.
4. **Unique names.** The `UNIQUE(owner, folder, name)` constraint, plus a retry loop that tries "name (2).ext" and so on, inside a savepoint.
5. **One session per user.**
   - Login deletes the previous session from the store and records its key in Redis as "replaced".
   - The middleware answers that key, or any session that isn't the user's `active_session_key`, with 401 `session_replaced`.
6. **Per-user isolation.**
   - Views filter on `owner=request.user`.
   - Postgres RLS (`owner_id = app.user_id`, set per request by the middleware for the `vault_app` role) is the second layer.
   - Child tables inherit visibility through `EXISTS` policies.

## Security notes

- **Cross-user dedup is invisible to clients.** The `missing` list counts only chunks the requesting user already holds, so hashes can't be used to claim content or to probe whether it exists.
- **Chunk bytes are always verified.** The server hashes what it receives and never trusts a client's claim.
- **Encryption at rest.** AES-256-GCM in 64 KiB blocks with a per-stream nonce prefix, and a last-block flag in the AAD, so truncation and appended data are both detected. A keyring supports rotation.
- **Downloads** are `attachment`, `nosniff` and served with `Content-Security-Policy: default-src 'none'; sandbox`.
- **SPA CSP:** `script-src 'self' 'wasm-unsafe-eval'`. WebAssembly is needed for SHA-256 hashing on plain-HTTP origins.
- **Login CSRF:** login and signup enforce CSRF even though they are anonymous.
- **Throttles** live in Redis, per IP and per username.

## Capacity on the Always Free VM

- **Throughput:** gunicorn runs 3 workers × 8 threads, so 24 transfers at once. Downloads stream in 64 KiB blocks.
- **Postgres:** 60 connections max. 24 come from the app plus the worker.
- **Disk:**
  - Chunks: deduplicated size + 32 bytes per 64 KiB (GCM tags) + a 16-byte header per chunk.
  - Download cache: bounded by `DLCACHE_MAX_BYTES`.
