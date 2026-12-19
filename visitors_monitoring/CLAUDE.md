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

## Event compatibility (critical)

- Otabek's JSONL format (`unoccupied_tables/handoff/INTEGRATION_CONTRACT.md`) is fixed. Do not ask him to change it.
- Preserve producer `event_id`, `run_id`, `camera_id`, `table_id`, `incident_id`, `ts_ms` and optional fields exactly. Never regenerate IDs.
- The adapter adds only `schema_version` and `source`.
- Never apply a second cleaning delay to a received `cleaning_opened`. Our 30 000 ms setting differs from his sample's 60 000 ms, and his timer wins.
- `ts_ms` is integer run-timeline milliseconds and is independent of playback speed. The deduplication key is `(run_id, event_id)`.
- Model labels map `occupied`→`occupied`, `unoccupied_clean`→`clear` and `unoccupied_dirty`→`dirty`. Unknown labels raise an error; they never default to clear.
- A cashier visit is not a purchase, and a lost track is not a walkout.

## Current stage

Stage 1 (engineering foundation) is written but not run. Next is Stage 2: the PostgreSQL schema and backend. Do not start a later stage unless asked.
