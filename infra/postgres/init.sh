#!/bin/bash
# Runs once, when the database volume is new. The application role is not a superuser.
set -euo pipefail
password="$(cat /run/secrets/database_password)"
psql -v ON_ERROR_STOP=1 -v password="$password" -U postgres -d postgres <<'SQL'
CREATE ROLE stratum LOGIN CREATEDB PASSWORD :'password';
CREATE DATABASE stratum OWNER stratum;
REVOKE CONNECT ON DATABASE stratum FROM PUBLIC;
SQL
psql -v ON_ERROR_STOP=1 -U postgres -d stratum -c 'CREATE EXTENSION IF NOT EXISTS vector' -c 'CREATE EXTENSION IF NOT EXISTS pg_trgm'
psql -v ON_ERROR_STOP=1 -U postgres -d template1 -c 'CREATE EXTENSION IF NOT EXISTS vector' -c 'CREATE EXTENSION IF NOT EXISTS pg_trgm'
