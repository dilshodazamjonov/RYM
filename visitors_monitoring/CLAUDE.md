# CLAUDE.md: visitors_monitoring

Persistent instructions for development sessions. For project details, see README.md and docs/event_contracts.md.

## Workspace boundaries

- Write only inside `visitors_monitoring/`.
- `unoccupied_tables/` belongs to Otabek and is **read-only**. Read his contract, samples and code to integrate; never edit, copy his state machine or import his `delever_vision` package.
- Never modify root files: `pyproject.toml`, `uv.lock`, `.python-version`, `.gitignore`, `README.md`, `tasks.md`, `sources.md`, `src/` or `.venv/`. Do not create a root uv workspace.
- Preserve existing user and teammate changes. Read a file before editing it.

## Execution rules

- Run no shell commands, Python, tests, linters, installs, `uv sync`/`uv lock`, Docker, migrations or model inference without explicit authorization in the current session.
- Download nothing automatically: datasets, videos, weights or packages. Ask the user for the exact file and say where to place it.
- Perform no Git operations unless explicitly asked.
- Never claim that tests pass, that dependencies are compatible or that performance was measured unless it was actually run. Say "written, not run" when that is the case.
- Never invent camera geometry, resolution, FPS, entrance lines or cashier zones.

## Team

- **Dilshod (this folder):** visitor CV pipeline, tracking, backend, PostgreSQL, ingestion, analytics, incidents, frontend, model integration, deployment.
- **Otabek:** table dataset, training (Colab L4), table detection, table state machine, cleaning events, evaluation, handoff.

## Stack

Python 3.12.14 with uv (project-local `.venv`). FastAPI, Pydantic v2, pydantic-settings, PostgreSQL, SQLAlchemy 2, Alembic, psycopg 3, WebSockets. PyTorch, Ultralytics YOLO, ByteTrack, OpenCV, NumPy. Polars. Frontend: React, TypeScript, Vite, Tailwind, shadcn/ui, Motion, ECharts. Quality: pytest, Ruff, mypy (strict). Docker only in Stage 9. No Redis, Kafka, microservices or DI frameworks.

## Architecture conventions

- Modular monolith with a separately runnable inference worker. Inference runs outside the FastAPI event loop.
- `domain/` imports only Pydantic and `core.errors`; no FastAPI, SQLAlchemy, OpenCV, torch or NumPy.
- External formats enter through `integrations/` adapters. ORM models stay separate from API schemas, and API handlers stay thin.
- Importing a module must not touch the GPU, a database, model weights or the filesystem, or create directories.
- Paths resolve against `Settings.project_root`, never the working directory. Do not modify `sys.path`.
- Prefer composition, small functions and explicit types. Avoid global mutable state and speculative abstractions.

## Backend conventions (Stage 2)

- Layers: `domain` (pure) → `application` (services, one `async with session.begin()` transaction per public method) → `infrastructure/database` (SQL) and `api` (thin handlers). See `docs/backend.md`.
- Repositories never commit; services never raise HTTP errors; handlers never touch SQL or ORM records.
- One `AsyncSession` per request or task; never share a session between concurrent tasks.
- Alembic is the only schema authority: change `models.py` and add a migration together; never `create_all`. `tests/unit/test_repository_statements.py` checks that migration and ORM names agree.
- Ingestion stores events exactly as validated and never derives cleaning events, applies thresholds or sends notifications. Duplicates are resolved by the `(run_id, event_id)` primary key with `ON CONFLICT DO NOTHING`; differing content is a conflict that rolls back the batch.
- Event order is `(ts_ms, event_id)` with `COLLATE "C"`; pagination is keyset-based. Never order or compute durations by `ingested_at`.
- Errors carry identifiers only; never put URLs, credentials, SQL or payloads in messages or logs.
- Async entry points use `core.async_runner.run_async` (psycopg needs a selector loop on Windows).
- PostgreSQL integration tests run only against `DELEVER_VISITORS_TEST_DATABASE_URL` (name must contain `test`); never point tests at the application database.

## Vision worker conventions (Stage 3)

- `vision/` never imports FastAPI, SQLAlchemy or the database, and the API never imports `vision/`. OpenCV, PyTorch and Ultralytics are imported only through `vision/optional_deps.py`, inside functions; NumPy/OpenCV/tensor objects never enter `domain/`.
- Weights must be an existing local `.pt` file; never pass URLs or bare model names to Ultralytics (it would download them). Look up the person class by name in `model.names`.
- `ts_ms` is run-timeline time from decoder PTS (or the documented index/FPS fallback) or a monotonic clock for live sources; never derive it from wall-clock processing time or playback speed, and never guess an FPS.
- Sample on the timestamp grid (`vision/sampling.py`); keep original `frame_index`. Downstream code uses `ts_ms` deltas, not `1 / target_fps`.
- Observation JSONL (`domain/frame_observations.py`) has one record per processed frame, including empty ones; outputs are published by atomic rename and never overwritten without `--overwrite`.
- Never log or report RTSP URLs except through `redact_source`. Do not claim inference accuracy or speed without a run's report.
- Container metadata (`reported_frame_count`, `reported_duration_ms`) is only compared with decoding (`metadata_check`); never use it to stop decoding, compute timestamps or size buffers.
- `raw_person_detections` are per-frame boxes, never visitor counts.

## MEVA footage (Stage 3.5)

- Primary visitor footage: MEVA (CC BY 4.0, Kitware Inc. and IARPA); credit it wherever frames are shown. See `docs/meva.md`.
- Camera `G421` (café): `cafe_calibration.avi` for development and calibration, `cafe_main.avi` reserved for evaluation and demo, each with its own run ID. Camera `G420` (`entrance.avi`) is a separate building entrance with its own configuration; never share identities or geometry between G420 and G421.
- Files may carry their original MEVA names; never rename, move or modify footage, weights or experiment outputs.
- Geometry (entrance lines, counter and queue polygons, zones) comes only from the user's review of extracted stills; never invent it.

## Event compatibility (critical)

- Otabek's JSONL format (`unoccupied_tables/handoff/INTEGRATION_CONTRACT.md`) is fixed. Do not ask him to change it.
- Preserve producer `event_id`, `run_id`, `camera_id`, `table_id`, `incident_id`, `ts_ms` and optional fields exactly. Never regenerate IDs.
- The adapter adds only `schema_version` and `source`.
- Never apply a second cleaning delay to a received `cleaning_opened`. Our 30 000 ms setting differs from his sample's 60 000 ms, and his timer wins.
- `ts_ms` is integer run-timeline milliseconds and is independent of playback speed. The deduplication key is `(run_id, event_id)`.
- Model labels map `occupied`→`occupied`, `unoccupied_clean`→`clear` and `unoccupied_dirty`→`dirty`. Unknown labels raise an error; they never default to clear.
- A cashier visit is not a purchase, and a lost track is not a walkout.

## Current stage

Stage 1 (engineering foundation) was run and tested manually. Stage 2 (PostgreSQL schema, Alembic, ingestion, query services, FastAPI) was validated on WSL 2026-12-19: 586 tests passed (17 against PostgreSQL 18), Ruff and mypy strict clean; Windows untested. Stage 3 (video sources, timestamps, sampling, YOLO person adapter, JSONL export, worker CLI; see docs/vision.md) passed its unit and synthetic tests on WSL. Stage 3.5 (MEVA preparation, metadata check, detection statistics, calibration `frames` command) was verified on WSL/CPU on 2026-12-19 (docs/stage_3_5_verification.md): partial pass, because the G421 calibration recording (16-50-00) is not on disk (the "(1)" file is a duplicate of the main recording). Next is Stage 4 (visitor tracking), which waits for that recording or the user's decision, and for geometry drawn from the stills. Do not start a later stage unless asked.
