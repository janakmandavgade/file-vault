# Request flows (v2)

## Sign up / sign in
1. On load, the SPA calls `GET /api/auth/me/`. That sets `csrftoken` and returns 401 when signed out, which leads to `/login`.
2. `POST /api/auth/login/` with `X-CSRFToken`:
   - the session cookie is set;
   - the previous session of that user is deleted and marked "replaced";
   - the SPA clears its query cache and opens `/`.
3. Every later API call carries the session cookie. A 401 sends the SPA back to `/login`; with `code=session_replaced`, the login page explains that another device signed in.

## Upload (resumable)
1. Hash each chunk in the browser.
2. `POST /api/uploads/` returns `missing`.
3. `PUT` the missing chunks, 3 in parallel, retrying 5xx/429/network errors with backoff.
4. `POST /api/uploads/{id}/complete/`. If it returns 409 with `missing`, send those chunks and complete again.
5. Pause aborts the in-flight requests and keeps the localStorage record. Picking the same file later calls `GET /api/uploads/{id}/` and sends only what is missing.

## Download
1. A plain `<a href="/api/files/{id}/download/">`, so the browser streams the file with its cookie.
2. The server checks for a cache entry:
   - hit: it decrypts one sequential file, and Range works;
   - miss: it streams the chunks and, if it wins the Redis lock, writes the cache entry while streaming.

## Delete
- `DELETE /api/files/{id}/` removes the references and gives back the quota. The chunks go later: the worker runs GC after the grace period, and the cache entry is dropped when no file uses that content any more.
- `DELETE /api/folders/{id}/` does the same recursively.
