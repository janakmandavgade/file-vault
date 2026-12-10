# Load Test Report

Generated 2026-10-29 03:37 UTC by `run_load_test.py`.

- **Profile:** `breaking`. **Machine:** Linux 6.18.33.2-microsoft-standard-WSL2, 20 logical CPUs, 15 GB RAM. Locust ran on the same machine (4 processes), sharing its CPUs.
- **Backend:** Docker image `filevault-loadtest-backend` (python:3.12.3-slim), gunicorn gthread 4 workers x 4 threads, DEBUG off, encryption at rest on, SQLite WAL.
- **Data:** 2000 seeded files before the runs; simulated users upload, download and delete their own files on top.
- **Users:** `backend/locustfile.py`: 1-3 s think time; list, search, combined filters, stats, download, unique and duplicate uploads, delete (about 26 reads per 5 writes).

## Peak sustainable load

**2000 concurrent users at 693 requests/s**, with p95 870 ms and 0.00% failures (limits: p95 < 1000 ms, failures < 1.0%).

First step over the limits: 3000 users (p95 2400 ms).

| Users | Requests/s | p50 (ms) | p95 (ms) | p99 max (ms) | Failures | Within limits |
|---:|---:|---:|---:|---:|---:|:---:|
| 1000 | 491.6 | 6 | 21 | 630 | 0.00% | yes |
| 2000 | 692.8 | 690 | 870 | 1300 | 0.00% | yes |
| 3000 | 735.8 | 2100 | 2400 | 2600 | 0.00% | no: p95 2400 ms |
| 4000 | 725.9 | 3400 | 3800 | 4200 | 0.00% | no: p95 3800 ms |
| 5000 | 696.8 | 3600 | 3800 | 3900 | 0.00% | no: p95 3800 ms |
| 6000 | 740.5 | 3700 | 30000 | 30000 | 7.09% | no: failures 7.09%, p95 30000 ms |

Each step held its user count for 30 s; the first 8 s of each step (ramp-up) are excluded. Full charts: [peak_report.html](peak_report.html).

## Breaking point

**Requests start failing at 6000 concurrent users** (7.1% failed, 740 requests/s). The step before, 5000 users, had 0.00% failures.

A request counts as failed if the server errors, refuses the connection, or takes longer than 30 s (the client gives up). The run stops after the first step with at least 1.0% failures.

| Request | Error | Count |
|---|---|---:|
| GET /api/files/types/ | CatchResponseError('types returned 0') | 1000 |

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
