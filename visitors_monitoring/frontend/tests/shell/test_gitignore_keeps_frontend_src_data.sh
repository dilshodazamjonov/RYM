#!/usr/bin/env bash
# Regression (6B finding B1): `git add` of visitors_monitoring must include every frontend
# source file. The repository-root .gitignore has `data/`, which also matches
# frontend/src/data/. Uses a throwaway git directory against this work tree with --dry-run,
# so neither this repository's index nor its files are touched.
source "$(dirname "${BASH_SOURCE[0]}")/lib.sh"
G="$(mktemp -d "$WORK_ROOT/rym-gi.XXXXXX")"; trap 'rm -rf "$G"' EXIT
git init -q --bare "$G/repo.git"
dry() { git --git-dir="$G/repo.git" --work-tree="$SRC_REPO" -c core.excludesFile=/dev/null "$@"; }
FE=visitors_monitoring/frontend
would_add=$(cd "$SRC_REPO" && dry add -A --dry-run -- "$FE" | sed -E "s/^add '(.*)'$/\1/" | sort)
for dir in src scripts fixtures tests; do
  [ -d "$SRC_REPO/$FE/$dir" ] || continue
  on_disk=$(cd "$SRC_REPO" && find "$FE/$dir" -type f \( -path '*/node_modules/*' -prune -o -print \) | sort)
  missing=$(comm -23 <(echo "$on_disk") <(echo "$would_add"))
  [ -z "$missing" ] || { echo "$missing" | sed 's/^/  /'; fail "$(echo "$missing" | wc -l) $FE/$dir files would not be committed"; }
done
n_data=$(echo "$would_add" | grep -c "^$FE/src/data/")
[ "$n_data" -ge 17 ] || fail "only $n_data files under src/data would be committed (expected >= 17)"
for p in visitors_monitoring/data/x.bin visitors_monitoring/outputs/x.jsonl "$FE/.stage6/stack.env" "$FE/.local-media/x.mp4" \
  "$FE/screenshots/x.png" "$FE/design/x.html" "$FE/.demo-stack/db_url" "$FE/dist/index.html" "$FE/node_modules/x/index.js" \
  visitors_monitoring/models/w.pt "$FE/fixtures/x.mp4"; do
  (cd "$SRC_REPO" && dry check-ignore -q "$p") || fail "$p is not ignored"
done
echo "PASS: all frontend src/scripts/fixtures/tests files would be committed ($n_data under src/data); private paths stay ignored"
