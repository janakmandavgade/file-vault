#!/bin/sh
# Container entrypoint.
#   web      migrate (as the owner role), then gunicorn (as the app role)
#   worker   maintenance loop: upload expiry, chunk GC, cache eviction
#   migrate  migrations only
#   *        any other command, run as the app user
set -e

mode="${1:-web}"
data="${VAULT_DATA_ROOT:-/data}"

# Volumes may be root-owned on first start. Only the top levels are chowned;
# a recursive chown of millions of chunk files would take minutes.
mkdir -p "$data/chunks" "$data/dlcache" "$data/tmp"
chown app:app "$data" "$data/chunks" "$data/dlcache" "$data/tmp" 2>/dev/null || true

export HOME=/app   # setpriv keeps root's HOME; tools must not write to /root
as_app() { setpriv --reuid=app --regid=app --init-groups "$@"; }

owner_url="${MIGRATE_DATABASE_URL:-$DATABASE_URL}"

wait_for_db() {
    as_app python - "$owner_url" <<'PY'
import sys, time, psycopg
url = sys.argv[1]
for attempt in range(60):
    try:
        psycopg.connect(url, connect_timeout=3).close()
        sys.exit(0)
    except Exception as exc:
        print(f'waiting for database: {exc}', flush=True)
        time.sleep(2)
sys.exit('database not reachable')
PY
}

case "$mode" in
web)
    wait_for_db
    if [ "${MIGRATE_ON_START:-true}" = "true" ]; then
        echo "Applying migrations..."
        DATABASE_URL="$owner_url" as_app python manage.py migrate --noinput
    fi
    echo "Starting gunicorn on 0.0.0.0:8000..."
    exec setpriv --reuid=app --regid=app --init-groups \
        gunicorn core.wsgi:application \
        --bind 0.0.0.0:8000 \
        --no-control-socket \
        --worker-class gthread \
        --workers "${GUNICORN_WORKERS:-3}" \
        --threads "${GUNICORN_THREADS:-8}" \
        --timeout "${GUNICORN_TIMEOUT:-120}" \
        --keep-alive "${GUNICORN_KEEPALIVE:-30}" \
        --max-requests "${GUNICORN_MAX_REQUESTS:-5000}" \
        --max-requests-jitter 500 \
        --access-logfile - \
        --error-logfile -
    ;;
worker)
    wait_for_db
    exec setpriv --reuid=app --regid=app --init-groups \
        env DATABASE_URL="$owner_url" python manage.py maintenance --loop \
        --interval "${MAINTENANCE_INTERVAL:-600}"
    ;;
migrate)
    wait_for_db
    DATABASE_URL="$owner_url" exec setpriv --reuid=app --regid=app --init-groups python manage.py migrate --noinput
    ;;
*)
    exec setpriv --reuid=app --regid=app --init-groups "$@"
    ;;
esac
