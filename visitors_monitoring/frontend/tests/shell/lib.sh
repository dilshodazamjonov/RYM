#!/usr/bin/env bash
# Shared helpers for the stack regression tests. Every test works on DISPOSABLE checkouts
# built from the release candidate (tracked + untracked-but-not-ignored files, i.e. what a
# commit would contain), on free loopback ports, and removes only what it created.
set -uo pipefail

TESTS_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)"
SRC_REPO="${RYM_TEST_REPO:-$(git -C "$TESTS_DIR" rev-parse --show-toplevel)}"
WORK_ROOT="${RYM_TEST_WORK:-${TMPDIR:-/tmp}}"

fail() { echo "FAIL: $*"; exit 1; }
note() { echo "-- $*"; }

free_port() {
  python3 -I -c 'import socket; s=socket.socket(); s.bind(("127.0.0.1",0)); print(s.getsockname()[1]); s.close()'
}

# make_checkout DEST: copy the candidate files of visitors_monitoring plus the two read-only
# unoccupied_tables folders the sample mode needs. No ignored outputs, no state, no symlinks.
make_checkout() {
  local dest="$1"
  mkdir -p "$dest"
  # Tracked files deleted in the work tree are skipped: the copy is what a commit would contain.
  (cd "$SRC_REPO" && git ls-files -co --exclude-standard -z -- visitors_monitoring unoccupied_tables/handoff unoccupied_tables/configs \
    | while IFS= read -r -d '' f; do [ -e "$f" ] && printf '%s\0' "$f"; done \
    | tar --null -T - -cf -) | tar -C "$dest" -xf -
  [ -z "$(find "$dest" -type l)" ] || fail "candidate copy contains symlinks"
}

# install_deps DEST: the README prerequisites, in the copy (shared download caches only).
install_deps() {
  local dest="$1"
  (cd "$dest/visitors_monitoring" && env -u VIRTUAL_ENV -u UV_PROJECT_ENVIRONMENT uv sync -q --frozen --extra backend) || fail "uv sync failed"
  (cd "$dest/visitors_monitoring/frontend" && PLAYWRIGHT_SKIP_BROWSER_DOWNLOAD=1 npm ci -s --no-audit --no-fund >/dev/null) || fail "npm ci failed"
}

# Read-only query against a disposable stack's own database (identity from its record).
stack_q() {
  local fe="$1" sql="$2" project
  project="$(sed -n 's/^PROJECT=//p' "$fe/.stage6/stack.env")"
  docker exec "${project}_pg" psql -U delever -d "${project}_demo" -tAc "$sql"
}

# Every container that existed before the test (other stacks, live demos) must still be
# running with the same ID afterwards. Call guard_start first and guard_check at the end.
GUARD_FILE=""
guard_start() {
  GUARD_FILE="$(mktemp "$WORK_ROOT/rym-guard.XXXXXX")"
  docker ps -q --no-trunc | sort >"$GUARD_FILE"
}
guard_check() {
  [ -n "$GUARD_FILE" ] || return 0
  local gone; gone="$(comm -23 "$GUARD_FILE" <(docker ps -q --no-trunc | sort))"
  rm -f "$GUARD_FILE"
  if [ -n "$gone" ]; then echo "FAIL: containers that predate the test stopped or vanished: $gone"; return 1; fi
  echo "-- guard: all $(wc -l <<<"$(docker ps -q)") pre-existing containers still running"
}
