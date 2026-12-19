#!/usr/bin/env bash
# Local demo stack for the Delever Vision frontend (Stage 5A.2).
#
#   scripts/demo-stack.sh up       # isolated PostgreSQL 18 + migrations + imports + FastAPI on :8000
#   scripts/demo-stack.sh status   # what is running
#   scripts/demo-stack.sh down     # stop the API started by this script and remove its container
#
# Everything it creates is its own: container "delever_s5a2_demo_pg" (tmpfs, port 55442),
# an API process recorded in .demo-stack/api.pid, and a generated DB URL in
# .demo-stack/db_url (mode 600, gitignored, never printed). It never touches other
# containers, databases or servers. Imports use the documented backend CLIs and run
# only right after the container is created (a fresh, empty database).
#
# Ownership (6C): the container name is fixed, so `down` and `up` act on an existing
# container only when THIS checkout's .demo-stack/db_url proves it is the same instance
# (its password matches the container's). A fresh clone has no state and touches nothing.
# A recorded API PID is stopped only if it runs from this checkout's backend directory.
# The Stage 6 script (scripts/stage6-stack.sh) supersedes this one.
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd -P)"   # frontend/
BACKEND="$(cd "$HERE/.." && pwd -P)"                          # visitors_monitoring/
STATE="$HERE/.demo-stack"
CONTAINER=delever_s5a2_demo_pg
PG_PORT=55442
API_PORT="${API_PORT:-8000}"
mkdir -p "$STATE"
chmod 700 "$STATE"

api_up() { curl -sf "http://127.0.0.1:$API_PORT/health" >/dev/null 2>&1; }
db_url() { cat "$STATE/db_url"; }

# 0 when the running container named $CONTAINER is the one recorded in this checkout's state.
owns_container() {
  [ -f "$STATE/db_url" ] || return 1
  [ "$(docker inspect -f '{{index .Config.Labels "owner"}}' "$CONTAINER" 2>/dev/null)" = stage5a2-frontend ] || return 1
  local url pw
  url="$(db_url)"; pw="${url#postgresql+psycopg://delever:}"; pw="${pw%@127.0.0.1:${PG_PORT}/delever_s5a2_demo}"
  [ "postgresql+psycopg://delever:${pw}@127.0.0.1:${PG_PORT}/delever_s5a2_demo" = "$url" ] || return 1
  docker inspect -f '{{range .Config.Env}}{{println .}}{{end}}' "$CONTAINER" | grep -qxF "POSTGRES_PASSWORD=$pw"
}

status() {
  echo "container: $(docker ps --filter "name=^${CONTAINER}$" --format '{{.Status}}' || true)"
  if api_up; then echo "api:       up on http://127.0.0.1:$API_PORT ($(curl -s "http://127.0.0.1:$API_PORT/ready"))"; else echo "api:       down"; fi
  if [ -f "$STATE/api.pid" ]; then echo "api pid:   $(cat "$STATE/api.pid") (started by this script)"; fi
  if curl -sf http://127.0.0.1:5173/ >/dev/null 2>&1; then echo "frontend:  up on http://127.0.0.1:5173/"; else echo "frontend:  down (npm run dev)"; fi
}

up() {
  local fresh=0
  if docker inspect "$CONTAINER" >/dev/null 2>&1 && ! owns_container; then
    echo "Container $CONTAINER exists but is not recorded in this checkout ($STATE); refusing to use it." >&2
    exit 1
  fi
  if ! docker ps --filter "name=^${CONTAINER}$" --format '{{.Names}}' | grep -q .; then
    if docker ps -a --filter "name=^${CONTAINER}$" --format '{{.Names}}' | grep -q .; then
      echo "Container $CONTAINER exists but is stopped; remove it with: scripts/demo-stack.sh down" >&2
      exit 1
    fi
    local pw
    pw="$(python3 -c 'import secrets; print(secrets.token_urlsafe(18))')"
    (umask 077; echo "postgresql+psycopg://delever:${pw}@127.0.0.1:${PG_PORT}/delever_s5a2_demo" > "$STATE/db_url")
    docker run -d --name "$CONTAINER" --label owner=stage5a2-frontend \
      -e POSTGRES_USER=delever -e POSTGRES_PASSWORD="$pw" -e POSTGRES_DB=delever_s5a2_demo \
      -p "127.0.0.1:${PG_PORT}:5432" --tmpfs /var/lib/postgresql:rw postgres:18-alpine >/dev/null
    fresh=1
  fi
  for _ in $(seq 1 30); do
    docker exec "$CONTAINER" pg_isready -U delever -d delever_s5a2_demo >/dev/null 2>&1 && break
    sleep 1
  done
  sleep 1
  export DELEVER_VISITORS_DATABASE_URL
  DELEVER_VISITORS_DATABASE_URL="$(db_url)"
  cd "$BACKEND"
  if [ "$fresh" = 1 ]; then
    uv run --no-sync alembic upgrade head
    uv run --no-sync python -m delever_visitors.cli.import_table_events \
      ../unoccupied_tables/handoff/sample_table_events.jsonl --run-id demo1 --create-run \
      --camera-config ../unoccupied_tables/configs/sample_camera_hall.json
    uv run --no-sync python -m delever_visitors.cli.import_visitor_events \
      outputs/visitor_events/ve3_g421_cal_final_full/G421/events.jsonl --run-id ve3_g421_cal_final_full --create-run
    if [ -f outputs/visitor_events/ve3_g420_entr_final_0_60/G420/events.jsonl ]; then
      uv run --no-sync python -m delever_visitors.cli.import_visitor_events \
        outputs/visitor_events/ve3_g420_entr_final_0_60/G420/events.jsonl --run-id ve3_g420_entr_final_0_60 --create-run
    fi
  fi
  if api_up; then
    echo "API already answering on :$API_PORT; not starting another one."
  else
    DELEVER_VISITORS_API_PORT="$API_PORT" nohup uv run --no-sync python -m delever_visitors.api >"$STATE/api.log" 2>&1 &
    echo $! > "$STATE/api.pid"
    for _ in $(seq 1 30); do api_up && break; sleep 0.5; done
  fi
  status
}

down() {
  if [ ! -f "$STATE/db_url" ]; then
    echo "No stack recorded in this checkout ($STATE/db_url missing); nothing was stopped."
    return 0
  fi
  if docker inspect "$CONTAINER" >/dev/null 2>&1 && ! owns_container; then
    echo "Container $CONTAINER is not the one recorded in this checkout; nothing was stopped." >&2
    exit 1
  fi
  if [ -f "$STATE/api.pid" ]; then
    local pid; pid="$(cat "$STATE/api.pid")"
    if [[ "$pid" =~ ^[0-9]+$ ]] && [ "$(readlink "/proc/$pid/cwd" 2>/dev/null)" = "$BACKEND" ]; then
      kill "$pid" 2>/dev/null || true
    else
      echo "Recorded API PID is not this checkout's process; not stopped." >&2
    fi
    rm -f "$STATE/api.pid"
  fi
  docker rm -f "$CONTAINER" >/dev/null 2>&1 || true
  rm -f "$STATE/db_url"
  status
}

case "${1:-status}" in
  up) up ;;
  down) down ;;
  status) status ;;
  *) echo "usage: $0 up|status|down" >&2; exit 2 ;;
esac
