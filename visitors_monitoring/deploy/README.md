# RYM public deployment (hackathon)

Live: https://web-production-bcdad059.up.railway.app (Railway project `rym-hackathon`, services `web` and `Postgres`).

## Architecture

One container (`Dockerfile` at the repository root) serves everything on one HTTPS origin:

- the production React build (`npx vite build`, same-origin API, hash routes such as `/#/staff`);
- the unchanged FastAPI backend (`deploy/serve.py` wraps `create_app`), `/health` and `/ready`;
- PostgreSQL is Railway's managed database on the private network (no public TCP endpoint).

Container start (`deploy/entrypoint.sh`): `alembic upgrade head`, then `deploy/seed.py` (idempotent: a
run is imported only when incomplete, so sessions and staff actions are never touched), then uvicorn
on `$PORT`. Railway checks `/ready` before switching traffic (`railway.json`).

Settings: `DELEVER_VISITORS_DATABASE_URL=${{Postgres.DATABASE_URL}}` on the `web` service (set by
reference, no secret in Git). The image sets `ENABLE_STAGE_5B2=true` and camera verification off (MVP).

## Data

| Run | Source | Used by |
| --- | --- | --- |
| `demo1` | Git: `unoccupied_tables/handoff/sample_table_events.jsonl` (scripted) | Staff "Start shift replay", cleaning workflow |
| `syn_cafe_sample` | Git: synthetic fixture, labelled as such | fallback home when no café data is loaded |
| `s4c_main_D_botsort_R` | derived café exports (not in Git) | Manager overview, heatmap, café replay |
| `ve3_g421_cal_final_full` | derived café exports (not in Git) | café run selection |
| `ve3_g420_entr_final_0_60` | derived café exports (not in Git) | entrance view |

The derived café analytics are anonymous records produced from the MEVA recordings: events, visitor
sessions, line crossings, zone stays, queue samples and one-second position bins with numeric track
ids. No images, video, model files or local paths are deployed; recordings stay on the workstation,
so the UI shows footage as unavailable and uses the floor plan and the heatmap.

They travel with the upload, not with Git: `make-upload-dir.sh` copies the Docker allow-list plus a
bundle in `deploy/cafe-data/` (git-ignored); the entrypoint imports it when present. A deployment
built straight from GitHub has no bundle and opens the synthetic sample instead.

## Public surface

No accounts (hackathon scope). `deploy/serve.py` allows reads plus the two writes the browser makes
(open a shared replay session; claim or complete a task, bodies up to 16 KiB). Run registration and
event ingestion answer 403. Static paths other than the build answer 404 (including `/local-media/`).

## Redeploy

```bash
npm install --prefix /tmp/railway-cli @railway/cli        # once
visitors_monitoring/deploy/make-upload-dir.sh /tmp/rym-upload
cd /tmp/rym-upload && /tmp/railway-cli/node_modules/.bin/railway link   # project rym-hackathon
/tmp/railway-cli/node_modules/.bin/railway up --service web --ci
```

Local check of the same image: `docker build -t rym-deploy /tmp/rym-upload`, then run it with a
`DATABASE_URL` pointing at a disposable PostgreSQL.

## Limitations

- No authentication: anyone with the URL can open sessions and claim or complete tasks.
- One replica; Railway Trial credit, then the Hobby plan, keeps it running.
- `railway.json` (config as code) is deprecated by Railway but honoured until 2027-01-01.
