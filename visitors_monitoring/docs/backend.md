# Backend (Stage 2): PostgreSQL and FastAPI

Status: validated on WSL 2026-12-19: 586 tests passed (17 against PostgreSQL 18), Ruff and mypy strict clean. Windows PowerShell commands are untested. See [Manual validation](#manual-validation).

The API is for **local development only**: no authentication, no WebSockets (later stages).

## Architecture

```text
src/delever_visitors/
├── core/            settings · logging · errors · async_runner (psycopg-safe event loop)
├── domain/          events (Stage 1) · runs · queries · event_batches        Pydantic only
├── integrations/    table_pipeline_jsonl (Stage 1 adapter for Otabek's JSONL)
├── application/     runs · event_ingestion · event_queries · table_import    transactions
├── infrastructure/
│   └── database/    models (ORM) · engine · event_mapping · repositories     SQLAlchemy
├── api/             app · dependencies · errors · schemas · cursors · routes/ FastAPI
└── cli/             import_table_events (internal JSONL importer)
migrations/          Alembic env.py, template, versions/
```

| Layer | Depends on | Rule |
| --- | --- | --- |
| `domain` | Pydantic, `core.errors` | No FastAPI, SQLAlchemy or drivers (checked by `tests/unit/test_layering.py`). |
| `application` | domain, infrastructure | One transaction per service method: `async with session.begin()`. Returns domain objects. |
| `infrastructure.database` | SQLAlchemy | Core statements against declarative tables; ORM records never leave this layer. |
| `api` | application | Thin handlers, separate request/response schemas, structured errors. |

* Importing any module opens no connection and loads no driver or GPU library; the engine is built in the FastAPI lifespan (or by the CLI/Alembic) and disposed on shutdown.
* Each HTTP request gets its own `AsyncSession` (dependency `get_session`); sessions are never shared between tasks. A response is produced only after the service committed.
* Alembic is the only schema authority. Nothing calls `create_all`.
* Windows: psycopg async needs a selector event loop. `python -m delever_visitors.api`, the CLI and Alembic use `core.async_runner.run_async`, which selects it.

## Database schema

```mermaid
erDiagram
    analysis_runs ||--o{ operational_events : "run_id"
    analysis_runs {
        varchar_256_C run_id PK
        varchar_16 mode "recorded | live"
        varchar_16 status "created | running | completed | failed | cancelled"
        timestamptz started_at_utc "nullable; UTC start of recording or session"
        bigint duration_ms "nullable; run-timeline length"
        jsonb metadata "object, default {}"
        timestamptz created_at "DB time"
        timestamptz updated_at "DB time"
    }
    operational_events {
        varchar_256_C run_id PK, FK
        varchar_256_C event_id PK
        varchar_16 schema_version
        varchar_256 camera_id
        varchar_64 type
        varchar_32 source
        bigint ts_ms ">= 0; run-timeline ms"
        float8 confidence "nullable; 0..1"
        varchar_256 track_id "nullable"
        varchar_256 table_id "nullable"
        varchar_256 incident_id "nullable"
        jsonb attributes "remaining event fields"
        timestamptz ingested_at "DB time"
    }
```

* Primary key `(run_id, event_id)` is the deduplication key. One run holds events from any number of cameras.
* `run_id` and `event_id` use `COLLATE "C"` (byte order), so ordering and pagination are identical on every PostgreSQL locale.
* Each event is stored once: common fields as columns, every other set field (`zone_id`, `state`, `prev_state`, `duration_ms`, `reason`, `snapshot_path`, `opportunity_count`, `selection_count`) in `attributes`. Unset optionals are not stored. Reading validates the merged row with the Stage 1 models, so reconstruction is lossless or fails loudly.
* CHECK constraints: `ts_ms >= 0`, `0 <= confidence <= 1`, `duration_ms >= 0`, valid `mode`/`status`, JSONB columns are objects.

| Index | Query it serves |
| --- | --- |
| `pk_operational_events (run_id, event_id)` | Deduplication, `ON CONFLICT`, lookups by id |
| `ix_operational_events_run_ts (run_id, ts_ms, event_id)` | Chronological replay, time ranges, keyset pages |
| `ix_operational_events_run_camera_ts` | One camera's timeline |
| `ix_operational_events_run_type_ts` | Event-type filters |
| `ix_operational_events_run_track_ts` (partial, `track_id IS NOT NULL`) | One visitor track |
| `ix_operational_events_run_table_ts` (partial) | One table |
| `ix_operational_events_run_incident_ts` (partial) | One cleaning incident |
| `ix_analysis_runs_created_at_run_id` | Newest-first run list |

### Time

| Value | Stored in | Meaning |
| --- | --- | --- |
| `ts_ms` | events | Recording-relative ms (recorded) or monotonic elapsed ms (live). Never scaled by playback speed. |
| `started_at_utc` | runs | UTC wall-clock start; event wall time = `started_at_utc + ts_ms`. |
| `duration_ms` (run) | runs | Run-timeline length; informational. |
| `duration_ms` (event) | `attributes` | Producer value, stored exactly (e.g. Otabek's 60 000 ms). Never recomputed. |
| `ingested_at`, `created_at`, `updated_at` | both | Database bookkeeping only; never used for operational durations. |

## Run lifecycle

```text
created -> running -> completed | failed | cancelled
created ------------> completed | failed | cancelled
```

Terminal runs cannot change; repeating current values is an idempotent no-op. Events can be ingested only while a run is `created` or `running`. Ingestion takes `FOR SHARE` on the run row and status updates take `FOR UPDATE`, so a run cannot be closed in the middle of a batch.

## Event ingestion

`EventIngestionService.ingest(run_id, events)`, one transaction per call:

1. Validate without the database: every event must carry `run_id` (else `event_run_mismatch`); repeated `event_id`s inside the batch must be equivalent (else `event_conflict`, scope `batch`). Rows are sorted by `event_id` so concurrent batches lock rows in the same order (no deadlocks).
2. Lock the run `FOR SHARE`; it must exist (`run_not_found`) and accept events (`run_not_writable`).
3. `INSERT ... ON CONFLICT (run_id, event_id) DO NOTHING RETURNING event_id`, in chunks of 500 rows inside the same transaction.
4. Read back every key that was not inserted and compare canonical content (contract JSON with unset optionals omitted; `ingested_at` excluded). Equal → duplicate. Different → `event_conflict` (scope `stored`) and the whole batch rolls back.

Result: `{"received": n, "inserted": i, "duplicates": n - i}`. Existing events are never overwritten. The primary key, not an application-side check, decides what is new: a concurrent insert of the same key waits for the other transaction and then compares against its committed row.

Ingestion only writes rows. It sends no notifications, applies no cleaning threshold, does not reproduce Otabek's state machine and derives no cleaning events. `cleaning_opened.duration_ms` stays exactly as produced.

**Otabek's JSONL** is imported only internally (no HTTP endpoint reads server paths):

```bash
uv run python -m delever_visitors.cli.import_table_events ../unoccupied_tables/handoff/sample_table_events.jsonl --run-id demo1 --create-run
# {"run_id": "demo1", "received": 11, "inserted": 11, "duplicates": 0}   (expected; second run: inserted 0, duplicates 11)
```

## API

| Method | Path | Success | Errors |
| --- | --- | --- | --- |
| GET | `/health` | 200 `{"status":"ok","version":"0.1.0"}` | — |
| GET | `/ready` | 200 `{"status":"ready","database":"ok"}` | 503 `not_configured` / `unreachable` |
| POST | `/api/v1/runs` | 201 run | 409 `run_already_exists`, 422 |
| GET | `/api/v1/runs` | 200 `{items, next_cursor}` | 422 |
| GET | `/api/v1/runs/{run_id}` | 200 run | 404 `run_not_found` |
| PATCH | `/api/v1/runs/{run_id}` | 200 run | 404, 409 `invalid_run_transition`, 422 |
| POST | `/api/v1/runs/{run_id}/events` | 200 `{run_id, received, inserted, duplicates}` | 404, 409 `event_conflict` / `run_not_writable`, 422 `event_run_mismatch` |
| GET | `/api/v1/runs/{run_id}/events` | 200 `{items, next_cursor?}` | 404, 422 `invalid_query` / `invalid_cursor` |

Every endpoint that needs the database answers 503 `database_not_configured` without `DATABASE_URL` and 503 `database_unavailable` when PostgreSQL is unreachable. Errors share one shape and never contain SQL, credentials or tracebacks:

```json
{"error": {"code": "event_conflict", "message": "1 event_id(s) in run 'demo1' conflict with stored events (same event_id, different content): t_T04_2000_41eb2f74ca", "details": {"scope": "stored", "event_ids": ["t_T04_2000_41eb2f74ca"]}}}
```

OpenAPI: `http://127.0.0.1:8000/docs`.

**Create a run**

```http
POST /api/v1/runs
{"run_id": "demo1", "mode": "recorded", "started_at_utc": "2026-12-19T09:00:00Z", "metadata": {"source": "sample.mp4"}}
```

**Update the lifecycle** (`status`, `started_at_utc`, `duration_ms`; omit fields to keep them, `null` is rejected)

```http
PATCH /api/v1/runs/demo1
{"status": "completed", "duration_ms": 120000}
```

**Ingest events** (1–1000 events in the Stage 1 contract format; each must carry the path's `run_id`)

```http
POST /api/v1/runs/demo1/events
{"events": [{"event_id": "c_T04_76000_d9e4a33635", "run_id": "demo1", "camera_id": "hall", "ts_ms": 76000,
             "type": "cleaning_opened", "source": "table_pipeline", "table_id": "T04",
             "incident_id": "inc_T04_76000_d086020f", "duration_ms": 60000, "confidence": 1.0}]}
```

### Retrieval, filtering and pagination

`GET /api/v1/runs/{run_id}/events` query parameters (all optional, combined with AND):

| Parameter | Meaning |
| --- | --- |
| `camera_id`, `table_id`, `track_id`, `incident_id` | Exact match |
| `type` | Repeatable: `?type=cleaning_opened&type=cleaning_resolved` |
| `from_ts_ms`, `to_ts_ms` | Inclusive run-timeline bounds. `to_ts_ms` is the playback position: "everything up to the playhead". |
| `limit` | 1–1000, default 200 |
| `cursor` | `next_cursor` from the previous page |

* Order: `ts_ms`, then `event_id` (byte order). Deterministic and independent of insertion order; events sharing a timestamp keep a fixed order.
* Keyset pagination continues strictly after the last `(ts_ms, event_id)` of the previous page, so equal timestamps are never skipped or repeated. An event ingested later with a position before the cursor is not returned to that client's next pages.
* Items use the event contract JSON; unset optional fields are omitted, and `next_cursor` is omitted on the last page.
* Runs (`GET /api/v1/runs`): newest first by `(created_at, run_id)`, `limit` 1–200 (default 50), `cursor`, optional `status` and `mode` filters; `next_cursor` is `null` on the last page.
* Cursors are opaque base64url JSON (`ev1.` / `run1.` prefixes); malformed cursors return 422 `invalid_cursor`.

## Configuration

| Variable (`DELEVER_VISITORS_…`) | Default | Notes |
| --- | --- | --- |
| `DATABASE_URL` | unset | `postgresql://` or `postgresql+psycopg://`; secret, never logged |
| `DATABASE_POOL_SIZE`, `DATABASE_MAX_OVERFLOW` | `5`, `5` | per process |
| `DATABASE_CONNECT_TIMEOUT_S` | `5` | libpq timeout; `/ready` waits at most this + 1 s |
| `API_HOST`, `API_PORT`, `CORS_ALLOWED_ORIGINS` | `127.0.0.1`, `8000`, `["http://localhost:5173"]` | Stage 1 settings |
| `TEST_DATABASE_URL` | unset | integration tests only; shell environment, not `.env` |

## Migrations

```bash
uv run alembic upgrade head            # apply
uv run alembic downgrade base          # drop both tables (destructive)
uv run alembic upgrade head --sql      # print SQL without a database
uv run alembic revision --autogenerate -m "describe change"   # later stages; review the output
```

`migrations/env.py` reads `DELEVER_VISITORS_DATABASE_URL` from the environment or `.env`; tests pass their URL through `Config.attributes["database_url"]`. `alembic.ini` contains no URL.

## Tests

| Suite | Path | Needs |
| --- | --- | --- |
| Unit | `tests/unit/` | nothing (one probe test connects to closed port 127.0.0.1:1 and expects failure) |
| API | `tests/api/` | nothing: services replaced by in-memory fakes through `app.dependency_overrides` |
| PostgreSQL | `tests/integration/` (marker `integration`) | `DELEVER_VISITORS_TEST_DATABASE_URL` |

Integration tests are skipped without that variable. With it they **drop and recreate the schema and truncate tables**, so they refuse to run unless the database name contains `test` and differs from `DELEVER_VISITORS_DATABASE_URL`. They cover migrations, persistence, rollback, idempotent re-import, conflicts, concurrent ingestion, ordering, JSONB reconstruction and Otabek's sample. SQLite is not used as a substitute.

## Manual validation

All commands from `visitors_monitoring/`. Group A and B were run on WSL on 2026-12-19 (PostgreSQL 18).

**A. No PostgreSQL needed**

```bash
uv sync --extra backend          # installs sqlalchemy[asyncio] (greenlet) and httpx2
uv run pytest tests/unit tests/api
uv run pytest -m "not integration"
uv run ruff check .
uv run ruff format --check .
uv run mypy
uv run alembic upgrade head --sql > /tmp/stage2_schema.sql   # offline SQL, no database
uv run python -m delever_visitors.api                         # then: curl http://127.0.0.1:8000/health  (and /ready -> 503)
```

**B. Dedicated PostgreSQL test database**

```bash
createdb delever_visitors_test     # or: psql -c "CREATE DATABASE delever_visitors_test"
export DELEVER_VISITORS_TEST_DATABASE_URL=postgresql+psycopg://delever:change-me@localhost:5432/delever_visitors_test
uv run pytest -m integration -v
```

Windows PowerShell equivalents are in the [README](../README.md#setup).
