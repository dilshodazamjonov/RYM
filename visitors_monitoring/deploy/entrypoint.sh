#!/bin/sh
# Container start: migrate, load the Git-shipped runs (idempotent), then serve.
set -eu
cd "$(dirname "$0")/.."

# Railway, Render and most hosts inject DATABASE_URL; the app reads its own prefix.
: "${DELEVER_VISITORS_DATABASE_URL:=${DATABASE_URL:-}}"
if [ -z "$DELEVER_VISITORS_DATABASE_URL" ]; then
  echo "entrypoint: DATABASE_URL is not set" >&2
  exit 1
fi
export DELEVER_VISITORS_DATABASE_URL

python -m alembic upgrade head
python deploy/seed.py public
# Derived café analytics: present only when the operator uploads them with the
# deployment (deploy/cafe-data/ is git-ignored). Without them the app opens the
# labelled synthetic café sample instead.
if [ -d deploy/cafe-data ]; then
  python deploy/seed.py cafe --exports deploy/cafe-data
fi

exec uvicorn deploy.serve:app --host 0.0.0.0 --port "${PORT:-8080}" \
  --loop asyncio --proxy-headers --forwarded-allow-ips '*' --no-server-header
