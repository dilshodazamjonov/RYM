#!/usr/bin/env bash
# Regression (6B finding H1 + 6C readiness): `up` must verify the required runs, imports and
# the shared session on EVERY run. A failed first `up` must not leave a "ready" stack, the
# next `up` must resume idempotently, and a session alone must never count as ready.
#
# Disposable checkout (candidate files only), sample mode, free loopback ports. Removes only
# the stack it created. Usage: test_stage6_resume_after_failed_up.sh [--keep]
source "$(dirname "${BASH_SOURCE[0]}")/lib.sh"
KEEP="${1:-}"
T="$(mktemp -d "$WORK_ROOT/rym-resume.XXXXXX")"
FE="$T/visitors_monitoring/frontend"
S="$FE/scripts/stage6-stack.sh"
export RYM_S6_PG_PORT="$(free_port)" RYM_S6_API_PORT="$(free_port)" RYM_S6_UI_PORT="$(free_port)"
unset RYM_STACK_MODE RYM_STACK_PROJECT RYM_LOCAL_OUTPUTS
cleanup() {
  local rc=$?
  if [ -z "$KEEP" ]; then "$S" down >/dev/null 2>&1; rm -rf "$T"; else echo "kept: $T"; fi
  guard_check || rc=1
  exit $rc
}
guard_start
trap cleanup EXIT

note "checkout $T (ports pg $RYM_S6_PG_PORT, api $RYM_S6_API_PORT, ui $RYM_S6_UI_PORT)"
make_checkout "$T"
# Never substitute another script version here: the pre-6C script addresses a fixed container
# name, so its `down` in a copy would remove another checkout's database.
grep -q 'OWNER_FILE=' "$S" || fail "stack script in the copy has no ownership record; refusing to run it"
install_deps "$T"
q() { stack_q "$FE" "$1"; }
API="http://127.0.0.1:$RYM_S6_API_PORT/api/v1"
SYN="$FE/fixtures/syn_cafe_sample/S901/events.jsonl"
counts() { q "select (select count(*) from analysis_runs)||'/'||(select count(*) from operational_events)||'/'||(select count(*) from visitor_spatial_bins)||'/'||(select count(*) from replay_sessions)||'/'||(select count(*) from incident_actions)"; }

# 1. A failure after the first import: the synthetic fixture is broken, demo1 imports first.
cp "$SYN" "$T/events.good"
echo '{"not":"an event"}' >>"$SYN"
if "$S" up >"$T/up1.log" 2>&1; then fail "first up succeeded with a broken input"; fi
grep -q '^READY' "$T/up1.log" && fail "first up printed READY"
grep -q 'import of syn_cafe_sample failed' "$T/up1.log" || { tail -5 "$T/up1.log"; fail "failure does not name the run"; }
[ "$(q "select count(*) from operational_events where run_id='demo1'")" = 11 ] || fail "demo1 not imported before the failure"
[ "$(q "select count(*) from analysis_runs where run_id='syn_cafe_sample'")" = 0 ] || fail "partial synthetic run stored"
[ "$(q "select count(*) from replay_sessions")" = 0 ] || fail "session created although seeding failed"
if "$S" status >"$T/status1.log" 2>&1; then fail "status reports ready after a failed up"; fi
grep -q 'run syn_cafe_sample incomplete' "$T/status1.log" || fail "status does not name the missing run"
note "step 1: failed up named syn_cafe_sample; demo1 kept, no session, status not ready"

# 2. Retry after fixing the input: the run is completed, the session created, READY.
cp "$T/events.good" "$SYN"
"$S" up >"$T/up2.log" 2>&1 || { tail -8 "$T/up2.log"; fail "retry up failed"; }
grep -q '^READY (sample mode)' "$T/up2.log" || fail "retry up did not report READY"
c2="$(counts)"
[ "$(q "select count(*) from operational_events where run_id='syn_cafe_sample'")" = 17 ] || fail "synthetic events missing"
[ "$(q "select count(*) from replay_sessions where session_id='rym-judge' and run_id='demo1'")" = 1 ] || fail "session missing"
note "step 2: retry up READY; runs/events/bins/sessions/actions = $c2"

# A staff action in the shared session, which later ups must preserve.
curl -sf -X POST -H 'Content-Type: application/json' "$API/runs/demo1/incidents/inc_T04_76000_d086020f/actions" \
  -d '{"session_id":"rym-judge","camera_id":"hall","action_type":"acknowledge","actor_id":"test-a","recording_ts_ms":80000,"idempotency_key":"resume-test-1"}' \
  >/dev/null || fail "could not record a staff action"
c2a="$(counts)"

# 3. Another up: nothing is imported again, the action survives.
"$S" up >"$T/up3.log" 2>&1 || fail "third up failed"
grep -q '== import' "$T/up3.log" && fail "a complete stack was imported again"
[ "$(counts)" = "$c2a" ] || fail "repeated up changed the data: $c2a -> $(counts)"
note "step 3: repeated up imported nothing; counts stay $c2a"

# 4. Session present but a run missing: never ready; up restores the run, keeps the action.
q "delete from visitor_spatial_bins where run_id='syn_cafe_sample'; delete from visitor_queue_samples where run_id='syn_cafe_sample';
   delete from visitor_zone_stays where run_id='syn_cafe_sample'; delete from visitor_sessions where run_id='syn_cafe_sample';
   delete from visitor_stream_imports where run_id='syn_cafe_sample'; delete from operational_events where run_id='syn_cafe_sample';
   delete from analysis_runs where run_id='syn_cafe_sample';" >/dev/null
if "$S" status >"$T/status4.log" 2>&1; then fail "status ready while a required run is missing"; fi
grep -q 'run syn_cafe_sample incomplete' "$T/status4.log" || fail "status does not name the missing run"
"$S" up >"$T/up4.log" 2>&1 || fail "up after the run was removed failed"
grep -q '== import syn_cafe_sample' "$T/up4.log" || fail "missing run was not re-imported"
[ "$(counts)" = "$c2a" ] || fail "restore changed other data: $c2a -> $(counts)"
note "step 4: session alone was not ready; up re-imported only syn_cafe_sample; counts back to $c2a"

# 5. Events present but streams missing (an interrupted stream import): resumed without
#    duplicating events.
q "delete from visitor_spatial_bins where run_id='syn_cafe_sample'; delete from visitor_stream_imports where run_id='syn_cafe_sample';" >/dev/null
if "$S" status >/dev/null 2>&1; then fail "status ready with streams missing"; fi
"$S" up >"$T/up5.log" 2>&1 || fail "up after streams were removed failed"
[ "$(counts)" = "$c2a" ] || fail "stream resume changed counts: $c2a -> $(counts)"
note "step 5: streams resumed, events not duplicated; counts $c2a"

echo "PASS: failed up is never ready, resumes idempotently and keeps staff actions (logs: $T)"
