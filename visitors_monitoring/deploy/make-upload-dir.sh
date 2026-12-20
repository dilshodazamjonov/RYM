#!/usr/bin/env bash
# Build the folder that `railway up` uploads: the Docker allow-list from this checkout plus the
# derived café analytics bundle (deploy/cafe-data), which is never committed.
#
#   RYM_PUBLIC_MEDIA=DIR visitors_monitoring/deploy/make-upload-dir.sh DEST [OUTPUTS]
#
# OUTPUTS defaults to visitors_monitoring/outputs. Only event, report, session, crossing, zone,
# queue and binned-position files are copied; recordings and model files are never read.
# Absolute paths inside the JSON reports are reduced to bare file names.
# RYM_PUBLIC_MEDIA (optional): a folder of approved, derived web excerpts (*.mp4 and *.jpg
# only), copied to deploy/media/ and served at /local-media/. Raw recordings never go there.
set -euo pipefail
DEST="${1:?usage: make-upload-dir.sh DEST [OUTPUTS]}"
HERE="$(cd "$(dirname "$0")" && pwd)"
REPO="$(cd "$HERE/../.." && pwd)"
OUTPUTS="$(cd "${2:-$REPO/visitors_monitoring/outputs}" && pwd)"
[ ! -e "$DEST" ] || [ -z "$(ls -A "$DEST")" ] || { echo "DEST must be empty or absent: $DEST" >&2; exit 1; }
mkdir -p "$DEST"
DEST="$(cd "$DEST" && pwd)"

cd "$REPO"
git ls-files -z --cached --others --exclude-standard -- \
  Dockerfile .dockerignore railway.json \
  visitors_monitoring/pyproject.toml visitors_monitoring/uv.lock visitors_monitoring/README.md \
  visitors_monitoring/alembic.ini visitors_monitoring/src visitors_monitoring/migrations \
  visitors_monitoring/config visitors_monitoring/deploy \
  visitors_monitoring/frontend/package.json visitors_monitoring/frontend/package-lock.json \
  visitors_monitoring/frontend/index.html visitors_monitoring/frontend/vite.config.ts \
  visitors_monitoring/frontend/vite-local-media.ts visitors_monitoring/frontend/components.json \
  'visitors_monitoring/frontend/tsconfig*.json' visitors_monitoring/frontend/public \
  visitors_monitoring/frontend/src visitors_monitoring/frontend/fixtures/syn_cafe_sample \
  unoccupied_tables/handoff/sample_table_events.jsonl unoccupied_tables/configs/sample_camera_hall.json \
  | rsync -a --from0 --files-from=- ./ "$DEST/"

BUNDLE="$DEST/visitors_monitoring/deploy/cafe-data"
for run in s4c_main_D_botsort_R/G421 ve3_g421_cal_final_full/G421 ve3_g420_entr_final_0_60/G420; do
  mkdir -p "$BUNDLE/visitor_events/$run"
  for f in events.jsonl report.json sessions.jsonl crossings.jsonl zone_interactions.jsonl \
           queue_samples.jsonl spatial_observations.jsonl; do
    [ ! -f "$OUTPUTS/visitor_events/$run/$f" ] || cp "$OUTPUTS/visitor_events/$run/$f" "$BUNDLE/visitor_events/$run/"
  done
done
mkdir -p "$BUNDLE/reports/g421_cal_trk_final_full"
cp "$OUTPUTS/reports/g421_cal_trk_final_full/G421.json" "$BUNDLE/reports/g421_cal_trk_final_full/"
find "$BUNDLE" -name '*.json' -exec sed -i -E 's#"/[^"]*/([^"/]+)"#"\1"#g' {} +
if grep -rq '"/home/\|"/Users/\|"[A-Z]:\\\\' "$BUNDLE"; then echo "absolute paths remain in $BUNDLE" >&2; exit 1; fi

if [ -n "${RYM_PUBLIC_MEDIA:-}" ]; then
  MEDIA="$DEST/visitors_monitoring/deploy/media"
  mkdir -p "$MEDIA"
  find "$RYM_PUBLIC_MEDIA" -maxdepth 1 -type f \( -name '*.mp4' -o -name '*.jpg' \) -exec cp {} "$MEDIA/" \;
  echo "public media: $(ls "$MEDIA" | wc -l) files ($(du -sh "$MEDIA" | cut -f1))"
fi
echo "upload folder ready: $DEST ($(du -sh "$DEST" | cut -f1))"
