> **Note:** this document describes v1 (shared vault on SQLite, whole-file dedup, no accounts). For the current design see [System-Design.md](System-Design.md), [Flow.md](Flow.md) and the root README.

# What makes this project different

The brief asks for two features on the starter app: file deduplication and search with filtering. A typical submission hashes each upload, skips duplicates, adds a few query parameters, and stops when the happy path works. This document lists what this submission does beyond that, and links to where each point is implemented and tested. The other docs cover the design in depth: [Features](Features.md), [System design](System-Design.md), [Flow](Flow.md) and [Future scope](Future-Scope.md).

## Deduplication

1. Content is stored once and referenced many times. `StoredBlob` holds each unique SHA-256 and `File` is the user-facing record, with a `PROTECT` foreign key, so a blob can't be deleted while a file still points at it. Each duplicate keeps its own name, type and upload time.
2. The server computes the hash, streaming the upload in chunks so memory stays flat. The client never sends a hash, because a client-supplied hash would let anyone claim to own a file they don't have.
3. Concurrent uploads of the same content are safe. A unique constraint on `sha256` decides the race, and a loser retries against the winner's blob (up to 3 times if a concurrent delete removes it in between). One test sends 100 simultaneous uploads of the same bytes and checks that exactly one blob exists.
4. Deletes are reference counted. The bytes go only when the last file that uses them is deleted, and only after the transaction commits, so a rollback never leaves a record pointing at missing content.
5. When two users delete the same file at once, exactly one gets 204 and the other gets 404. The delete is decided by its row count. A test hits one file with 100 concurrent deletes.
6. The UI explains duplicates: "Duplicate detected" with the bytes saved, a Duplicate badge in the list, and a stats panel with logical size, physical size, bytes saved and the savings percentage.

## Search and filtering

7. Filename search uses a SQLite FTS5 trigram index, kept in sync by triggers (migration `0003`), so substring search stays indexed as the table grows. Terms shorter than 3 characters fall back to `icontains`.
8. Filters combine freely: search, several file types at once, a size range, a date range, ordering and pagination. A test runs every pair of filters and compares the results with predicates computed in Python.
9. Bad input returns 400 with a field error. Contradictory input gets the same treatment (min size above max size, start date after end date), as do future dates and over-long search terms. The API never ignores bad input silently, and the UI shows the server's message.
10. Bounds are inclusive end to end. The backend uses `>=` and `<=`. The frontend converts KB to bytes with the minimum rounded up and the maximum rounded down, so typing 0.1 KB (102.4 bytes) can't let in a 102-byte file. If min and max are equal but no whole byte fits between them, the UI says so.
11. Filenames up to 10,000 characters work. Django truncates uploaded file names to 255 characters and drops multipart parts whose headers exceed 1,024 bytes, so the real name travels in its own form field. Tests cover 1, 10,000, 10,001 and 10,002 characters.

## Security

12. Files are encrypted at rest with AES-256-GCM in 64 KiB chunks. The format has a versioned header, a key ID, and a last-chunk flag in the authenticated data, so truncated or reordered chunks fail verification. Keys can be rotated: old keys stay able to decrypt, and `encrypt_blobs` converts content stored before encryption was turned on.
13. Downloads are verified before any bytes are sent. A tampered blob gives a 500 and a log entry, never corrupted data.
14. Uploaded content can't run in the browser. Stored blobs have no file extension, downloads are always attachments with `nosniff`, and download responses carry `Content-Security-Policy: default-src 'none'; sandbox`. The `/media` URL route was removed, so content is only reachable through the verified download endpoint.
15. I asked the AI for a security audit, and its findings were fixed:
    - CORS no longer allows every origin with credentials.
    - Control characters are stripped from filenames, and NUL is rejected, so newlines can't break download headers.
    - DRF's Basic and Session authentication are turned off. The app has no accounts, and they only cost CPU on password hashing.
    - The containers run as a non-root user.
16. A disk-space guard rejects uploads with 507 once disk usage, or an optional quota, would pass 98%. The check runs under a file lock, so parallel uploads can't all pass at the same moment. A test showed the race was real: with the lock removed, 37 uploads got in where only 30 fit. With the lock, exactly 30.

## Concurrency and reliability

17. SQLite runs in WAL mode with a 20-second busy timeout. Transactions write first, so they wait for the write lock instead of failing with "database is locked". A lock timeout becomes 503 with `Retry-After: 1`.
18. The concurrency tests run against a real multi-process gunicorn, the same server as production, with 100 simultaneous users per scenario. They cover uploads, deletes, downloads, filters and the capacity guard. A mock can't reproduce these races.
19. `GET /api/health/` checks the database and the storage directory. It returns 503 with no internal details when either fails, and the Docker health check uses it.
20. `cleanup_orphan_blobs` finds unreferenced blobs and stray files. It has a minimum file age so it never deletes an upload still in progress.

## Multi-user and multiple devices

21. The vault is shared, so every view polls every 5 seconds and refreshes when the tab regains focus. Uploads and deletes by other users show up without a reload. Deleting a file someone else already removed shows a clear message instead of an error, and a page emptied by other users' deletes falls back to page 1.
22. The app works from any device on the network with nothing to configure. The frontend calls a relative `/api`, and `server.js` proxies it to the backend, forwarding the original host. The project originally baked `localhost:8000` into the bundle, which broke every device except the host (found when Safari on a MacBook loaded nothing). An E2E test now opens the app by a different hostname so the bug can't return.
23. Drag and drop works, including a notice when several files are dropped and protection against the browser opening a file dropped outside the zone.

## Testing

24. 270 automated tests:
    - 173 backend tests (142 fast, plus 31 concurrency tests against gunicorn).
    - 63 frontend unit tests with Jest and React Testing Library.
    - 34 Playwright end-to-end tests against the real Docker stack, including a multi-user scenario.
25. One command, `run_tests.py`, runs all three suites and writes the reports to `test_reports/`: JUnit XML and logs per suite, Playwright's HTML report, and one `index.html` listing every test case.
26. The E2E tests run in their own Compose project (`filevault-e2e`) with their own volumes, so they never touch the developer's data.
27. Tests were checked by breaking the code on purpose. Removing the capacity lock made the race test fail. Putting back the old KB rounding failed 3 frontend tests. Disabling the FTS migration proved it was the cause of a 503 under concurrent deletes.
28. Every Mermaid diagram in the docs was run through the real Mermaid parser, and all 26 parse.

## Performance and load testing

29. Load testing is one command. `run_load_test.py` builds the production image, runs it on a separate port with fresh volumes, seeds files and runs Locust. It writes a Markdown report plus HTML and CSV to `load-test-reports/`, and the standard run must finish with 0 failures. It has three profiles: a quick check (about 1 minute), a stress run, and a ramp until requests fail.
30. The numbers are measured. One container reaches about 700 requests per second at saturation. 1,500 users is sustainable with p95 at 340 ms, and 2,000 users reaches the 1-second p95 limit. Requests have 0 failures up to 5,000 users and 7.1% failures at 6,000. The reports are in the repo.
31. A load-test failure rate of 0.06% was traced to gunicorn's 2-second keep-alive closing connections that clients were about to reuse. The keep-alive is now 30 seconds, and the failures are gone.
32. The frontend is a minified production build with long-lived caching for hashed assets, a strict CSP with no inline scripts, and skeleton rows that keep the layout stable while data loads. The Lighthouse report is included as `LightHousePageReport.pdf`.

## Docker and developer experience

33. `docker compose up --build -d` runs production settings: gunicorn with 4 workers and 4 threads, `DEBUG` off, WhiteNoise for static files, a non-root user, health checks, and named volumes. `.dockerignore` keeps local databases and uploads out of the images.
34. Builds are fast and repeatable. Requirements are pinned exactly, and pip and npm keep their download caches between builds. `backend/fetch_wheels.sh` downloads Python wheels on the host for an offline install. On this machine, Docker's VM downloaded from PyPI at 40 to 60 KB/s, so the pip step took about 4.5 minutes. With the wheels it takes about 3 seconds.
35. The submission zip was tested from a clean extract. Every test suite ran from an unzipped copy, which caught a private notes file and an old extracted folder getting into the zip.

## Documentation

36. Docs beyond a README:
    - Features, with code locations.
    - System design, from containers down to the encryption format, with class and state diagrams.
    - Request flows as sequence diagrams.
    - A future scope covering malware scanning, document sanitization, soft delete, authentication with per-file RBAC, sharing, PostgreSQL with S3 and ClickHouse, EKS, CI/CD, logging with ELK or Prometheus and Grafana, and an MCP server so AI agents can use the vault.
37. The README covers running the app, the API, design decisions, known limitations, load and test reports, and troubleshooting for the problems hit during development.

## How the AI was used

38. Every change started as a written plan. Plans were reviewed before any code was written, and rejected when they missed security or went beyond the brief.
39. The AI asked about product decisions, and I made them: the filename length limit, 400 for invalid filters, rejecting future dates, real gunicorn in tests.
40. Each step ended with "verify that what you built works". That meant tests, then a clean-room run, then load tests, never only the claim that something worked.
41. Independent work ran in parallel subagents with a shared brief: the security audit, the gitignore review, and one subagent per documentation file.
