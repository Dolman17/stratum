#!/usr/bin/env bash
# Starts a throwaway Stratum for the browser tests: its own database, Redis number, key and data folder. Synthetic data only.
set -euo pipefail
cd "$(dirname "$0")/../.."
export PGHOST="${PGHOST:-localhost}" PGUSER="${PGUSER:-stratum}" PGPASSWORD="${PGPASSWORD:-devonly}"
PYTHON_BIN="${STRATUM_BIN:-.venv/bin}"
DIR="$(mktemp -d)"
DB=stratum_e2e
psql -q -d postgres -c "DROP DATABASE IF EXISTS $DB WITH (FORCE)" -c "CREATE DATABASE $DB" </dev/null
export STRATUM_ENVIRONMENT=development STRATUM_REQUIRE_MFA=true STRATUM_GPU_ENABLED=false STRATUM_MALWARE_SCAN=optional STRATUM_MIN_FREE_DISK_BYTES=1000000
export STRATUM_DATABASE_URL="postgresql+psycopg://$PGUSER:$PGPASSWORD@$PGHOST/$DB" STRATUM_REDIS_URL="redis://localhost:6379/8"
export STRATUM_PUBLIC_URL="http://localhost:5180" STRATUM_DATA_DIR="$DIR/data" STRATUM_BACKUP_DIR="$DIR/backups" STRATUM_OLLAMA_URL="http://127.0.0.1:9"
mkdir -p "$STRATUM_DATA_DIR" "$STRATUM_BACKUP_DIR"
STRATUM_MASTER_KEY="$($PYTHON_BIN/stratum generate-key)"; export STRATUM_MASTER_KEY
"$PYTHON_BIN/stratum" migrate
echo "a long e2e passphrase" | "$PYTHON_BIN/stratum" create-owner --email owner@consultant.example --name "Rowan Ashdown" --password-stdin
"$PYTHON_BIN/stratum" demo --email owner@consultant.example
"$PYTHON_BIN/uvicorn" stratum.main:app --port 8180 --log-level warning & API=$!
"$PYTHON_BIN/celery" -A stratum_worker.app worker -Q interactive,gpu,ingestion,research,export,maintenance -c 2 --loglevel ERROR & WORKER=$!
(cd apps/web && STRATUM_API=http://127.0.0.1:8180 exec ../../node_modules/.bin/vite preview --port 5180) & WEB=$!
trap 'kill $API $WORKER $WEB 2>/dev/null; wait; rm -rf "$DIR"' EXIT INT TERM
wait -n
