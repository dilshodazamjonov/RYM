#!/usr/bin/env bash
# RYM Stage 6 local stack: PostgreSQL 18 (disposable container) + migrations + imports
# + FastAPI (5B.2 routes on) + Vite. Every checkout owns its own stack.
#
#   scripts/stage6-stack.sh up              # start or resume; verifies the seeded data every time
#   scripts/stage6-stack.sh status          # read-only: services and data readiness
#   scripts/stage6-stack.sh restart-api     # restart only the API this checkout started
#   scripts/stage6-stack.sh restart-ui      # restart only the Vite server this checkout started
#   scripts/stage6-stack.sh down            # stop this checkout's processes, remove its container
#   scripts/stage6-stack.sh adopt-legacy    # one-time: record ownership of a pre-6C stack (rym_s6)
#
# Mode (RYM_STACK_MODE, fixed when the stack is first created):
#   sample        default. Tracked inputs only: Otabek's table sample (demo1) and the
#                 SYNTHETIC café fixture (syn_cafe_sample). Works from a clean clone.
#   presentation  the four local runs (demo1, ve3 calibration, Stage 4C pipeline D, G420) read
#                 from local, git-ignored exports under RYM_LOCAL_OUTPUTS (default ../outputs).
#
# Isolation. The project name (container <project>_pg, database <project>_demo) defaults to
# rym_<hash of this checkout's path>; override with RYM_STACK_PROJECT. Ownership is recorded
# in .stage6/stack.env (mode 600, git-ignored) together with the container ID. Nothing is
# stopped or removed unless the recorded container ID, its owner/checkout labels and each
# process's command line, working directory and port all match; any mismatch fails closed.
#
# Ports (loopback only): PostgreSQL 55471, API 8011, UI 5175, overridable with
# RYM_S6_PG_PORT / RYM_S6_API_PORT / RYM_S6_UI_PORT. A busy port fails closed; it is never
# taken over. The generated database URL is never printed.
set -euo pipefail
umask 077

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd -P)"   # frontend/
BACKEND="$(cd "$HERE/.." && pwd -P)"                          # visitors_monitoring/
REPO="$(cd "$BACKEND/.." && pwd -P)"
STATE="$HERE/.stage6"
OWNER_FILE="$STATE/stack.env"
SESSION_ID=rym-judge

log() { printf '%s\n' "$*"; }
die() { printf 'stage6-stack: %s\n' "$*" >&2; exit 1; }
port_busy() { ss -ltnH 2>/dev/null | awk '{print $4}' | grep -qE "[:.]$1\$"; }
http_ok() { curl -sf --max-time 3 "$1" >/dev/null 2>&1; }

mkdir -p "$STATE" && chmod 700 "$STATE"

# ---------------------------------------------------------------- identity / ownership
PROJECT="" CONTAINER_ID="" MODE="" PG_PORT="" API_PORT="" UI_PORT="" LEGACY=0 CHECKOUT=""

load_owner() {
  [ -f "$OWNER_FILE" ] || return 1
  local key value
  while IFS='=' read -r key value; do
    case "$key" in
      PROJECT) [[ "$value" =~ ^[a-z][a-z0-9_]{2,39}$ ]] && PROJECT="$value" ;;
      CONTAINER_ID) [[ "$value" =~ ^[0-9a-f]{64}$ ]] && CONTAINER_ID="$value" ;;
      MODE) [[ "$value" =~ ^(sample|presentation)$ ]] && MODE="$value" ;;
      PG_PORT | API_PORT | UI_PORT) [[ "$value" =~ ^[0-9]{2,5}$ ]] && printf -v "$key" '%s' "$value" ;;
      LEGACY) [ "$value" = 1 ] && LEGACY=1 ;;
      CHECKOUT) CHECKOUT="$value" ;;
      '' | \#*) ;;
      *) die "unexpected key '$key' in $OWNER_FILE" ;;
    esac
  done <"$OWNER_FILE"
  [ -n "$PROJECT" ] && [ -n "$MODE" ] && [ -n "$PG_PORT" ] && [ -n "$API_PORT" ] && [ -n "$UI_PORT" ] \
    || die "incomplete ownership record $OWNER_FILE; inspect it, then run down"
  [ "$CHECKOUT" = "$BACKEND" ] || die "ownership record belongs to checkout '$CHECKOUT', not '$BACKEND' (copied state?)"
  local v env rec
  for v in RYM_S6_PG_PORT:PG_PORT RYM_S6_API_PORT:API_PORT RYM_S6_UI_PORT:UI_PORT RYM_STACK_MODE:MODE RYM_STACK_PROJECT:PROJECT; do
    env="${v%%:*}" rec="${v##*:}"
    if [ -n "${!env:-}" ] && [ "${!env}" != "${!rec}" ]; then
      die "$env=${!env} differs from this stack's recorded $rec=${!rec}; run down first or unset it"
    fi
  done
  return 0
}

new_identity() {
  local digest; digest="$(printf '%s' "$BACKEND" | sha256sum | cut -c1-10)"
  PROJECT="${RYM_STACK_PROJECT:-rym_$digest}"
  [[ "$PROJECT" =~ ^[a-z][a-z0-9_]{2,39}$ ]] || die "RYM_STACK_PROJECT must match ^[a-z][a-z0-9_]{2,39}$"
  MODE="${RYM_STACK_MODE:-sample}"
  [[ "$MODE" =~ ^(sample|presentation)$ ]] || die "RYM_STACK_MODE must be sample or presentation"
  PG_PORT="${RYM_S6_PG_PORT:-55471}" API_PORT="${RYM_S6_API_PORT:-8011}" UI_PORT="${RYM_S6_UI_PORT:-5175}"
  CHECKOUT="$BACKEND"
}

write_owner() {
  local tmp="$OWNER_FILE.tmp"
  printf '# RYM stack ownership record (never copy between checkouts)\nPROJECT=%s\nCONTAINER_ID=%s\nMODE=%s\nPG_PORT=%s\nAPI_PORT=%s\nUI_PORT=%s\nLEGACY=%s\nCHECKOUT=%s\n' \
    "$PROJECT" "$CONTAINER_ID" "$MODE" "$PG_PORT" "$API_PORT" "$UI_PORT" "$LEGACY" "$CHECKOUT" >"$tmp"
  mv "$tmp" "$OWNER_FILE"
}

container() { printf '%s_pg' "$PROJECT"; }
db_name() { printf '%s_demo' "$PROJECT"; }
label() { docker inspect -f "{{index .Config.Labels \"$2\"}}" "$1" 2>/dev/null || true; }

# 0 if the recorded container is exactly the one running under our name, 3 if no container
# of that name exists (stale state), 1 on any mismatch.
check_container() {
  local name id co bound
  name="$(container)"
  id="$(docker inspect -f '{{.Id}}' "$name" 2>/dev/null || true)"
  [ -n "$id" ] || return 3
  [ "$id" = "$CONTAINER_ID" ] || { log "container $name has ID ${id:0:12}, recorded ${CONTAINER_ID:0:12}" >&2; return 1; }
  [ "$(label "$name" owner)" = "$PROJECT" ] || { log "container $name is not labelled owner=$PROJECT" >&2; return 1; }
  co="$(label "$name" rym.checkout)"
  if [ "$LEGACY" = 1 ]; then
    [ -z "$co" ] || [ "$co" = "$BACKEND" ] || return 1
  else
    [ "$co" = "$BACKEND" ] || { log "container $name belongs to checkout '$co'" >&2; return 1; }
  fi
  bound="$(docker inspect -f '{{range $p, $b := .HostConfig.PortBindings}}{{range $b}}{{.HostIp}}:{{.HostPort}}{{end}}{{end}}' "$name")"
  [ "$bound" = "127.0.0.1:$PG_PORT" ] || { log "container $name is bound to $bound, recorded 127.0.0.1:$PG_PORT" >&2; return 1; }
  [ "$(docker inspect -f '{{.State.Running}}' "$name")" = true ] || { log "container $name is not running" >&2; return 1; }
  return 0
}

psql_q() { docker exec "$(container)" psql -U delever -d "$(db_name)" -v ON_ERROR_STOP=1 -tAc "$1"; }

# Refuse to migrate or import unless the URL points at this stack's own container and database.
verify_target() {
  local url; url="$(cat "$STATE/db_url")"
  case "$url" in
    "postgresql+psycopg://delever:"*"@127.0.0.1:${PG_PORT}/$(db_name)") ;;
    *) die "refusing: database URL does not target 127.0.0.1:${PG_PORT}/$(db_name)" ;;
  esac
  check_container || die "refusing: container ownership check failed"
  [ "$(psql_q 'select current_database()')" = "$(db_name)" ] || die "refusing: database check failed"
}

# ---------------------------------------------------------------- processes
# A recorded PID is ours only if it still runs the expected command, in the expected
# directory, for the expected port (API: environment, incl. this stack's database; Vite:
# command line).
pid_is_ours() {
  local file="$1" kind="$2" pid cmd cwd
  [ -f "$file" ] || return 1
  pid="$(cat "$file")"
  [[ "$pid" =~ ^[0-9]+$ ]] && [ -r "/proc/$pid/cmdline" ] || return 1
  cmd="$(tr '\0' ' ' <"/proc/$pid/cmdline")"
  cwd="$(readlink "/proc/$pid/cwd" 2>/dev/null || true)"
  case "$kind" in
    api)
      [[ "$cmd" == *"-m delever_visitors.api"* ]] && [ "$cwd" = "$BACKEND" ] || return 1
      tr '\0' '\n' <"/proc/$pid/environ" 2>/dev/null | grep -qx "DELEVER_VISITORS_API_PORT=$API_PORT" || return 1
      [ -f "$STATE/db_url" ] || return 1
      tr '\0' '\n' <"/proc/$pid/environ" 2>/dev/null | grep -qxF "DELEVER_VISITORS_DATABASE_URL=$(cat "$STATE/db_url")" || return 1 ;;
    ui)
      [[ "$cmd" == *vite*"--port $UI_PORT "* ]] && [ "$cwd" = "$HERE" ] || return 1 ;;
    *) return 1 ;;
  esac
}

stop_pid() {
  local file="$1" kind="$2" pid
  [ -f "$file" ] || return 0
  if pid_is_ours "$file" "$kind"; then
    pid="$(cat "$file")"
    kill "$pid" 2>/dev/null || true
    for _ in $(seq 1 40); do kill -0 "$pid" 2>/dev/null || break; sleep 0.25; done
    if kill -0 "$pid" 2>/dev/null; then die "$kind process $pid did not stop"; fi
  else
    log "note: $kind PID record is stale or not this checkout's process; nothing was stopped" >&2
  fi
  rm -f "$file"
}

# ---------------------------------------------------------------- mode inputs
OUTPUTS="${RYM_LOCAL_OUTPUTS:-$BACKEND/outputs}"
TABLES_EVENTS="$REPO/unoccupied_tables/handoff/sample_table_events.jsonl"
TABLES_CONFIG="$REPO/unoccupied_tables/configs/sample_camera_hall.json"
SYN_DIR="$HERE/fixtures/syn_cafe_sample/S901"
CAL_DIR="$OUTPUTS/visitor_events/ve3_g421_cal_final_full/G421"
CAL_MEDIA="$OUTPUTS/reports/g421_cal_trk_final_full/G421.json"
D_DIR="$OUTPUTS/visitor_events/s4c_main_D_botsort_R/G421"
G420_DIR="$OUTPUTS/visitor_events/ve3_g420_entr_final_0_60/G420"

# One line per required run: "run_id|kind|events file|extra input"
# kind: table | streams | streams+media | events
runs_for_mode() {
  printf '%s\n' "demo1|table|$TABLES_EVENTS|$TABLES_CONFIG"
  if [ "$MODE" = sample ]; then
    printf '%s\n' "syn_cafe_sample|streams|$SYN_DIR/events.jsonl|"
  else
    printf '%s\n' "ve3_g421_cal_final_full|streams+media|$CAL_DIR/events.jsonl|$CAL_MEDIA" \
      "s4c_main_D_botsort_R|streams|$D_DIR/events.jsonl|" \
      "ve3_g420_entr_final_0_60|events|$G420_DIR/events.jsonl|"
  fi
}

check_inputs() {
  local missing=() run kind file extra
  while IFS='|' read -r run kind file extra; do
    [ -f "$file" ] || missing+=("$run: $file")
    [ -z "$extra" ] || [ -f "$extra" ] || missing+=("$run: $extra")
    case "$kind" in streams*) [ -f "$(dirname "$file")/report.json" ] || missing+=("$run: $(dirname "$file")/report.json") ;; esac
  done < <(runs_for_mode)
  if [ ${#missing[@]} -gt 0 ]; then
    log "Missing inputs for mode '$MODE':" >&2
    printf '  %s\n' "${missing[@]}" >&2
    if [ "$MODE" = presentation ]; then log "Presentation mode reads local exports from RYM_LOCAL_OUTPUTS (now: $OUTPUTS)." >&2; fi
    exit 1
  fi
}

check_prereqs() {
  command -v docker >/dev/null || die "docker is required"
  command -v curl >/dev/null || die "curl is required"
  command -v ss >/dev/null || die "ss (iproute2) is required"
  command -v python3 >/dev/null || die "python3 is required"
  [ -x "$BACKEND/.venv/bin/python" ] || die "backend environment missing: cd $BACKEND && uv sync --frozen --extra backend"
  [ -x "$HERE/node_modules/.bin/vite" ] || die "frontend dependencies missing: cd $HERE && npm ci"
}

distinct_events() {  # number of distinct event_id values in a JSONL file
  python3 -I -c 'import json,sys
ids=set()
for line in open(sys.argv[1],encoding="utf-8-sig"):
    if line.strip(): ids.add(json.loads(line)["event_id"])
print(len(ids))' "$1"
}

# Is RUN fully imported? Its events match the file; streams and media are recorded when expected.
run_complete() {
  local run="$1" kind="$2" file="$3" src
  [ "$(psql_q "select count(*) from analysis_runs where run_id = '$run'")" = 1 ] || return 1
  # A verified combined run (Stage 8B) also holds the other pipeline's events: count only this file's.
  case "$kind" in table) src=table_pipeline ;; *) src=visitor_pipeline ;; esac
  [ "$(psql_q "select count(*) from operational_events where run_id = '$run' and source = '$src'")" = "$(distinct_events "$file")" ] || return 1
  case "$kind" in
    streams*) [ "$(psql_q "select count(*) from visitor_stream_imports where run_id = '$run'")" -ge 1 ] || return 1 ;;
  esac
  case "$kind" in
    *media) [ "$(psql_q "select count(*) from run_media where run_id = '$run'")" -ge 1 ] || return 1 ;;
  esac
  return 0
}

import_run() {
  local run="$1" kind="$2" file="$3" extra="$4"
  local py=(env "DELEVER_VISITORS_DATABASE_URL=$(cat "$STATE/db_url")" "$BACKEND/.venv/bin/python" -m)
  local args=()
  case "$kind" in
    table) args=(delever_visitors.cli.import_table_events "$file" --run-id "$run" --create-run --camera-config "$extra") ;;
    streams) args=(delever_visitors.cli.import_visitor_events "$file" --run-id "$run" --create-run --with-streams) ;;
    streams+media) args=(delever_visitors.cli.import_visitor_events "$file" --run-id "$run" --create-run --with-streams --media-report "$extra") ;;
    events) args=(delever_visitors.cli.import_visitor_events "$file" --run-id "$run" --create-run) ;;
  esac
  log "== import $run ($kind)"
  local out; out="$(cd "$BACKEND" && "${py[@]}" "${args[@]}")" || return 1
  printf '%s\n' "$out" | tail -1
}

# Import every run that is not complete. Imports are idempotent and complete runs are left
# untouched, so sessions and staff actions are preserved. Fails naming the run.
seed() {
  local run kind file extra
  while IFS='|' read -r run kind file extra; do
    if run_complete "$run" "$kind" "$file"; then continue; fi
    import_run "$run" "$kind" "$file" "$extra" || die "import of $run failed; fix the cause and rerun: scripts/stage6-stack.sh up"
    run_complete "$run" "$kind" "$file" || die "$run is still incomplete after import"
  done < <(runs_for_mode)
}

session_run() { psql_q "select run_id from replay_sessions where session_id = '$SESSION_ID'"; }
session_ready() { [ "$(session_run)" = demo1 ]; }

ensure_session() {
  session_ready && return 0
  [ -z "$(session_run)" ] || die "session $SESSION_ID exists for another run"
  curl -sf --max-time 5 -X POST -H 'Content-Type: application/json' \
    -d "{\"session_id\":\"$SESSION_ID\",\"label\":\"RYM judge demo\"}" \
    "http://127.0.0.1:$API_PORT/api/v1/runs/demo1/replay-sessions" >/dev/null \
    || die "could not create shared session $SESSION_ID; rerun: scripts/stage6-stack.sh up"
  session_ready || die "shared session $SESSION_ID was not stored"
  log "shared session $SESSION_ID ready for demo1"
}

# ---------------------------------------------------------------- services
start_db() {
  local name pw ok=0
  name="$(container)"
  if docker inspect "$name" >/dev/null 2>&1; then
    die "a container named $name exists but is not recorded for this checkout; set RYM_STACK_PROJECT to another name"
  fi
  pw="$(python3 -I -c 'import secrets; print(secrets.token_urlsafe(18))')"
  printf 'postgresql+psycopg://delever:%s@127.0.0.1:%s/%s\n' "$pw" "$PG_PORT" "$(db_name)" >"$STATE/db_url"
  CONTAINER_ID="$(docker run -d --name "$name" --label owner="$PROJECT" --label rym.checkout="$BACKEND" \
    -e POSTGRES_USER=delever -e POSTGRES_PASSWORD="$pw" -e POSTGRES_DB="$(db_name)" \
    -p "127.0.0.1:${PG_PORT}:5432" --tmpfs /var/lib/postgresql:rw postgres:18-alpine)"
  write_owner
  for _ in $(seq 1 60); do
    if docker exec "$name" pg_isready -h 127.0.0.1 -U delever -d "$(db_name)" >/dev/null 2>&1 \
      && docker exec "$name" psql -h 127.0.0.1 -U delever -d "$(db_name)" -tAc 'select 1' >/dev/null 2>&1; then
      ok=1; break
    fi
    sleep 0.5
  done
  [ "$ok" = 1 ] || die "PostgreSQL did not become ready"
}

start_api() {
  if pid_is_ours "$STATE/api.pid" api; then
    if http_ok "http://127.0.0.1:$API_PORT/health"; then log "API already running on :$API_PORT (pid $(cat "$STATE/api.pid"))"; return; fi
    log "API process is ours but not answering; restarting it"
    stop_pid "$STATE/api.pid" api
  fi
  rm -f "$STATE/api.pid"
  if port_busy "$API_PORT"; then die "port $API_PORT is in use by a process this checkout did not start"; fi
  # A simple command in the background, so $! is the server process itself.
  (cd "$BACKEND" || exit 1
    DELEVER_VISITORS_DATABASE_URL="$(cat "$STATE/db_url")" DELEVER_VISITORS_ENABLE_STAGE_5B2=true \
      DELEVER_VISITORS_API_HOST=127.0.0.1 DELEVER_VISITORS_API_PORT="$API_PORT" \
      nohup .venv/bin/python -m delever_visitors.api >"$STATE/api.log" 2>&1 &
    echo $! >"$STATE/api.pid")
  for _ in $(seq 1 60); do http_ok "http://127.0.0.1:$API_PORT/health" && return 0; sleep 0.25; done
  die "API did not answer on :$API_PORT (log: $STATE/api.log)"
}

start_ui() {
  if pid_is_ours "$STATE/ui.pid" ui; then
    if http_ok "http://127.0.0.1:$UI_PORT/"; then log "UI already running on :$UI_PORT (pid $(cat "$STATE/ui.pid"))"; return; fi
    log "UI process is ours but not answering; restarting it"
    stop_pid "$STATE/ui.pid" ui
  fi
  rm -f "$STATE/ui.pid"
  if port_busy "$UI_PORT"; then die "port $UI_PORT is in use by a process this checkout did not start"; fi
  (cd "$HERE" || exit 1
    VITE_API_PROXY_TARGET="http://127.0.0.1:$API_PORT" \
      nohup node node_modules/.bin/vite --host 127.0.0.1 --port "$UI_PORT" --strictPort >"$STATE/ui.log" 2>&1 &
    echo $! >"$STATE/ui.pid")
  for _ in $(seq 1 80); do http_ok "http://127.0.0.1:$UI_PORT/" && return 0; sleep 0.25; done
  die "UI did not answer on :$UI_PORT (log: $STATE/ui.log)"
}

# Read-only readiness: required runs complete, session present, API (5B.2) and UI ours and up.
readiness() {
  local problems=() run kind file extra rc=0
  check_container || rc=$?
  if [ "$rc" != 0 ]; then log "not ready: database container missing or not this checkout's"; return 1; fi
  while IFS='|' read -r run kind file extra; do
    if [ ! -f "$file" ]; then problems+=("input missing for $run: $file"); continue; fi
    run_complete "$run" "$kind" "$file" || problems+=("run $run incomplete")
  done < <(runs_for_mode)
  session_ready || problems+=("shared session $SESSION_ID missing")
  { pid_is_ours "$STATE/api.pid" api && http_ok "http://127.0.0.1:$API_PORT/ready"; } || problems+=("API not running from this checkout")
  if http_ok "http://127.0.0.1:$API_PORT/health"; then
    curl -s --max-time 5 "http://127.0.0.1:$API_PORT/openapi.json" | grep -q '/actions' || problems+=("API without 5B.2 staff routes")
  fi
  { pid_is_ours "$STATE/ui.pid" ui && http_ok "http://127.0.0.1:$UI_PORT/"; } || problems+=("UI not running from this checkout")
  if [ ${#problems[@]} -gt 0 ]; then
    log "not ready:"
    printf '  %s\n' "${problems[@]}"
    return 1
  fi
  log "READY ($MODE mode)"
}

status() {
  if ! load_owner; then
    log "no stack recorded for this checkout ($BACKEND)"
    if [ -f "$STATE/db_url" ]; then log "legacy state found in $STATE: run scripts/stage6-stack.sh adopt-legacy"; fi
    return 1
  fi
  log "project:   $PROJECT ($MODE mode)"
  log "database:  $(container) $(docker ps --filter "id=$CONTAINER_ID" --format '{{.Status}}' 2>/dev/null) (127.0.0.1:$PG_PORT)"
  log "api:       http://127.0.0.1:$API_PORT  pid $(cat "$STATE/api.pid" 2>/dev/null || echo -)"
  log "ui:        http://127.0.0.1:$UI_PORT/  pid $(cat "$STATE/ui.pid" 2>/dev/null || echo -)"
  readiness
}

# ---------------------------------------------------------------- commands
cmd_up() {
  check_prereqs
  if load_owner; then
    local rc=0
    check_container || rc=$?
    [ "$rc" != 3 ] || die "recorded container $(container) no longer exists (stale state). Run scripts/stage6-stack.sh down, then up"
    [ "$rc" = 0 ] || die "refusing: container ownership mismatch"
    [ -f "$STATE/db_url" ] || die "database URL missing from $STATE; run down, then up"
    check_inputs
  else
    [ ! -f "$STATE/db_url" ] || die "legacy state in $STATE without an ownership record; run adopt-legacy or inspect it"
    new_identity
    check_inputs
    local p
    for p in "$PG_PORT" "$API_PORT" "$UI_PORT"; do
      if port_busy "$p"; then die "port $p is already in use; choose free ports with RYM_S6_PG_PORT / RYM_S6_API_PORT / RYM_S6_UI_PORT"; fi
    done
    log "creating stack $PROJECT ($MODE mode) for $BACKEND"
    start_db
  fi
  verify_target
  (cd "$BACKEND" && DELEVER_VISITORS_DATABASE_URL="$(cat "$STATE/db_url")" .venv/bin/python -m alembic upgrade head)
  (cd "$BACKEND" && DELEVER_VISITORS_DATABASE_URL="$(cat "$STATE/db_url")" .venv/bin/python -m alembic current 2>/dev/null) \
    | grep -q '(head)' || die "database is not at the Alembic head revision (Stage 7 needs 0003)"
  seed
  start_api
  ensure_session
  start_ui
  status || die "stack is not ready"
}

cmd_down() {
  if ! load_owner; then
    log "no stack recorded for this checkout; nothing was stopped"
    if [ -f "$STATE/db_url" ]; then log "legacy state present: run adopt-legacy first"; fi
    return 0
  fi
  local rc=0
  check_container || rc=$?
  [ "$rc" = 0 ] || [ "$rc" = 3 ] || die "refusing: container $(container) does not match this checkout's record; nothing was stopped"
  stop_pid "$STATE/ui.pid" ui
  stop_pid "$STATE/api.pid" api
  if [ "$rc" = 0 ]; then docker rm -f "$CONTAINER_ID" >/dev/null; log "removed container $(container)"; fi
  rm -f "$STATE/db_url" "$OWNER_FILE"
  log "stack $PROJECT is down"
}

# Record ownership of a stack started by the pre-6C script (fixed name rym_s6) from this
# checkout. Proof: its API process runs from this checkout, on its port, against this
# state's database URL, and the container is the labelled rym_s6 one on that URL's port.
cmd_adopt_legacy() {
  [ ! -f "$OWNER_FILE" ] || die "ownership already recorded"
  [ -f "$STATE/db_url" ] || die "no legacy state in $STATE"
  PROJECT=rym_s6 MODE=presentation LEGACY=1 CHECKOUT="$BACKEND"
  PG_PORT="$(sed -nE 's#.*@127\.0\.0\.1:([0-9]+)/.*#\1#p' "$STATE/db_url")"
  API_PORT="${RYM_S6_API_PORT:-8011}" UI_PORT="${RYM_S6_UI_PORT:-5175}"
  CONTAINER_ID="$(docker inspect -f '{{.Id}}' rym_s6_pg 2>/dev/null || true)"
  [ -n "$CONTAINER_ID" ] || die "container rym_s6_pg not found"
  check_container || die "container rym_s6_pg does not match the legacy record"
  pid_is_ours "$STATE/api.pid" api || die "the recorded API process is not this checkout's (cwd, port and database must match)"
  pid_is_ours "$STATE/ui.pid" ui || die "the recorded UI process is not this checkout's"
  write_owner
  log "recorded ownership of legacy stack rym_s6 (container ${CONTAINER_ID:0:12}) for $BACKEND"
  status || true
}

case "${1:-status}" in
  up) cmd_up ;;
  status) status ;;
  restart-api)
    load_owner || die "no stack recorded for this checkout"
    check_container || die "refusing: container ownership mismatch"
    stop_pid "$STATE/api.pid" api
    start_api
    status ;;
  restart-ui)
    load_owner || die "no stack recorded for this checkout"
    stop_pid "$STATE/ui.pid" ui
    start_ui
    status ;;
  down) cmd_down ;;
  adopt-legacy) cmd_adopt_legacy ;;
  *) echo "usage: $0 up|status|restart-api|restart-ui|down|adopt-legacy" >&2; exit 2 ;;
esac
