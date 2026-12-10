# Load Test Report

Generated 2026-10-29 03:34 UTC by `run_load_test.py`.

- **Profile:** `stress`. **Machine:** Linux 6.18.33.2-microsoft-standard-WSL2, 20 logical CPUs, 15 GB RAM. Locust ran on the same machine (4 processes), sharing its CPUs.
- **Backend:** Docker image `filevault-loadtest-backend` (python:3.12.3-slim), gunicorn gthread 4 workers x 4 threads, DEBUG off, encryption at rest on, SQLite WAL.
- **Data:** 2000 seeded files before the runs; simulated users upload, download and delete their own files on top.
- **Users:** `backend/locustfile.py`: 1-3 s think time; list, search, combined filters, stats, download, unique and duplicate uploads, delete (about 26 reads per 5 writes).

## Peak sustainable load

**1500 concurrent users at 643 requests/s**, with p95 340 ms and 0.00% failures (limits: p95 < 1000 ms, failures < 1.0%).

First step over the limits: 2000 users (p95 1000 ms).

| Users | Requests/s | p50 (ms) | p95 (ms) | p99 max (ms) | Failures | Within limits |
|---:|---:|---:|---:|---:|---:|:---:|
| 200 | 101.3 | 5 | 8 | 240 | 0.00% | yes |
| 500 | 226.2 | 5 | 10 | 320 | 0.00% | yes |
| 1000 | 445.2 | 7 | 24 | 360 | 0.00% | yes |
| 1500 | 643.5 | 65 | 340 | 640 | 0.00% | yes |
| 2000 | 694.5 | 760 | 1000 | 1300 | 0.00% | no: p95 1000 ms |
| 2500 | 684.9 | 1400 | 1900 | 2100 | 0.00% | no: p95 1900 ms |
| 3000 | 687.8 | 1900 | 3100 | 3600 | 0.00% | no: p95 3100 ms |

Each step held its user count for 30 s; the first 8 s of each step (ramp-up) are excluded. Full charts: [peak_report.html](peak_report.html).

## Standard run: 50 users for 2m

**PASS:** 2862 requests, 0 failures, 23.4 requests/s, median 5 ms, p95 7 ms.

| Endpoint | Requests | Failures | Median (ms) | p95 (ms) | p99 (ms) | Requests/s |
|---|---:|---:|---:|---:|---:|---:|
| POST /api/files/ [upload duplicate] | 182 | 0 | 5 | 8 | 24 | 1.5 |
| POST /api/files/ [upload unique] | 194 | 0 | 6 | 10 | 19 | 1.6 |
| GET /api/files/?[combined filters] | 437 | 0 | 5 | 7 | 9 | 3.6 |
| GET /api/files/?page=[n] | 907 | 0 | 4 | 6 | 9 | 7.4 |
| GET /api/files/?search=[term] | 565 | 0 | 5 | 6 | 9 | 4.6 |
| DELETE /api/files/[id]/ [delete] | 81 | 0 | 6 | 9 | 17 | 0.7 |
| GET /api/files/[id]/download/ | 147 | 0 | 3 | 5 | 7 | 1.2 |
| GET /api/files/stats/ | 299 | 0 | 3 | 4 | 7 | 2.4 |
| GET /api/files/types/ | 50 | 0 | 3 | 6 | 8 | 0.4 |
| Aggregated | 2862 | 0 | 5 | 7 | 10 | 23.4 |

Full charts: [standard_report.html](standard_report.html).

## Reproduce

```bash
backend/venv/bin/pip install -r backend/requirements-dev.txt
backend/venv/bin/python run_load_test.py           # quick, ~1 min, isolated backend on 127.0.0.1:18000
backend/venv/bin/python run_load_test.py --stress  # ~6 min, finds the limit
backend/venv/bin/python run_load_test.py --until-failure  # ramps until requests fail
```

## Caveats

- Single host: the load generator and the server share CPUs, so a dedicated client machine would measure a higher peak.
- SQLite allows one writer at a time. Writes (uploads, deletes) queue under load; reads are not blocked (WAL).
- Numbers vary between machines and runs; treat them as an order of magnitude for this configuration.
