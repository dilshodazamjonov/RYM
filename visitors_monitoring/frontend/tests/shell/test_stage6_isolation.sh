#!/usr/bin/env bash
# Regression (6C): two checkouts never control each other's stack. Builds disposable
# checkouts A and B (candidate files, sample mode, free ports), then checks that B cannot
# stop, reuse or take over A, that tampered or stale state fails closed, and that `down` in
# B leaves A running and READY. Containers that predate the test must survive unchanged.
# Usage: test_stage6_isolation.sh [--keep]
source "$(dirname "${BASH_SOURCE[0]}")/lib.sh"
KEEP="${1:-}"
T="$(mktemp -d "$WORK_ROOT/rym-iso.XXXXXX")"
A="$T/a/visitors_monitoring/frontend" B="$T/b/visitors_monitoring/frontend"
SA="$A/scripts/stage6-stack.sh" SB="$B/scripts/stage6-stack.sh"
unset RYM_STACK_MODE RYM_STACK_PROJECT RYM_LOCAL_OUTPUTS RYM_S6_PG_PORT RYM_S6_API_PORT RYM_S6_UI_PORT
PA=("$(free_port)" "$(free_port)" "$(free_port)") PB=("$(free_port)" "$(free_port)" "$(free_port)")
ports() { env RYM_S6_PG_PORT="$1" RYM_S6_API_PORT="$2" RYM_S6_UI_PORT="$3" "${@:4}"; }
cleanup() {
  local rc=$?
  if [ -z "$KEEP" ]; then "$SB" down >/dev/null 2>&1; "$SA" down >/dev/null 2>&1; rm -rf "$T"; else echo "kept: $T"; fi
  guard_check || rc=1
  exit $rc
}
guard_start
trap cleanup EXIT

for side in a b; do make_checkout "$T/$side"; install_deps "$T/$side"; done
grep -q 'OWNER_FILE=' "$SA" || fail "stack script without ownership records; refusing to run it"

ports "${PA[@]}" "$SA" up >"$T/a-up.log" 2>&1 || { tail -5 "$T/a-up.log"; fail "A up failed"; }
ports "${PB[@]}" "$SB" up >"$T/b-up.log" 2>&1 || { tail -5 "$T/b-up.log"; fail "B up failed"; }
pa="$(sed -n 's/^PROJECT=//p' "$A/.stage6/stack.env")" pb="$(sed -n 's/^PROJECT=//p' "$B/.stage6/stack.env")"
ida="$(sed -n 's/^CONTAINER_ID=//p' "$A/.stage6/stack.env")" idb="$(sed -n 's/^CONTAINER_ID=//p' "$B/.stage6/stack.env")"
[ "$pa" != "$pb" ] || fail "both checkouts derived the same project name $pa"
[ "$(docker inspect -f '{{index .Config.Labels "rym.checkout"}}' "$ida")" = "$T/a/visitors_monitoring" ] || fail "A container not labelled with its checkout"
ev_a="$(stack_q "$A" 'select count(*) from operational_events')"
note "A=$pa (${ida:0:12}), B=$pb (${idb:0:12}); both READY; A has $ev_a events"

# 1. B's record pointing at A's container (copied or tampered state): every command refuses.
cp "$B/.stage6/stack.env" "$T/b.env"
sed -i "s/^CONTAINER_ID=.*/CONTAINER_ID=$ida/" "$B/.stage6/stack.env"
if "$SB" down >"$T/1.log" 2>&1; then fail "B down accepted A's container ID"; fi
if "$SB" up >>"$T/1.log" 2>&1; then fail "B up accepted A's container ID"; fi
if "$SB" restart-api >>"$T/1.log" 2>&1; then fail "B restart-api accepted A's container ID"; fi
docker inspect "$ida" >/dev/null 2>&1 || fail "A's container was removed"
cp "$T/b.env" "$B/.stage6/stack.env"
note "step 1: tampered container ID refused by down/up/restart-api; A intact"

# 2. A record copied from another checkout is refused (checkout path differs).
cp "$A/.stage6/stack.env" "$B/.stage6/stack.env"
if "$SB" down >"$T/2.log" 2>&1; then fail "B down accepted A's ownership record"; fi
grep -q "belongs to checkout" "$T/2.log" || fail "copied record not detected"
cp "$T/b.env" "$B/.stage6/stack.env"
note "step 2: copied ownership record refused"

# 3. B's PID record pointing at A's API process: B never stops it.
cp "$B/.stage6/api.pid" "$T/b.api.pid"
cp "$A/.stage6/api.pid" "$B/.stage6/api.pid"
"$SB" restart-api >"$T/3.log" 2>&1 || true
kill -0 "$(cat "$A/.stage6/api.pid")" 2>/dev/null || fail "B stopped A's API process"
grep -q 'not this checkout' "$T/3.log" || fail "foreign PID not reported"
cp "$T/b.api.pid" "$B/.stage6/api.pid" 2>/dev/null || true
note "step 3: B refused to stop A's API (PID record of another checkout)"

# 4. down in B leaves A running and READY with the same data.
"$SB" down >"$T/4.log" 2>&1 || fail "B down failed"
docker inspect "$idb" >/dev/null 2>&1 && fail "B's container still exists after down"
"$SA" status >"$T/a-status.log" 2>&1 || { cat "$T/a-status.log"; fail "A not READY after B down"; }
[ "$(stack_q "$A" 'select count(*) from operational_events')" = "$ev_a" ] || fail "A's data changed"
curl -sf "http://127.0.0.1:${PA[1]}/ready" >/dev/null || fail "A's API not ready"
curl -sf "http://127.0.0.1:${PA[2]}/" >/dev/null || fail "A's UI down"
note "step 4: B down removed only B; A READY, $ev_a events, API and UI answer"

# 5. A fresh B may not take A's name or ports.
if RYM_STACK_PROJECT="$pa" ports "${PB[@]}" "$SB" up >"$T/5.log" 2>&1; then fail "B took over A's project name"; fi
grep -q "not recorded for this checkout" "$T/5.log" || { cat "$T/5.log"; fail "name takeover not explained"; }
if ports "${PA[@]}" "$SB" up >"$T/5b.log" 2>&1; then fail "B started on A's ports"; fi
grep -q "already in use" "$T/5b.log" || { cat "$T/5b.log"; fail "busy port not explained"; }
[ ! -f "$B/.stage6/stack.env" ] || fail "failed up left an ownership record"
note "step 5: B refused A's project name and A's busy ports, recorded nothing"

# 6. Legacy-looking state without an ownership record: down touches nothing, up refuses.
echo 'postgresql+psycopg://delever:x@127.0.0.1:1/rym_s6_demo' >"$B/.stage6/db_url"
"$SB" down >"$T/6.log" 2>&1 || fail "down with legacy state errored"
grep -q 'nothing was stopped' "$T/6.log" || fail "legacy down did not say it stopped nothing"
if "$SB" up >>"$T/6.log" 2>&1; then fail "up accepted unrecorded legacy state"; fi
rm -f "$B/.stage6/db_url"
"$SA" status >/dev/null 2>&1 || fail "A not READY at the end"
note "step 6: unrecorded legacy state: down stopped nothing, up refused; A still READY"

echo "PASS: checkouts are isolated; B's down and failed takeovers leave A healthy"
