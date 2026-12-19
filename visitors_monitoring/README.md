# Delever Vision · Visitors Monitoring (Dilshod)

**An independent Python project for Delever Vision's visitor intelligence, the shared event contracts and, in later stages, the backend, PostgreSQL store, analytics and frontend.**

> **Status — Stage 1 of 9 (engineering foundation).** Configuration, logging, event and observation contracts and the table-event adapter are written. They have not been executed or tested yet. Detection, tracking, the API, the database and the frontend do not exist yet.

[Event contracts](docs/event_contracts.md) · [Project plan](../README.md) · [Team checklist](../tasks.md) · [Data sources](../sources.md)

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
    VW["Visitor inference worker<br/>planned"] -->|visitor events| EC["Shared event contracts<br/>Stage 1"]
    TP["Otabek's table pipeline<br/>external"] -->|JSONL| AD["Table event adapter<br/>Stage 1"]
    AD --> EC
    EC --> BE["FastAPI backend<br/>planned"]
    BE <--> DB[("PostgreSQL<br/>planned")]
    DB --> AN["Analytics<br/>planned"]
    AN --> BE
    BE --> FE["React frontend<br/>planned"]
    classDef done fill:#dff3e4,stroke:#2f7a3b
    classDef planned stroke-dasharray: 4 3
    class EC,AD done
    class VW,BE,DB,AN,FE planned
```

**Dependency boundaries**

- `domain/` depends only on Pydantic and `core.errors`. It never imports FastAPI, SQLAlchemy, OpenCV, PyTorch, Ultralytics or NumPy.
- `integrations/` translates external formats into domain models. It never imports external implementations.
- `core/` holds settings, logging and errors. Importing any module never touches the GPU, a database, model weights or the filesystem.
- Model inference will run in a worker process outside the FastAPI event loop. API handlers stay thin, and ORM models stay separate from API schemas.

## Directory structure

```text
visitors_monitoring/
├── src/delever_visitors/
│   ├── core/            settings.py · logging_config.py · errors.py
│   ├── domain/          events.py · observations.py · tables.py · identifiers.py · primitives.py
│   └── integrations/    table_pipeline_jsonl.py   (Otabek's JSONL → internal events)
├── tests/
│   ├── unit/            settings, logging, events, identifiers, observations, adapter
│   └── fixtures/        small synthetic JSONL files
├── config/cameras/      per-camera calibration JSON (none yet)
├── data/                raw/visitors · raw/tables · processed · annotations · test   (git-ignored contents)
├── models/              visitors · tables                                             (git-ignored weights)
├── outputs/             videos · snapshots · reports · logs                           (git-ignored)
├── docs/                event_contracts.md
└── pyproject.toml · .python-version · .env.example · CLAUDE.md
```

Future locations, not created yet:

| Stage | Location |
| --- | --- |
| 2 | `src/delever_visitors/api/` (FastAPI), `src/delever_visitors/persistence/` (SQLAlchemy, Alembic in `migrations/`) |
| 3–4 | `src/delever_visitors/inference/` (worker, video decoding, detector and tracker adapters), `src/delever_visitors/visitors/` (crossings, zones, trajectories) |
| 5 | `src/delever_visitors/analytics/` (Polars aggregations), incident service |
| 6 | `frontend/` (React, TypeScript, Vite, Tailwind, shadcn/ui, Motion, ECharts) |
| 8 | `src/delever_visitors/integrations/` table-inference adapter for Otabek's trained model |
| 9 | `Dockerfile`, `compose.yaml` |

## Dependencies

| Group | Install | Contents |
| --- | --- | --- |
| Core | always | `pydantic`, `pydantic-settings` |
| `backend` | `--extra backend` | FastAPI, uvicorn[standard] (WebSockets), SQLAlchemy 2, Alembic, psycopg 3 |
| `vision` | `--extra vision` | torch, torchvision, Ultralytics, OpenCV, NumPy, `lap` (ByteTrack) |
| `analytics` | `--extra analytics` | Polars, NumPy |
| `dev` | default uv group | pytest, Ruff, mypy |

The core, backend and analytics groups install without GPU packages. Only lower bounds are declared; `uv lock` chooses the versions, and the resulting `uv.lock` is committed. Points to verify before they are relied on:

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
| `DATABASE_URL` | unset | secret; `postgresql://` or `postgresql+<driver>://` |
| `CORS_ALLOWED_ORIGINS` | `["http://localhost:5173"]` | JSON list; `http(s)://…` or `*` |
| `PROJECT_ROOT` | derived from the source tree | absolute; required for non-editable installs |
| `CAMERA_CONFIG_DIR`, `DATA_DIR`, `MODEL_DIR`, `OUTPUT_DIR` | `config/cameras`, `data`, `models`, `outputs` | relative paths resolve against `PROJECT_ROOT`, never the working directory |
| `INFERENCE_DEVICE` | `auto` | `auto`, `cpu`, `cuda`, `cuda:<n>` |
| `PERSON_DETECTION_CONFIDENCE`, `TABLE_DETECTION_CONFIDENCE` | `0.30`, `0.25` | 0–1, finite (unvalidated starting points) |
| `CLEANING_ALERT_DELAY_MS` | `30000` | integer 1 000–3 600 000 |
| `PLAYBACK_SPEEDS`, `DEFAULT_PLAYBACK_SPEED` | `[1, 2, 5, 10]`, `1` | positive, finite, unique; default must be listed |

Settings never create directories. Camera calibration (entrance lines, cashier zones, table polygons) belongs in per-camera JSON under `config/cameras/`, not in global settings.

**Cleaning delay.** Our demo default is 30 000 ms. Otabek's sample config uses 60 000 ms, and his file is left unchanged. The table pipeline owns its timer, and a received `cleaning_opened` is never delayed a second time. See [event contracts](docs/event_contracts.md#cleaning-delay-discrepancy).

## Database decision: PostgreSQL

The plan in the root README names SQLite. For our application it is replaced by **PostgreSQL** with SQLAlchemy 2, Alembic and psycopg 3. PostgreSQL supports concurrent writes from the worker and the API, `ON CONFLICT DO NOTHING` deduplication on `(run_id, event_id)`, and later cloud hosting. Otabek's contract mentions SQLite `INSERT OR IGNORE`; the deduplication semantics are identical, so nothing changes for him. The database is built in Stage 2.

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
- **Tables (Stage 8).** Otabek's handoff bundle is `best.pt`, `data.yaml`, `inference.json`, `predict.py`, `requirements.txt`, `tables.json`, `sample.mp4`, `expected.jsonl` and `metrics.json`. We wrap his tested inference behind an adapter and check its class names against `TABLE_MODEL_LABELS`. Unknown classes raise an error instead of being read as clean tables.
- Detectors implement the `Detector[FrameT]` protocol in `domain/observations.py`. They load weights only when explicitly constructed, never on import.

## Local resources

| Path | Contents (not committed) |
| --- | --- |
| `data/raw/visitors/` | Visitor footage (CAVIAR, MICC, café clips; see [sources](../sources.md)) |
| `data/raw/tables/` | Table footage for integration checks; Otabek's datasets are not duplicated |
| `data/processed/`, `data/annotations/`, `data/test/` | Derived frames, hand labels, short evaluation clips |
| `models/visitors/`, `models/tables/` | Person-detector weights; Otabek's delivered table weights |
| `config/cameras/` | Per-camera JSON. Entrance lines and cashier zones are added only once real footage is chosen; no geometry is invented |
| `outputs/videos/`, `outputs/snapshots/`, `outputs/reports/`, `outputs/logs/` | Generated artifacts |

Only `.gitkeep` placeholders are tracked in these folders. Nothing is downloaded automatically.

## Setup (future, not yet run)

Run all commands from `visitors_monitoring/` so uv uses this project's `pyproject.toml` and its own `.venv`, never the repository root `.venv`. Deactivate any active root environment first. Avoid sharing one `.venv` between WSL and Windows: use a separate checkout for each.

**WSL (bash)**

```bash
cd ~/projects/RYM/visitors_monitoring
uv python install 3.12.14
uv lock                      # creates uv.lock; review and commit it
uv sync                      # core + dev group
cp .env.example .env
uv run pytest
uv run ruff check .
uv run ruff format --check .
uv run mypy
uv sync --extra backend --extra analytics   # Stage 2+
```

**Windows PowerShell**

```powershell
Set-Location $HOME\projects\RYM\visitors_monitoring
uv python install 3.12.14
uv lock
uv sync
Copy-Item .env.example .env
uv run pytest
uv run ruff check .
uv run ruff format --check .
uv run mypy
# Stage 3+, only after CUDA torch sources are configured:
# uv sync --extra vision
```

## Implementation status

| Component | Status |
| --- | --- |
| Project config, Ruff, mypy, pytest | Written, not run |
| Settings and logging | Written, not run |
| Event contracts, visitor event IDs | Written, not run |
| Observation contract, `Detector` protocol, table label mapping | Written, not run |
| Otabek JSONL adapter and compatibility tests | Written, not run |
| PostgreSQL, API, WebSockets | Planned (Stage 2) |
| Video, inference worker, tracking | Planned (Stages 3–4) |
| Analytics, incidents | Planned (Stage 5) |
| Frontend, live and synchronized presentation | Planned (Stages 6–7) |
| Table model integration | Planned (Stage 8) |
| Validation, Docker, deployment | Planned (Stage 9) |
