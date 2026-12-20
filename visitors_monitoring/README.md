# Delever Vision · Visitors Monitoring (Dilshod)

**An independent Python project for Delever Vision's visitor intelligence, the shared event contracts and, in later stages, the backend, PostgreSQL store, analytics and frontend.**

> **Status — Stage 2 of 9 (PostgreSQL and backend).** Stage 1 (configuration, logging, event and observation contracts, table-event adapter) was run and tested manually. Stage 2 adds the PostgreSQL schema, Alembic migration, event ingestion, query services and the FastAPI app; it was validated on WSL 2026-12-19: 586 tests passed (17 against PostgreSQL 18), Ruff and mypy strict clean. Windows has not been tested yet.
>
> **Stage 3 (video processing and person-detection worker)** ran on WSL: 773 unit/API tests and 3 synthetic vision tests passed (real-input tests skipped). **Stage 3.5** (MEVA footage, metadata consistency check, detection statistics, calibration `frames` command) was verified on WSL/CPU with real MEVA footage: [docs/stage_3_5_verification.md](docs/stage_3_5_verification.md) (pass on WSL/CPU, including Experiment A on the calibration recording and a confidence/image-size comparison).
>
> **Stage 4A (anonymous multi-object person tracking: ByteTrack adapter, `track` and `track-replay` commands)** was verified on WSL/CPU on 2026-12-19: pass ([docs/stage_4a_verification.md](docs/stage_4a_verification.md)). Ruff, format and mypy strict clean; 1015 unit/API, 35 vision (real MEVA input) and 17 PostgreSQL tests passed. Replays, direct runs and a 24-run calibration matrix were reconciled, and the tracking defaults (imgsz 960, match 0.80, 3000 ms) were selected from it. A 5-minute recording tracks in about 7 min on CPU with annotation. Track IDs are not visitors: fragmentation is common ([docs/tracking.md](docs/tracking.md)). Visitor counting, geometry, queues, analytics and the frontend do not exist yet.

[Backend (Stage 2)](docs/backend.md) · [Vision worker (Stage 3)](docs/vision.md) · [Tracking (Stage 4A)](docs/tracking.md) · [Stage 4A verification](docs/stage_4a_verification.md) · [MEVA footage](docs/meva.md) · [Event contracts](docs/event_contracts.md) · [Project plan](../README.md) · [Team checklist](../tasks.md) · [Data sources](../sources.md)

## Run the RYM demo (Stage 6)

From a clean clone (Docker, uv and Node.js 20+ required):

```bash
cd visitors_monitoring
uv sync --frozen --extra backend
cd frontend
npm ci
scripts/stage6-stack.sh up        # http://127.0.0.1:5175/ once it prints READY (sample mode)
```

Sample mode uses only tracked inputs: Otabek's table sample and a labelled **synthetic** café fixture. The four-run local presentation (`RYM_STACK_MODE=presentation`, with local exports and recordings), stack isolation and recovery are described in [frontend/README.md](frontend/README.md).

## Integration with Otabek (`unoccupied_tables/`)

- Contract: [`../unoccupied_tables/handoff/INTEGRATION_CONTRACT.md`](../unoccupied_tables/handoff/INTEGRATION_CONTRACT.md)
- Sample camera config: [`../unoccupied_tables/configs/sample_camera_hall.json`](../unoccupied_tables/configs/sample_camera_hall.json)
- Sample JSONL table and cleaning events: [`../unoccupied_tables/handoff/sample_table_events.jsonl`](../unoccupied_tables/handoff/sample_table_events.jsonl)

Otabek's folder is read-only from this project. We consume his output through an adapter and never import or modify his code.

## Responsibilities

| Owner | Scope |
| --- | --- |
| Dilshod (this folder) | Visitor detection and tracking, entrance and exit counting, cashier-zone visits, trajectories, heatmaps, backend, PostgreSQL, event ingestion, analytics, incident management, frontend, model integration and deployment |
| Otabek (`unoccupied_tables/`) | Table dataset, Colab L4 training, table detection and classification, table state machine, cleaning events, model evaluation and handoff |

## Architecture

A modular monolith with a separately runnable inference worker.

```mermaid
flowchart LR
    CAM["Recorded footage / webcam / RTSP"] --> VW["Person-detection worker<br/>Stage 3"]
    VW -->|observation JSONL| TR["Tracking, crossings, zones<br/>Stage 4, planned"]
    TR -->|visitor events| EC["Shared event contracts<br/>Stage 1"]
    TP["Otabek's table pipeline<br/>external"] -->|JSONL| AD["Table event adapter<br/>Stage 1"]
    AD --> EC
    AD -->|internal importer| BE
    EC --> BE["FastAPI backend<br/>Stage 2"]
    BE <--> DB[("PostgreSQL<br/>Stage 2")]
    DB --> AN["Analytics<br/>planned"]
    AN --> BE
    BE --> FE["React frontend<br/>planned"]
    classDef done fill:#dff3e4,stroke:#2f7a3b
    classDef planned stroke-dasharray: 4 3
    class EC,AD,BE,DB,VW done
    class TR,AN,FE planned
```

Stage 2 details (layers, schema, ingestion, API, pagination, migrations, tests): [docs/backend.md](docs/backend.md). Stage 3 details (sources, timestamps, sampling, detector, JSONL contract, CLI, validation): [docs/vision.md](docs/vision.md).

**Dependency boundaries**

- `domain/` depends only on Pydantic and `core.errors`. It never imports FastAPI, SQLAlchemy, OpenCV, PyTorch, Ultralytics or NumPy.
- `integrations/` translates external formats into domain models. It never imports external implementations.
- `core/` holds settings, logging and errors. Importing any module never touches the GPU, a database, model weights or the filesystem.
- `application/` owns business operations and transaction boundaries; `infrastructure/database/` owns SQL; `api/` handlers stay thin. ORM records, domain models and API schemas are separate classes.
- `vision/` is the separately runnable inference worker (`python -m delever_visitors.vision`). It never touches FastAPI or PostgreSQL, imports OpenCV/PyTorch/Ultralytics lazily, and the API never imports it.

## Directory structure

```text
visitors_monitoring/
├── src/delever_visitors/
│   ├── core/            settings.py · logging_config.py · errors.py · async_runner.py
│   ├── domain/          events.py · observations.py · tables.py · identifiers.py · primitives.py
│   │                    runs.py · queries.py · event_batches.py              (Stage 2)
│   │                    frame_observations.py                                 (Stage 3)
│   ├── integrations/    table_pipeline_jsonl.py   (Otabek's JSONL → internal events)
│   ├── vision/          worker.py · pipeline.py · sampling.py · timestamps.py · frames.py
│   │                    sources/ · detection/ · export/                       (Stage 3)
│   ├── application/     runs.py · event_ingestion.py · event_queries.py · table_import.py
│   ├── infrastructure/database/   models.py · engine.py · event_mapping.py · repositories.py
│   ├── api/             app.py · __main__.py · dependencies.py · errors.py · schemas.py · cursors.py · routes/
│   └── cli/             import_table_events.py   (internal JSONL importer)
├── migrations/          env.py · script.py.mako · versions/ (initial schema)
├── alembic.ini
├── tests/
│   ├── unit/            Stage 1 suites + runs, queries, batches, mapping, SQL, cursors, layering
│   ├── api/             FastAPI tests with in-memory service fakes
│   ├── integration/     PostgreSQL tests (skipped without a test database)
│   ├── vision_integration/  OpenCV / real-footage tests (marker `vision`, skipped when unavailable)
│   └── fixtures/        small synthetic JSONL files
├── config/cameras/      per-camera calibration JSON (none yet)
├── data/                raw/visitors/{caviar,restaurant,demo} · raw/tables · processed · annotations · test   (git-ignored)
├── models/              visitors · tables                                             (git-ignored weights)
├── outputs/             observations · videos · snapshots · reports · logs            (git-ignored)
├── docs/                event_contracts.md · backend.md · vision.md
└── pyproject.toml · .python-version · .env.example · CLAUDE.md
```

Future locations, not created yet:

| Stage | Location |
| --- | --- |
| 4 | `src/delever_visitors/visitors/` (ByteTrack integration, crossings, zones, trajectories) |
| 5 | `src/delever_visitors/analytics/` (Polars aggregations), incident service |
| 6 | `frontend/` (React, TypeScript, Vite, Tailwind, shadcn/ui, Motion, ECharts) |
| 8 | `src/delever_visitors/integrations/` table-inference adapter for Otabek's trained model |
| 9 | `Dockerfile`, `compose.yaml` |

## Dependencies

| Group | Install | Contents |
| --- | --- | --- |
| Core | always | `pydantic`, `pydantic-settings` |
| `backend` | `--extra backend` | FastAPI, uvicorn[standard] (WebSockets), SQLAlchemy 2 `[asyncio]` (greenlet), Alembic, psycopg 3 |
| `vision` | `--extra vision` | torch, torchvision, Ultralytics, OpenCV, NumPy, `lap` (ByteTrack) |
| `analytics` | `--extra analytics` | Polars, NumPy |
| `dev` | default uv group | pytest, Ruff, mypy, httpx2 (FastAPI `TestClient`) |

From Stage 2 the test suite and mypy also import the backend packages, so develop with `uv sync --extra backend`. The core, backend and analytics groups install without GPU packages. Only lower bounds are declared; `uv lock` chooses the versions, and the resulting `uv.lock` is committed. Points to verify before they are relied on:

- **CUDA PyTorch.** PyPI serves CPU-only torch wheels on Windows. Before Stage 3, check the RTX 4060 driver and CUDA version, then add a PyTorch index for `torch` and `torchvision` under `[tool.uv.sources]`. No index is guessed here.
- **`lap`.** Ultralytics' ByteTrack needs `lap`. Declaring it stops Ultralytics from trying to install it at runtime.
- **Python range.** `requires-python = ">=3.12,<3.13"` keeps resolution on the confirmed version, 3.12.14.

## Configuration

`delever_visitors.core.settings.Settings` uses pydantic-settings with the `DELEVER_VISITORS_` prefix. Precedence is keyword arguments, then environment variables, then the dotenv file passed to `load_settings(env_file=default_env_file())`. Copy [`.env.example`](.env.example) to `.env`; the copy is git-ignored.

| Variable (`DELEVER_VISITORS_…`) | Default | Validation |
| --- | --- | --- |
| `APP_ENV` | `development` | `development` / `test` / `production` |
| `DEBUG` | `false` | bool |
| `LOG_LEVEL` | `INFO` | standard level, case-insensitive |
| `API_HOST`, `API_PORT` | `127.0.0.1`, `8000` | port 1–65535 |
| `DATABASE_URL` | unset | secret; `postgresql://` or `postgresql+psycopg://` (other drivers are rejected when the engine is built) |
| `DATABASE_POOL_SIZE`, `DATABASE_MAX_OVERFLOW` | `5`, `5` | 1–50, 0–50 |
| `DATABASE_CONNECT_TIMEOUT_S` | `5` | 1–60 seconds; also bounds `/ready` |
| `CORS_ALLOWED_ORIGINS` | `["http://localhost:5173"]` | JSON list; `http(s)://…` or `*` |
| `PROJECT_ROOT` | derived from the source tree | absolute; required for non-editable installs |
| `CAMERA_CONFIG_DIR`, `DATA_DIR`, `MODEL_DIR`, `OUTPUT_DIR` | `config/cameras`, `data`, `models`, `outputs` | relative paths resolve against `PROJECT_ROOT`, never the working directory |
| `INFERENCE_DEVICE` | `auto` | `auto`, `cpu`, `cuda`, `cuda:<n>`; an explicit GPU that is missing is an error |
| `PERSON_DETECTION_CONFIDENCE`, `TABLE_DETECTION_CONFIDENCE` | `0.30`, `0.25` | 0–1, finite (unvalidated starting points) |
| `PERSON_MODEL_PATH` | unset | local `.pt`; relative paths resolve against `PROJECT_ROOT` |
| `PERSON_DETECTION_IOU` | `0.45` | 0–1 |
| `INFERENCE_IMAGE_SIZE` | `640` | 32–2048, multiple of 32 |
| `INFERENCE_TARGET_FPS` | `10` | (0, 240]; video-time rate, independent of playback speed |
| `INFERENCE_HALF_PRECISION` | `false` | FP16, CUDA only |
| `CLEANING_ALERT_DELAY_MS` | `30000` | integer 1 000–3 600 000 |
| `PLAYBACK_SPEEDS`, `DEFAULT_PLAYBACK_SPEED` | `[1, 2, 5, 10]`, `1` | positive, finite, unique; default must be listed |

Settings never create directories. Camera calibration (entrance lines, cashier zones, table polygons) belongs in per-camera JSON under `config/cameras/`, not in global settings.

**Cleaning delay.** Our demo default is 30 000 ms. Otabek's sample config uses 60 000 ms, and his file is left unchanged. The table pipeline owns its timer, and a received `cleaning_opened` is never delayed a second time. See [event contracts](docs/event_contracts.md#cleaning-delay-discrepancy).

## Database decision: PostgreSQL

The plan in the root README names SQLite. For our application it is replaced by **PostgreSQL** with SQLAlchemy 2 (async), Alembic and psycopg 3. PostgreSQL supports concurrent writes from the worker and the API, `ON CONFLICT DO NOTHING` deduplication on `(run_id, event_id)`, and later cloud hosting. Otabek's contract mentions SQLite `INSERT OR IGNORE`; the deduplication semantics are the same, and we additionally reject a reused `event_id` whose content differs instead of silently ignoring it. Nothing changes for him. Schema and behaviour: [docs/backend.md](docs/backend.md).

## Events

Full rules: [docs/event_contracts.md](docs/event_contracts.md).

**Visitor event (internal format)**

```json
{"schema_version":"1.0","event_id":"v_P03_12000_0a1b2c3d4e","run_id":"demo1","camera_id":"door","ts_ms":12000,"source":"visitor_pipeline","confidence":0.91,"type":"entered","track_id":"P03","zone_id":"entrance_line"}
```

**Otabek's external format** (unchanged producer output)

```json
{"run_id":"demo1","event_id":"c_T04_76000_d9e4a33635","ts_ms":76000,"camera_id":"hall","type":"cleaning_opened","table_id":"T04","incident_id":"inc_T04_76000_d086020f","duration_ms":60000,"confidence":1.0,"reason":"dirty_threshold_exceeded","snapshot_path":"snapshots/demo1_hall_T04_dirty.jpg"}
```

**After normalisation by the adapter.** Every producer value is kept, and only `schema_version` and `source` are added:

```json
{"schema_version":"1.0","event_id":"c_T04_76000_d9e4a33635","run_id":"demo1","camera_id":"hall","ts_ms":76000,"source":"table_pipeline","confidence":1.0,"table_id":"T04","reason":"dirty_threshold_exceeded","snapshot_path":"snapshots/demo1_hall_T04_dirty.jpg","incident_id":"inc_T04_76000_d086020f","duration_ms":60000,"type":"cleaning_opened"}
```

**Timestamps.** `ts_ms` counts integer milliseconds from the start of the recording, or monotonic elapsed time for a live run. It is identical at every playback speed. UTC wall-clock time is derived from the run's start time, and ingestion time is a separate database column. The deduplication key is `(run_id, event_id)`.

## Model integration requirements

- **Visitors (Stage 3–4).** The pretrained YOLO person detector and ByteTrack produce `DetectionObservation` records: normalised `xyxy` boxes with a top-left origin, frame id, `ts_ms`, confidence, track id and model version. These feed crossing and zone logic.
- **Tables (Stage 8B).** The table pipeline (`unoccupied_tables/`) runs outside this project and hands over contract 1.1 files. These are the events JSONL, a run manifest naming the recording (SHA-256, frame count, fps, frame size, `ts_convention: frame_index`) and its camera configuration (inventory, monitoring settings, normalised polygons). `cli.import_table_events --camera-config ... --manifest ...` validates camera, recording and inventory identity before storing anything. See [docs/table_contract.md](docs/table_contract.md). No model is loaded here, and `TABLE_MODEL_LABELS` remains for a future in-process adapter.
- Detectors implement the `Detector[FrameT]` protocol in `domain/observations.py`. They load weights only when explicitly constructed, never on import.

## Local resources

| Path | Contents (not committed) |
| --- | --- |
| `data/raw/visitors/` | MEVA recordings `cafe_calibration.avi`, `cafe_main.avi` (camera G421) and `entrance.avi` (G420), see [docs/meva.md](docs/meva.md); `caviar/`, `restaurant/`, `demo/` for other clips |
| `data/raw/tables/` | Table footage for integration checks; Otabek's datasets are not duplicated |
| `data/processed/`, `data/annotations/`, `data/test/` | Derived frames, hand labels, short evaluation clips |
| `models/visitors/`, `models/tables/` | Person-detector weights; Otabek's delivered table weights |
| `config/cameras/` | Per-camera JSON. Entrance lines and cashier zones are added only once real footage is chosen; no geometry is invented |
| `outputs/observations/`, `outputs/videos/`, `outputs/snapshots/`, `outputs/reports/`, `outputs/calibration/`, `outputs/logs/` | Generated artifacts (worker JSONL, annotated videos, run reports, calibration stills) |

Only `.gitkeep` placeholders are tracked in these folders. Nothing is downloaded automatically.

## Setup

Run all commands from `visitors_monitoring/` so uv uses this project's `pyproject.toml` and its own `.venv`, never the repository root `.venv`. Deactivate any active root environment first. Avoid sharing one `.venv` between WSL and Windows: use a separate checkout for each. The WSL commands below were run on 2026-12-19; the PowerShell ones have not been tested.

PostgreSQL credentials are not part of the repository. Create a role and two databases yourself (one for the app, one disposable for tests, whose name must contain `test`), then put the app URL in `.env` and export the test URL in the shell.

**WSL (bash)**

```bash
cd ~/projects/RYM/visitors_monitoring
uv python install 3.12.14
uv sync --extra backend                       # updates uv.lock; review and commit it
cp .env.example .env                          # then set DELEVER_VISITORS_DATABASE_URL in .env

# A. Without PostgreSQL
uv run pytest -m "not integration"
uv run ruff check .
uv run ruff format --check .
uv run mypy
uv run alembic upgrade head --sql             # prints the schema SQL, no connection
uv run python -m delever_visitors.api         # http://127.0.0.1:8000/health, /docs

# B. With PostgreSQL
uv run alembic upgrade head                   # application database from .env
uv run python -m delever_visitors.cli.import_table_events ../unoccupied_tables/handoff/sample_table_events.jsonl --run-id demo1 --create-run
export DELEVER_VISITORS_TEST_DATABASE_URL=postgresql+psycopg://delever:change-me@localhost:5432/delever_visitors_test
uv run pytest -m integration -v
```

**Windows PowerShell**

```powershell
Set-Location $HOME\projects\RYM\visitors_monitoring
uv python install 3.12.14
uv sync --extra backend
Copy-Item .env.example .env                   # then set DELEVER_VISITORS_DATABASE_URL in .env

# A. Without PostgreSQL
uv run pytest -m "not integration"
uv run ruff check .
uv run ruff format --check .
uv run mypy
uv run alembic upgrade head --sql
uv run python -m delever_visitors.api         # selects the event loop psycopg needs on Windows

# B. With PostgreSQL
uv run alembic upgrade head
uv run python -m delever_visitors.cli.import_table_events ..\unoccupied_tables\handoff\sample_table_events.jsonl --run-id demo1 --create-run
$env:DELEVER_VISITORS_TEST_DATABASE_URL = "postgresql+psycopg://delever:change-me@localhost:5432/delever_visitors_test"
uv run pytest -m integration -v

# Stage 3 vision worker: see docs/vision.md#manual-validation (GPU needs a CUDA torch index first)
# uv sync --extra backend --extra vision
```

Start the API with `python -m delever_visitors.api` rather than the `uvicorn` command line: on Windows the default event loop is incompatible with psycopg's async mode, and this entry point selects a compatible one.

## Implementation status

| Component | Status |
| --- | --- |
| Project config, Ruff, mypy, pytest | Stage 1: run manually (271 tests, Ruff and mypy passed) |
| Settings and logging | Stage 1: tested |
| Event contracts, visitor event IDs | Stage 1: tested |
| Observation contract, `Detector` protocol, table label mapping | Stage 1: tested |
| Otabek JSONL adapter and compatibility tests | Stage 1: tested against his actual sample |
| PostgreSQL schema, Alembic migration | Stage 2: validated against PostgreSQL 18 |
| Event ingestion, query services, JSONL importer CLI | Stage 2: validated (sample: 11 inserted, then 0) |
| FastAPI app (health, runs, events) | Stage 2: validated (tests and a live run) |
| Unit, API and PostgreSQL integration tests for Stage 2 | 586 passed on WSL |
| Video sources, timestamps, sampling, YOLO person adapter, JSONL export, worker CLI | Stage 3: tested on WSL, including real MEVA footage on CPU (Stage 3.5 verification) |
| Metadata consistency check, detection statistics, calibration `frames` command, MEVA docs | Stage 3.5: verified on WSL/CPU (827 unit/API, 8 vision tests; all three MEVA recordings) |
| Authentication, WebSockets | Planned (later stages) |
| Anonymous person tracking (ByteTrack adapter, tracks JSONL, summaries, report, annotated video, `track` / `track-replay`) | Stage 4A: verified on WSL/CPU (calibration matrix, replays, direct runs) |
| Crossings, cashier visits, queues, trajectories analytics | Planned (Stage 4B) |
| Analytics, incidents | Planned (Stage 5) |
| Frontend, live and synchronized presentation | Planned (Stages 6–7) |
| Table model integration | Planned (Stage 8) |
| Validation, Docker, deployment | Planned (Stage 9) |
