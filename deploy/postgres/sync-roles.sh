#!/bin/sh
# Runs on every `docker compose up` (service db-roles), after Postgres is healthy.
# Makes the database roles match .env even when the data volume already exists:
# Postgres runs initdb/ scripts only on an empty volume, so without this a
# changed password in .env would lock the app out ("password authentication
# failed for user vault_owner").
#
# Connects over the shared Unix socket, where the official image trusts local
# connections, so it works even if the stored passwords no longer match.
# Idempotent: creates whatever is missing, then (re)sets the passwords.
set -eu

for i in $(seq 1 60); do
    pg_isready -q -h /var/run/postgresql -U postgres && break
    sleep 1
done

psql -v ON_ERROR_STOP=1 -h /var/run/postgresql -U postgres -d postgres \
     -v pg_pw="$POSTGRES_PASSWORD" -v owner_pw="$VAULT_OWNER_PASSWORD" \
     -v app_pw="$VAULT_APP_PASSWORD" -v db="${VAULT_DB:-vault}" <<'EOSQL'
SELECT 'CREATE ROLE vault_owner LOGIN'
 WHERE NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'vault_owner') \gexec
SELECT 'CREATE ROLE vault_app LOGIN NOBYPASSRLS'
 WHERE NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'vault_app') \gexec

ALTER ROLE postgres    WITH PASSWORD :'pg_pw';
ALTER ROLE vault_owner WITH LOGIN PASSWORD :'owner_pw';
ALTER ROLE vault_app   WITH LOGIN NOBYPASSRLS PASSWORD :'app_pw';
GRANT vault_app TO vault_owner;

SELECT format('CREATE DATABASE %I OWNER vault_owner', :'db')
 WHERE NOT EXISTS (SELECT FROM pg_database WHERE datname = :'db') \gexec
SELECT format('REVOKE ALL ON DATABASE %I FROM PUBLIC', :'db') \gexec
SELECT format('GRANT CONNECT, TEMPORARY ON DATABASE %I TO vault_app', :'db') \gexec
EOSQL
echo "db-roles: roles and passwords match .env"
