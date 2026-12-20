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
ids. No raw recordings, model files or local paths are deployed; the only video is the approved,
derived excerpts listed under Video excerpts.

They travel with the upload, not with Git: `make-upload-dir.sh` copies the Docker allow-list plus a
bundle in `deploy/cafe-data/` (git-ignored); the entrypoint imports it when present. A deployment
built straight from GitHub has no bundle and opens the synthetic sample instead.

## Video excerpts

The product page and the Floor analytics Camera view play three derived, web-encoded excerpts
(H.264, muted, `+faststart`), served from the same container at `/local-media/<file>` with range
requests and a one-week cache. They live in `deploy/media/` (git-ignored) and travel with the
upload (`RYM_PUBLIC_MEDIA=<folder>` for `make-upload-dir.sh`); raw recordings never go there.

| File | Source | Use |
| --- | --- | --- |
| `rym_tables_g421_1650_180-198s.mp4` (+ `.jpg` poster) | table-pipeline render of MEVA G421 2018-03-07 16:50, 03:00–03:18; top status line cropped | landing: Table detection |
| `rym_movement_g421_D_206-224s.mp4` (+ `.jpg` poster) | RYM 6A box replay of run D, run 03:26–03:44 (entrance crossing at 03:30.7) | landing: Customer movement |
| `rym_cafe_G421_D_172-230s_boxes_web.mp4` | the same 6A box replay (SHA-256 2af3f548…a29), all 58 s / 1 740 frames, 1280×714 | Floor analytics Camera (offset 172 000 ms) |

Footage: MEVA dataset (Kitware Inc. and IARPA), CC BY 4.0; attribution and the list of changes
are on the product page.

## Public surface

No accounts (hackathon scope). `deploy/serve.py` allows reads plus the two writes the browser makes
(open a shared replay session; claim or complete a task, bodies up to 16 KiB). Run registration and
event ingestion answer 403. Static paths other than the build and the approved excerpts answer 404.

## Redeploy

```bash
npm install --prefix /tmp/railway-cli @railway/cli        # once
RYM_PUBLIC_MEDIA=/path/to/approved-media visitors_monitoring/deploy/make-upload-dir.sh /tmp/rym-upload
cd /tmp/rym-upload && /tmp/railway-cli/node_modules/.bin/railway link   # project rym-hackathon
/tmp/railway-cli/node_modules/.bin/railway up --service web --ci
```

Local check of the same image: `docker build -t rym-deploy /tmp/rym-upload`, then run it with a
`DATABASE_URL` pointing at a disposable PostgreSQL.

## Limitations

- No authentication: anyone with the URL can open sessions and claim or complete tasks.
- One replica; Railway Trial credit, then the Hobby plan, keeps it running.
- `railway.json` (config as code) is deprecated by Railway but honoured until 2027-01-01.
