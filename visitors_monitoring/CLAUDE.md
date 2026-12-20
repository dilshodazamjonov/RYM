# CLAUDE.md: visitors_monitoring

Persistent instructions for development sessions. For project details, see README.md and docs/event_contracts.md.

## Workspace boundaries

- Write only inside `visitors_monitoring/`.
- `unoccupied_tables/` belongs to Otabek and is **read-only**. Read his contract, samples and code to integrate; never edit, copy his state machine or import his `delever_vision` package.
- Never modify root files: `pyproject.toml`, `uv.lock`, `.python-version`, `.gitignore`, `README.md`, `tasks.md`, `sources.md`, `src/` or `.venv/`. Do not create a root uv workspace.
- Preserve existing user and teammate changes. Read a file before editing it.

## Execution rules

- Permanent workflow (since 2026-12-19): in every stage, run the project's commands yourself without asking for routine confirmation. That covers Ruff, format checks, mypy, pytest, `uv` dependency installs for this project, inference and tracking experiments on local inputs, and inspecting the videos, images and reports they produce. Diagnose and fix defects, rerun failed checks until they pass or a genuine blocker remains, and update docs with measured results. Do not end a stage by handing the user commands to run when you can run them.
- PostgreSQL integration tests use an isolated, temporary test database (for example a throwaway container from an existing local image). Remove only the resources you created; never touch a production database or unrelated containers.
- Download no datasets, videos or model weights without explicit permission. Ask the user for the exact file and say where to place it.
- No Git commits, pushes or destructive Git operations unless explicitly asked.
- Preserve recordings, weights and earlier experiment outputs; give every new experiment a fresh run ID.
- Never weaken tests, suppress errors or change expected results just to make checks pass.
- Never claim that tests pass, that dependencies are compatible or that performance was measured unless it was actually run; report skipped and failed checks explicitly.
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

## Tracking conventions (Stage 4A)

- Tracking lives in `vision/tracking/` (see docs/tracking.md). ByteTrack is Ultralytics' `BYTETracker` behind a thin adapter; never reimplement Kalman filtering, assignment or a tracker, and never add face, appearance, biometric or cross-camera identity.
- One tracker instance per run and camera; no global tracking state. Track IDs are `<camera_id>-<n>`, unique within `(run_id, camera_id)` and never reused; they are tracker identities, never visitor counts.
- Lifecycle timing is in video milliseconds (`lost_track_ms`); ByteTrack's frame buffer is disabled. Every processed frame, including empty ones, goes to the tracker in timeline order.
- Observed positions are the detector's boxes; predicted positions of lost tracks are marked `position_source: "predicted"`, have no confidence and never count as observations. Low-confidence detections may only extend tracked tracks.
- `track-replay` must never rerun YOLO; `track` reuses `run_detection` and keeps the detection outputs. No IDF1/HOTA/MOTA or identity-switch claims without ground truth.
- Defaults (selected on the G421 calibration recording, docs/stage_4a_verification.md): detector conf 0.10, `track` imgsz 960 on every device, high/new 0.30, low 0.10, match 0.80, `lost_track_ms` 3000, 10 FPS. Change them only with a new calibration comparison.
- The adapter depends on Ultralytics internals; `ultralytics` is bounded to `>=8.4.248,<8.5`. Widening it requires rerunning `pytest -m vision`.
- Every tracking output must reconcile with `outputs/comparisons/stage_4a_tracking/scripts/verify_tracking.py`. Measured limits: fragmentation (same person, new ID) is common, crowded crossings can switch IDs, and `bottom_center` jumps when the detector alternates between partial and full boxes.

## Event compatibility (critical)

- Otabek's JSONL format is contract 1.1 (Stage 8B, user-authorised; `unoccupied_tables/handoff/INTEGRATION_CONTRACT.md`, `docs/table_contract.md`). Only `cleaning_resolved` with reason `sustained_clear_verified` is camera-verified clearance; any other reason is `unconfirmed`. `cleaning_dismissed`, or a legacy `cleaning_resolved` with reason `dirty_disabled_by_system`, is never a cleaning. `review_needed` ends the incident. Change the contract only together with Otabek and keep older files importable.
- Stage 8B.1 (MVP): an employee's "Mark as cleaned" closes the task (`completed`); camera events after it never reopen or overwrite it, and a re-raised alert for the same visit (no occupancy since the completion) is a `repeat_alert`, not a task. Camera verification after a completion (Stage 7/8B) stays behind `enable_camera_verification` (off by default); its tests switch it on explicitly. Raw camera events are never changed.
- Stage 8B.2 cleaning demo (`frontend/src/demo`, `views/staff/`): always the scripted `demo1` / `hall` run through the real API in a fresh shared session; it pauses at presenter cues but never presses a button, never puts scripted tasks over real footage, and its completed drawing (dishes cleared) changes the illustration only, never camera data.
- Preserve producer `event_id`, `run_id`, `camera_id`, `table_id`, `incident_id`, `ts_ms` and optional fields exactly. Never regenerate IDs.
- The adapter adds only `schema_version` and `source`. The importer may set `producer_camera_id`, and only for an explicit `--camera-alias` (e.g. `cam_g421=G421`). It never rewrites ids. Table events joining a run that holds media must carry the producer's run manifest for the same recording.
- Never apply a second cleaning delay to a received `cleaning_opened`. Our 30 000 ms setting differs from his sample's 60 000 ms, and his timer wins.
- `ts_ms` is integer run-timeline milliseconds and is independent of playback speed. The deduplication key is `(run_id, event_id)`.
- Model labels map `occupied`→`occupied`, `unoccupied_clean`→`clear` and `unoccupied_dirty`→`dirty`. Unknown labels raise an error; they never default to clear.
- A cashier visit is not a purchase, and a lost track is not a walkout.

## Current stage

Stage 1 (engineering foundation) was run and tested manually. Stage 2 (PostgreSQL schema, Alembic, ingestion, query services, FastAPI) was validated on WSL 2026-12-19: 586 tests passed (17 against PostgreSQL 18), Ruff and mypy strict clean; Windows untested. Stage 3 (video sources, timestamps, sampling, YOLO person adapter, JSONL export, worker CLI; see docs/vision.md) passed its unit and synthetic tests on WSL. Stage 3.5 (MEVA preparation, metadata check, detection statistics, calibration `frames` command) was verified on WSL/CPU on 2026-12-19 (docs/stage_3_5_verification.md): pass for the WSL/CPU scope, including the calibration recording (stored under its MEVA name 16-50-00), Experiments A–C and a conf/imgsz comparison on calibration only (recommendation for tracking: imgsz 960, detector conf 0.10, tracker 0.30/0.10; CLI defaults unchanged). PostgreSQL integration tests and the RTX 4060 path were not run. Stage 4A (anonymous multi-object tracking: `vision/tracking/`, `domain/tracks.py`, CLI `track` / `track-replay`, docs/tracking.md) was verified on WSL/CPU on 2026-12-19 (docs/stage_4a_verification.md): pass, with 1015 unit/API, 35 vision and 17 PostgreSQL tests, reconciled replays and direct runs, and a 24-run calibration matrix that selected the defaults; CUDA untested. Stage 4B (geometry, visitor counting, queues, business events) needs the user's geometry from the calibration grid stills; it must count filtered bottom-centre line crossings, never unique track IDs. Stage 4C (docs/stage_4c_verification.md, 2026-12-19) froze pipeline D (BoT-SORT without Re-ID/GMC via `experiments tracker-replay` + `experimental/G421.R_recommended.json`) on calibration and evaluated it once on the held-out `cafe_main` against a frozen manual reference (`outputs/stage_4c/main_reference/`): 2/2 entries, 1 false and 1 missed exit, 5/8 queue-to-counter transitions; queue length, waiting time and visit metrics are not supported. `cafe_main` has now been seen: never tune on it. Do not start a later stage unless asked.
