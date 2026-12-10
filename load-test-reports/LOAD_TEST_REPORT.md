# Load Test Report

Generated 2026-10-29 03:22 UTC by `run_load_test.py`.

- **Profile:** `quick`. **Machine:** Linux 6.18.33.2-microsoft-standard-WSL2, 20 logical CPUs, 15 GB RAM. Locust ran on the same machine (4 processes), sharing its CPUs.
- **Backend:** Docker image `filevault-loadtest-backend` (python:3.12.3-slim), gunicorn gthread 4 workers x 4 threads, DEBUG off, encryption at rest on, SQLite WAL.
- **Data:** 300 seeded files before the runs; simulated users upload, download and delete their own files on top.
- **Users:** `backend/locustfile.py`: 1-3 s think time; list, search, combined filters, stats, download, unique and duplicate uploads, delete (about 26 reads per 5 writes).

## Peak sustainable load

**1000 concurrent users at 269 requests/s**, with p95 520 ms and 0.00% failures (limits: p95 < 1000 ms, failures < 1.0%).

Every step up to 1000 users stayed within the limits, so the true peak is higher than this run measured.

| Users | Requests/s | p50 (ms) | p95 (ms) | p99 max (ms) | Failures | Within limits |
|---:|---:|---:|---:|---:|---:|:---:|
| 100 | 17.8 | 64 | 120 | 130 | 0.00% | yes |
| 500 | 70.1 | 79 | 430 | 530 | 0.00% | yes |
| 1000 | 268.8 | 44 | 520 | 670 | 0.00% | yes |

Each step held its user count for 8 s; the first 3 s of each step (ramp-up) are excluded. Full charts: [peak_report.html](peak_report.html).

## Standard run: 50 users for 15s

**PASS:** 387 requests, 0 failures, 27.7 requests/s, median 5 ms, p95 27 ms.

| Endpoint | Requests | Failures | Median (ms) | p95 (ms) | p99 (ms) | Requests/s |
|---|---:|---:|---:|---:|---:|---:|
| POST /api/files/ [upload duplicate] | 24 | 0 | 5 | 26 | 49 | 1.7 |
| POST /api/files/ [upload unique] | 28 | 0 | 17 | 39 | 40 | 2.0 |
| GET /api/files/?[combined filters] | 66 | 0 | 5 | 36 | 39 | 4.7 |
| GET /api/files/?page=[n] | 121 | 0 | 4 | 22 | 30 | 8.7 |
| GET /api/files/?search=[term] | 65 | 0 | 5 | 10 | 25 | 4.6 |
| DELETE /api/files/[id]/ [delete] | 4 | 0 | 7 | 8 | 8 | 0.3 |
| GET /api/files/[id]/download/ | 5 | 0 | 3 | 5 | 5 | 0.4 |
| GET /api/files/stats/ | 24 | 0 | 3 | 16 | 24 | 1.7 |
| GET /api/files/types/ | 50 | 0 | 12 | 20 | 22 | 3.6 |
| Aggregated | 387 | 0 | 5 | 27 | 39 | 27.7 |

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
