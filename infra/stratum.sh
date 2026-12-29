#!/usr/bin/env bash
# Runs Stratum on this server. Every command stays inside the project named in .env and never deletes a volume.
set -euo pipefail
cd "$(dirname "$0")/.."
umask 077

say() { printf '%s\n' "$*"; }
fail() { printf 'Stopped: %s\n' "$*" >&2; exit 1; }
setting() { [ -f .env ] && sed -n "s/^$1=//p" .env | tail -1; }
change() { if grep -q "^$1=" .env; then sed -i "s|^$1=.*|$1=$2|" .env; else printf '%s=%s\n' "$1" "$2" >>.env; fi; }
dc() { docker compose "$@"; }
need_env() { [ -f .env ] || fail "run 'infra/stratum.sh setup' first"; }

check() {
  local bad=0 free ram
  note() { printf '  %-10s %s\n' "$1" "$2"; }
  say "Checking this server. Nothing is changed."
  note system "$(. /etc/os-release && echo "$PRETTY_NAME"), $(nproc) processor threads"
  if docker info >/dev/null 2>&1; then note docker "$(docker version -f '{{.Server.Version}}'), $(docker compose version --short 2>/dev/null || echo 'no Compose plugin')"; else note docker "MISSING, or your user is not allowed to use it"; bad=1; fi
  docker compose version >/dev/null 2>&1 || bad=1
  ram=$(awk '/MemTotal/ {print int($2/1048576)}' /proc/meminfo)
  note memory "${ram} GB$([ "$ram" -lt 24 ] && echo '. Less than 24 GB: use smaller models' || true)"
  free=$(df -BG --output=avail . | tail -1 | tr -dc 0-9)
  # Images 12, models 15, signatures 1, database and search index 10, a year of recordings (4 hours a week, both tracks) about 220.
  note disk "${free} GB free. Stratum needs about 40 GB, plus about 1.4 GB for each hour recorded on both tracks, twice if backups stay on this disk"
  if [ "$free" -lt 40 ]; then note "" "NOT ENOUGH SPACE"; bad=1; fi
  if ! docker compose ps -q web 2>/dev/null | grep -q . && (exec 3<>"/dev/tcp/127.0.0.1/$(setting STRATUM_PORT || true)") 2>/dev/null; then note port "$(setting STRATUM_PORT) IS IN USE. Change STRATUM_PORT in .env"; bad=1; fi
  if command -v nvidia-smi >/dev/null && nvidia-smi -L >/dev/null 2>&1; then
    local driver card
    IFS=, read -r card driver _ < <(nvidia-smi --query-gpu=name,driver_version,memory.total --format=csv,noheader)
    note graphics "$card, driver$driver"
    case "$card" in *"GTX 10"*) [ "${driver//[^0-9.]/}" ] && [ "$(printf '%s' "$driver" | tr -dc '0-9.' | cut -d. -f1)" -gt 580 ] && { note "" "DRIVER TOO NEW FOR THIS CARD. Use branch 580"; bad=1; } ;; esac
    if docker info -f '{{json .Runtimes}}' 2>/dev/null | grep -q nvidia; then note "" "NVIDIA Container Toolkit found"; else note "" "no NVIDIA Container Toolkit: Stratum runs without the card until it is installed"; fi
  else note graphics "no NVIDIA card or driver found. Stratum works without one, more slowly"; fi
  if command -v tailscale >/dev/null; then note tailscale "$(tailscale version 2>/dev/null | head -1). Existing Serve settings: $(tailscale serve status 2>/dev/null | head -1 || echo unknown)"; else note tailscale "not found. Other devices cannot connect without it"; fi
  if curl -fsS -m 2 http://127.0.0.1:11434/api/version >/dev/null 2>&1; then note ollama "already running here. See 'Use the Ollama that you already have' in docs/OPERATIONS.md"; fi
  [ "$bad" = 0 ] && say "Ready." || fail "fix the points in capitals first"
}

random() { head -c 32 /dev/urandom | base64 | tr -d '=+/\n'; }
# Readable inside the containers, and editable by you. The folder itself is closed to everyone else.
secret() { if [ ! -s "infra/secrets/$1" ]; then printf '%s' "$2" >"infra/secrets/$1"; say "  made infra/secrets/$1"; fi; chmod 0644 "infra/secrets/$1"; }

setup() {
  [ "$(id -u)" != 0 ] || [ "${STRATUM_ALLOW_ROOT:-}" = 1 ] || fail "run this as your normal user, who must be in the docker group"
  if [ ! -f .env ]; then
    cp .env.example .env
    change STRATUM_UID "$(id -u)"; change STRATUM_GID "$(id -g)"
    [ "$(id -u)" != 0 ] || { change STRATUM_UID 1000; change STRATUM_GID 1000; }
    local name; name="${STRATUM_PUBLIC_URL:-}"
    if [ -z "$name" ] && command -v tailscale >/dev/null; then name="https://$(tailscale status --json 2>/dev/null | python3 -c 'import json,sys; print(json.load(sys.stdin)["Self"]["DNSName"].rstrip("."))' 2>/dev/null || true)"; fi
    case "$name" in https://?*) change STRATUM_PUBLIC_URL "$name" ;; esac
    say "Made .env. Check STRATUM_PUBLIC_URL in it: $(setting STRATUM_PUBLIC_URL)"
  fi
  # The folder is private to you. The files inside must be readable by the containers' own users.
  mkdir -p infra/secrets && chmod 0700 infra/secrets
  secret database_admin_password "$(random)"; secret database_password "$(random)"
  if [ ! -s infra/secrets/master_key ]; then
    [ -z "$(docker volume ls -q -f "name=^$(setting STRATUM_PROJECT)_database$")" ] || fail "a database exists but infra/secrets/master_key is missing. Restore that file: a new key cannot open the stored data"
    secret master_key "$(head -c 32 /dev/urandom | base64)"
    say "  IMPORTANT: copy infra/secrets/master_key to a safe place away from this server now. Without it, no backup can be opened."
  fi
  for f in retired_keys google_client_secret dropbox_client_secret microsoft_client_secret anthropic_api_key openai_api_key; do [ -e "infra/secrets/$f" ] || : >"infra/secrets/$f"; chmod 0644 "infra/secrets/$f"; done
  local d; for d in "$(setting STRATUM_BACKUP_PATH)" "$(setting STRATUM_OFFHOST_PATH)" "$(setting STRATUM_WHISPER_PATH)"; do mkdir -p "$d"; done
  if [ "$(id -u)" = 0 ]; then chown "$(setting STRATUM_UID):$(setting STRATUM_GID)" "$(setting STRATUM_BACKUP_PATH)" "$(setting STRATUM_OFFHOST_PATH)" "$(setting STRATUM_WHISPER_PATH)"; fi
  dc config -q && say "Settings are valid. Next: infra/stratum.sh up"
}

healthy() {
  local port n; port="$(setting STRATUM_PORT)"
  for n in $(seq "${1:-60}"); do curl -fsS -m 5 "http://127.0.0.1:${port}/api/v1/health/ready" >/dev/null 2>&1 && { steady; return; }; sleep 2; done
  return 1
}
# The address above covers the API only. A worker that keeps stopping would otherwise go unnoticed.
service_states() { dc ps -a -q | xargs docker inspect -f '{{index .Config.Labels "com.docker.compose.service"}} {{.RestartCount}} {{.State.Restarting}}' | sort; }
steady() {
  local before after bad; before="$(service_states)"; sleep 12; after="$(service_states)"
  bad="$( (comm -13 <(echo "$before") <(echo "$after"); grep ' true$' <<<"$after" || true) | cut -d' ' -f1 | sort -u | tr '\n' ' ')"
  [ -z "$bad" ] || { say "These services keep stopping: $bad"; return 1; }
}

up() { need_env; dc build; dc up -d --remove-orphans; healthy 90 || { dc ps; fail "Stratum did not become ready. See: infra/stratum.sh logs"; }; say "Stratum is ready on 127.0.0.1:$(setting STRATUM_PORT)."; }

backup() { need_env; dc exec -T api stratum backup; }

upgrade() {
  need_env
  local old new; old="$(setting STRATUM_VERSION)"; new="$(git rev-parse --short=12 HEAD)"
  [ "$old" != "$new" ] || fail "this version is already installed"
  [ -z "$(git status --porcelain --untracked-files=no)" ] || fail "the source files have local changes"
  say "Making a backup before the change."; backup
  change STRATUM_PREVIOUS_VERSION "$old"; change STRATUM_VERSION "$new"
  if dc build && dc up -d --remove-orphans && healthy 90; then say "Upgraded from $old to $new. To go back: infra/stratum.sh rollback"; else
    say "The new version did not become ready."; rollback; fail "the upgrade was undone"
  fi
}

rollback() {
  need_env
  local old now; old="$(setting STRATUM_PREVIOUS_VERSION)"; now="$(setting STRATUM_VERSION)"
  [ -n "$old" ] || fail "no earlier version is recorded"
  docker image inspect "stratum-api:$old" >/dev/null 2>&1 || fail "the images for $old are no longer on this server"
  change STRATUM_VERSION "$old"; change STRATUM_PREVIOUS_VERSION "$now"
  if [ -n "$(setting STRATUM_GPU)" ] && ! docker image inspect "stratum-transcribe-cuda:$old" >/dev/null 2>&1; then change STRATUM_GPU ""; say "$old was never built for the graphics card, so it runs without it."; fi
  # The old migrate step cannot read a newer schema, so the services start without it.
  dc up -d --no-deps api worker worker-gpu scheduler converter web
  if healthy 60; then say "Running $old again."; else fail "$old does not work with the newer database. Follow 'Restore' in docs/OPERATIONS.md with the backup made before the upgrade"; fi
}

# Changes only STRATUM_GPU, so a COMPOSE_FILE that adds a storage file of your own stays as it is.
gpu() {
  need_env
  case "${1:-}" in
    off) change STRATUM_GPU ""; up; say "The graphics card is off. Transcription and local AI use the processor." ;;
    on)
      docker info -f '{{json .Runtimes}}' 2>/dev/null | grep -q '"nvidia"' || fail "Docker cannot use the card yet. Install the NVIDIA Container Toolkit first. Nothing was changed"
      change STRATUM_GPU true
      local card
      if dc build && dc up -d --remove-orphans && healthy 90 && card="$(dc exec -T worker-gpu nvidia-smi --query-gpu=name,memory.total --format=csv,noheader)"; then
        say "Stratum is using the graphics card: $card. To stop: infra/stratum.sh gpu off"
      else
        say "The card did not work. Starting again without it."
        change STRATUM_GPU ""; dc up -d --remove-orphans && healthy 90 || fail "Stratum did not become ready. See: infra/stratum.sh logs"
        fail "Stratum is running without the card, as before"
      fi ;;
    *) fail "say 'infra/stratum.sh gpu on' or 'infra/stratum.sh gpu off'" ;;
  esac
}

restore() {
  need_env
  local file; file="${1:-}"; [ -n "$file" ] && [ -f "$file" ] || fail "give a backup file: infra/stratum.sh restore backups/<name>"
  [ "$(dirname "$(realpath "$file")")" = "$(realpath "$(setting STRATUM_BACKUP_PATH)")" ] || fail "copy the file into $(setting STRATUM_BACKUP_PATH) first"
  local project; project="$(setting STRATUM_PROJECT)"
  [ -z "$(docker volume ls -q -f "name=^${project}_(database|files)$")" ] || fail "project '$project' already holds data, which is never overwritten. Set a new STRATUM_PROJECT and STRATUM_PORT in .env, then run this again"
  dc up -d --wait db redis
  dc run --rm --no-deps api stratum restore "/var/backups/stratum/$(basename "$file")"
  dc up -d; healthy 90 || fail "the restored copy did not become ready"
  dc exec -T api stratum verify; say "Restored and checked on port $(setting STRATUM_PORT)."
}

# Models come from their publishers and stay on this server. Nothing about your work is sent.
models() {
  need_env
  local whisper chat folder f words=vocabulary.txt; whisper="${1:-$(setting STRATUM_WHISPER_MODEL)}"; chat="${2:-qwen2.5:7b}"
  [[ "$whisper" =~ ^(tiny|base|small|medium|large-v3)$ ]] || fail "choose tiny, base, small, medium or large-v3"
  [ "$whisper" != large-v3 ] || words=vocabulary.json
  folder="$(setting STRATUM_WHISPER_PATH)/$whisper"; mkdir -p "$folder"
  for f in config.json tokenizer.json "$words" model.bin; do
    [ -s "$folder/$f" ] || { say "Downloading $whisper/$f"; curl -fL --retry 3 -sS -o "$folder/$f.part" "https://huggingface.co/Systran/faster-whisper-$whisper/resolve/main/$f"; mv "$folder/$f.part" "$folder/$f"; }
  done
  chmod -R a+rX "$folder"; (cd "$folder" && sha256sum model.bin)
  if [ -n "$(dc ps -q ollama 2>/dev/null)" ]; then for f in "$(setting STRATUM_EMBEDDING_MODEL)" "$chat"; do dc exec -T ollama ollama pull "$f"; done
  else say "Ollama is not part of this stack. Where it runs: ollama pull $(setting STRATUM_EMBEDDING_MODEL) && ollama pull $chat"; fi
  say "Next: in Settings, AI, accept each model's licence and run the benchmarks."
}

case "${1:-}" in
  models) shift; models "$@" ;;
  check) check ;;
  setup) setup ;;
  up) up ;;
  owner) need_env; dc exec api stratum create-owner --email "${2:?email address}" --name "${3:?your name}" ;;
  status) need_env; dc ps; curl -fsS "http://127.0.0.1:$(setting STRATUM_PORT)/api/v1/health/ready"; echo ;;
  logs) need_env; shift; dc logs --tail 200 "$@" ;;
  backup) backup ;;
  verify) need_env; dc exec -T api stratum verify ;;
  restore) restore "${2:-}" ;;
  upgrade) upgrade ;;
  rollback) rollback ;;
  gpu) gpu "${2:-}" ;;
  stop) need_env; dc stop; say "Stopped. All data is kept." ;;
  *) say "Use: infra/stratum.sh check | setup | up | owner <email> <name> | models [whisper] [chat] | status | logs [service] | backup | verify | restore <file> | upgrade | rollback | gpu on/off | stop"; exit 2 ;;
esac
