# RYM public deployment: production React build served by the FastAPI backend.
# Build context: repository root. See visitors_monitoring/deploy/README.md.

# --- Frontend: static production build -----------------------------------
FROM node:22-slim AS web
WORKDIR /web
COPY visitors_monitoring/frontend/package.json visitors_monitoring/frontend/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY visitors_monitoring/frontend/index.html visitors_monitoring/frontend/vite.config.ts \
     visitors_monitoring/frontend/vite-local-media.ts visitors_monitoring/frontend/components.json \
     visitors_monitoring/frontend/tsconfig.json visitors_monitoring/frontend/tsconfig.app.json \
     visitors_monitoring/frontend/tsconfig.node.json ./
COPY visitors_monitoring/frontend/public ./public
COPY visitors_monitoring/frontend/src ./src
# Same-origin API (/api/v1/...); typechecking runs in the project's own checks.
ENV VITE_API_BASE=""
RUN npx vite build

# --- Backend: FastAPI + Alembic, no vision packages -------------------------
FROM python:3.12-slim AS app
COPY --from=ghcr.io/astral-sh/uv:0.12.11 /uv /usr/local/bin/uv
ENV UV_LINK_MODE=copy UV_COMPILE_BYTECODE=1 UV_PYTHON_DOWNLOADS=never UV_PYTHON=/usr/local/bin/python3 \
    PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
WORKDIR /app/visitors_monitoring
COPY visitors_monitoring/pyproject.toml visitors_monitoring/uv.lock visitors_monitoring/README.md ./
RUN uv sync --frozen --no-dev --extra backend --no-install-project
COPY visitors_monitoring/src ./src
RUN uv sync --frozen --no-dev --extra backend
COPY visitors_monitoring/alembic.ini ./
COPY visitors_monitoring/migrations ./migrations
COPY visitors_monitoring/config ./config
COPY visitors_monitoring/deploy ./deploy
# Git-shipped seed data only: the scripted dining-hall run and the synthetic café sample.
COPY visitors_monitoring/frontend/fixtures/syn_cafe_sample ./frontend/fixtures/syn_cafe_sample
COPY unoccupied_tables/handoff/sample_table_events.jsonl /app/unoccupied_tables/handoff/
COPY unoccupied_tables/configs/sample_camera_hall.json /app/unoccupied_tables/configs/
COPY --from=web /web/dist ./frontend/dist

RUN useradd --system --uid 10001 --home-dir /nonexistent rym
USER rym
ENV PATH=/app/visitors_monitoring/.venv/bin:$PATH \
    DELEVER_VISITORS_APP_ENV=production \
    DELEVER_VISITORS_ENABLE_STAGE_5B2=true \
    DELEVER_VISITORS_ENABLE_CAMERA_VERIFICATION=false \
    PORT=8080
EXPOSE 8080
HEALTHCHECK --interval=30s --timeout=5s --start-period=60s \
  CMD python -c "import os,urllib.request;urllib.request.urlopen(f'http://127.0.0.1:{os.environ[\"PORT\"]}/ready',timeout=4)"
CMD ["sh", "deploy/entrypoint.sh"]
