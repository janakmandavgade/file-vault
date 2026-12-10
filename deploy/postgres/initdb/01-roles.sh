#!/bin/sh
# Runs once, when the Postgres data volume is first created.
#   vault_owner: owns the database and tables; runs migrations and the
#                maintenance worker (not subject to row-level security).
#   vault_app:   the web app's role. NOBYPASSRLS: it sees only the rows of
#                the user set per request (see vault/migrations/0003).
set -eu

createdb_opt=""
if [ "${VAULT_OWNER_CREATEDB:-false}" = "true" ]; then
    createdb_opt="CREATEDB"   # test stack only: Django creates test_<db>
fi

psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname postgres \
     -v owner_pw="$VAULT_OWNER_PASSWORD" -v app_pw="$VAULT_APP_PASSWORD" -v db="${VAULT_DB:-vault}" <<EOSQL
CREATE ROLE vault_owner LOGIN PASSWORD :'owner_pw' $createdb_opt;
CREATE ROLE vault_app LOGIN PASSWORD :'app_pw' NOBYPASSRLS;
-- Lets the owner (and the test suite) SET ROLE vault_app.
GRANT vault_app TO vault_owner;
CREATE DATABASE :"db" OWNER vault_owner;
REVOKE ALL ON DATABASE :"db" FROM PUBLIC;
GRANT CONNECT, TEMPORARY ON DATABASE :"db" TO vault_app;
EOSQL
