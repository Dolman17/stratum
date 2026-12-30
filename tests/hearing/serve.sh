#!/usr/bin/env bash
# Starts a throwaway Stratum for the hearing walkthrough, with a pretend Dropbox and a pretend local model. Made-up data only.
set -euo pipefail
cd "$(dirname "$0")/../.."
export PGHOST="${PGHOST:-localhost}" PGUSER="${PGUSER:-stratum}" PGPASSWORD="${PGPASSWORD:-devonly}"
BIN="${STRATUM_BIN:-.venv/bin}"
DIR="$(mktemp -d)"
DB=stratum_hearing
psql -q -d postgres -c "DROP DATABASE IF EXISTS $DB WITH (FORCE)" -c "CREATE DATABASE $DB" </dev/null
export STRATUM_ENVIRONMENT=development STRATUM_REQUIRE_MFA=true STRATUM_GPU_ENABLED=false STRATUM_MALWARE_SCAN=optional STRATUM_MIN_FREE_DISK_BYTES=1000000
export STRATUM_DATABASE_URL="postgresql+psycopg://$PGUSER:$PGPASSWORD@$PGHOST/$DB" STRATUM_REDIS_URL="redis://localhost:6379/7"
export STRATUM_PUBLIC_URL="http://localhost:5181" STRATUM_DATA_DIR="$DIR/data" STRATUM_BACKUP_DIR="$DIR/backups" STRATUM_OLLAMA_URL="http://127.0.0.1:9185"
mkdir -p "$STRATUM_DATA_DIR" "$STRATUM_BACKUP_DIR"
STRATUM_MASTER_KEY="$($BIN/stratum generate-key)"; export STRATUM_MASTER_KEY
"$BIN/stratum" migrate
echo "a long e2e passphrase" | "$BIN/stratum" create-owner --email owner@consultant.example --name "Rowan Ashdown" --password-stdin
PIDS=()
start() { "$BIN/python" tests/hearing/pretend.py "$@" & PIDS+=($!); }
start providers
"$BIN/python" tests/hearing/pretend.py seed tests/hearing/.state.json
start worker
start scheduler
start api 8181
(cd apps/web && STRATUM_API=http://127.0.0.1:8181 exec ../../node_modules/.bin/vite preview --port 5181) & PIDS+=($!)
trap 'kill "${PIDS[@]}" 2>/dev/null; wait; rm -rf "$DIR"' EXIT INT TERM
wait -n
