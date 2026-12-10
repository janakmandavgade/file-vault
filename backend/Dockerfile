# Build context: the repository root (docker compose sets it).
# Multi-arch: every base image is official and published for linux/amd64 and
# linux/arm64 (Oracle Ampere A1), and every Python dependency ships wheels
# for both.

# ---- Stage 1: React build (platform independent output) --------------------
FROM --platform=$BUILDPLATFORM node:22-slim AS web
WORKDIR /web
COPY frontend/package.json frontend/package-lock.json ./
RUN --mount=type=cache,target=/root/.npm \
    npm ci --legacy-peer-deps --no-audit --no-fund
COPY frontend/ ./
ENV GENERATE_SOURCEMAP=false
RUN npm run build

# ---- Stage 2: Django + gunicorn ---------------------------------------------
FROM python:3.12-slim AS app
ARG TARGETARCH
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_DISABLE_PIP_VERSION_CHECK=1 \
    VAULT_DATA_ROOT=/data FRONTEND_BUILD_DIR=/app/frontend_build
WORKDIR /app
RUN groupadd --system app && useradd --system --gid app --home-dir /app app

COPY backend/requirements.txt .
# Offline wheels are optional: backend/fetch_wheels.sh puts them in
# backend/wheels/<arch>/. Without them, pip installs from PyPI.
RUN --mount=type=cache,target=/root/.cache/pip \
    --mount=type=bind,source=backend,target=/ctx \
    if ls /ctx/wheels/${TARGETARCH}/*.whl >/dev/null 2>&1; then \
        pip install --find-links /ctx/wheels/${TARGETARCH} -r requirements.txt; \
    else \
        pip install --retries 10 --timeout 60 -r requirements.txt; \
    fi

COPY backend/manage.py backend/start.sh ./
COPY backend/core ./core
COPY backend/accounts ./accounts
COPY backend/chunkstore ./chunkstore
COPY backend/vault ./vault
COPY --from=web /web/build ./frontend_build
RUN DJANGO_DEBUG=true python manage.py collectstatic --noinput \
    && mkdir -p /data && chown app:app /data && chmod +x start.sh

EXPOSE 8000
HEALTHCHECK --interval=15s --timeout=5s --start-period=30s --retries=5 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/api/health/', timeout=4)"
ENTRYPOINT ["./start.sh"]
CMD ["web"]

# ---- Test image: app + test tooling -----------------------------------------
FROM app AS test
RUN pip install unittest-xml-reporting==3.2.0
