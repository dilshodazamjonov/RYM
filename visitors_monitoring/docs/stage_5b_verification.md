# Stage 5B.1 verification: analytics engine, event integration and dashboard backend

Date: 2026-12-19. Platform: WSL2 (Linux 6.18), Python 3.12, PostgreSQL 18.6 in throwaway `postgres:18-alpine` containers (tmpfs, removed after use). CPU only. No CV inference was run.

**Verdict: pass for the Stage 5B.1 scope.** Every check below was executed. Not run: the `vision` test marker (CV inference is out of scope), Windows, and live sources.

## 1. What was built

* A pure analytics layer in `domain/analytics/`: timeline, inventory, replay, projection, timeseries, models, scope and errors.
* `AnalyticsService` (`application/analytics.py`), which makes 3 SQL statements per request.
* Five endpoints under `/api/v1/runs/{run_id}/analytics/`: overview, tables, incidents, visitors and timeseries. Contract: [analytics.md](analytics.md).
* A visitor-event importer: `integrations/visitor_events_jsonl.py`, `application/visitor_import.py` and `cli/import_visitor_events.py`.
* Table inventory support: `integrations/table_camera_config.py` and `--camera-config` on `cli/import_table_events.py`. The inventory is stored in run metadata, so no migration is needed.
* Added to existing code: repository statements `build_analytics_events_select` and `build_camera_summary_select`, the `get_analytics_service` dependency, the error codes `camera_required` and `analytics_scope_too_large`, router registration, and a shared CLI helper `cli/_common.py`.

There is no new dependency, migration, service or cache.

## 2. Automated checks (final run)

| Check | Result |
| --- | --- |
| `ruff check .` | All checks passed |
| `ruff format --check` on every file created or changed in this stage (49 files), and `ruff format --check .` | Already formatted (162 files) |
| `mypy` (strict, `src` + `tests`) | No issues in 146 files |
| `pytest -m "not integration and not vision"` | **1162 passed**, 62 deselected |
| New Stage 5B.1 unit/API tests, plus the extended layering and statement tests | 163 passed |
| `pytest -m integration` against isolated PostgreSQL 18 | **27 passed** (17 existing + 10 new) |

New test files:

* `tests/unit/test_analytics_projection.py`:
  * Otabek's sample: lifecycle at 11 instants, durations, repeated seeking, the T02 unknown interval.
  * General: empty run, leakage, input order, equal timestamps, duplicates, multiple cameras, determinism.
  * Tables: unknown and unobserved time, mid-recording first observation, occupied→dirty→clear, occupied→clear, dropout and restore, incomplete episodes, repeated states, availability.
  * Incidents: opening with no extra delay, review, repeats, several incidents per table, missing evidence, producer mismatch.
  * Visitors: gates, repeated cashier visits, `track_lost` versus exits, G420/G421 isolation, unavailable metrics.
* `tests/unit/test_analytics_timeline.py`: `as_of_ms` resolution and clamping, bucket rules, boundary behaviour, state at bucket ends equal to snapshots, all six bucket sizes.
* `tests/unit/test_visitor_import_adapter.py`: malformed JSONL (bad JSON, duplicate keys, NaN, schema version, type, source, float `ts_ms`, extra fields) with `file:line`, mixed and wrong runs, `*.partial` directories, failed reports, report/camera mismatch, analytical files, BOM, empty file, camera-config validation, Otabek's config.
* `tests/api/test_analytics_api.py`: the real `AnalyticsService` logic over in-memory repositories. Playback instants, status filter, `camera_required`, 404, 422 cases, 503 without a database, OpenAPI, CORS for `http://localhost:5173`.
* `tests/integration/test_analytics_postgres.py`:
  * the real CLIs (table import with camera config, run twice; visitor import, run twice);
  * refusal of an existing run without an inventory;
  * analytics read from PostgreSQL at 10 instants;
  * **3 SELECT statements per request**, counted with an engine listener;
  * conflict rollback (no partial write), malformed file stores nothing, terminal run refused (`RunNotWritableError`);
  * real HTTP through the app against PostgreSQL.

Synthetic fixture: `tests/fixtures/analytics/syn_visitors_s5b/G900/` (documented in its README as synthetic; IDs come from `make_visitor_event_id`).

## 3. End-to-end run against a live API

Steps:

1. Isolated container `delever_s5b1_verify_pg` on `127.0.0.1:55433`, database `delever_s5b_e2e_test`.
2. `alembic upgrade head`.
3. CLI imports, listed below.
4. `python -m delever_visitors.api` on port 8765.
5. `outputs/analytics/scripts/stage5b1_verify.py http http://127.0.0.1:8765`, which makes only real HTTP requests. Results: `outputs/analytics/stage5b1_results.json`.
6. The API process was stopped and the container removed.

The frontend dev server on 5173 and the Supabase containers were not touched.

Imports:

| Input | First import | Second import |
| --- | --- | --- |
| Otabek's `sample_table_events.jsonl` + `sample_camera_hall.json` → `demo1` | 11 received, 11 inserted | 11 received, 0 inserted, 11 duplicates |
| Stage 4B `ve3_g421_cal_final_full/G421/events.jsonl` (17 lines, sha256 `7e939b7124ffe939…`, report `completed`) | 17 inserted | 0 inserted, 17 duplicates |
| Stage 4B `ve3_g420_entr_final_0_60/G420/events.jsonl` (empty, report `completed`) | 0 received | 0 received |
| G421 file with `--run-id demo1` | refused: `report.json names run 've3_g421_cal_final_full', not the requested 'demo1'`, exit 1 | n/a |

The reserved G421 main recording was not processed or imported. Only outputs whose report was `completed` were read.

### Replay checks on Otabek's sample (all passed over HTTP)

| as_of_ms | T04 incident | Active | T04 state | T02 state | Occupied / available / dirty / unknown |
| --- | --- | --- | --- | --- | --- |
| 0 | none | 0 | unknown (never observed) | unknown (never observed) | 0 / 0 / 0 / 3 |
| 2 000 | none | 0 | occupied | clear | 1 / 2 / 0 / 0 |
| 31 000 | none | 0 | dirty | clear | 1 / 1 / 1 / 0 |
| 60 000 | none | 0 | dirty | **unknown** | 1 / 0 / 1 / 1 |
| 68 000 | none | 0 | dirty | clear | 1 / 1 / 1 / 0 |
| 75 999 | none | 0 | dirty | clear | 1 / 1 / 1 / 0 |
| 76 000 | **open**, 0 ms since opening | 1 | dirty | clear | 1 / 1 / 1 / 0 |
| 90 000 | open, **14 000 ms** | 1 | dirty | clear | 1 / 1 / 1 / 0 |
| 96 000 | open, 20 000 ms | 1 | dirty | clear | 0 / 2 / 1 / 0 |
| 118 999 | open, 42 999 ms | 1 | dirty | clear | 0 / 2 / 1 / 0 |
| 119 000 | **resolved**, alert→resolution **43 000** | 0 | clear | clear | 0 / 3 / 0 / 0 |
| 120 000 | resolved | 0 | clear | clear | 0 / 3 / 0 / 0 |

* Seeking back from 120 000 to 90 000 gives the open incident with 14 000 ms again.
* Producer durations are preserved: opened `duration_ms` 60 000 and resolved 98 000. The timestamp-derived values are dirty→open 45 000 and dirty→resolution 88 000.
* Both differences are reported as `producer_open_duration_mismatch` (+15 000 ms) and `producer_resolution_duration_mismatch` (+10 000 ms). Nothing was repaired. The existing integration test notes that the producer counts guest-departure time from before the dirty classification.
* T02: unknown from 60 000 to 68 000 (camera dropout). Over [0, 119 000]: `unknown_ms` 8 000, `unobserved_ms` 2 000, `reliable_observed_ms` 109 000, occupancy 0 %, and its `clear` after restoration is flagged `state_since_observed: false`.
* Utilization at the default instant (119 000):
  * T01: occupancy 69.23 %, with one completed dining episode of 81 000 ms.
  * T04: occupancy 24.79 %, dirty 88 000 ms, one completed dirty→clear episode of 88 000 ms. Its occupancy at 2 000 was already underway, so it counts as incomplete.
* The inventory is complete for camera `hall` (T01, T02, T04). It describes the monitored camera only.

### Stage 4B visitor analytics (G421 calibration recording, `ve3_g421_cal_final_full`)

These metrics count draft-geometry events, not people. Stage 4B's report states that the geometry is a draft and the thresholds are uncalibrated.

| as_of_ms | Entries | Exits | Cashier-visit events | Tracks with a cashier visit | Lost tracks |
| --- | --- | --- | --- | --- | --- |
| 60 000 | 1 | 0 | 3 | 3 | 1 |
| 180 000 | 1 | 1 | 9 | 8 | 1 |
| default (265 700, latest event) | 2 | 1 | 12 | 10 | 2 |

* All crossings are at gate `glass_right`. All counter events are in zone `counter`.
* The totals match the Stage 4B report for the same file: `confirmed_entries` 2, `confirmed_exits` 1, `counter_interactions` 12, `sessions_with_counter_interaction` 10.
* G420 (`ve3_g420_entr_final_0_60`) has no events. It returns an empty camera list, not zeros invented for G420.

### Other HTTP checks

* An unknown run returns 404 `run_not_found`. `bucket_ms=7000` returns 422 `invalid_query`.
* Requests with origin `http://localhost:5173` get `access-control-allow-origin: http://localhost:5173`.

## 4. Performance (measured)

HTTP latency is the median of 20 requests (10 for timeseries), measured on the live API with the client on the same machine:

| Run | Events | overview | tables | incidents | visitors | timeseries 10 s |
| --- | --- | --- | --- | --- | --- | --- |
| `demo1` (Otabek's sample) | 11 | 4.3 ms | 3.9 ms | 4.0 ms | 4.1 ms | 4.2 ms |
| `ve3_g421_cal_final_full` | 17 | 3.8 ms | 3.8 ms | 3.7 ms | 4.7 ms | 4.3 ms |
| `perf_syn_s5b_10k` (synthetic, 40 tables, 1 h) | 9 599 | 118 ms | 114 ms | 115 ms | 114 ms | 95 ms |
| `perf_syn_s5b_100k` (synthetic, 120 tables, 4 h) | 114 873 | 1.58 s | 1.61 s | 1.60 s | 1.58 s | 1.53 s |

In-process breakdown:

| Events | SQL fetch | Row validation | Projection |
| --- | --- | --- | --- |
| 9 599 | 30 ms | 36 ms | 45 ms |
| 114 873 | 479 ms | 827 ms | 552 ms |

* Every request uses **3 SQL statements**, whatever the event or table count. There is no N+1 query, and one replay serves every section of a request.
* Every cost grows linearly. Demo-scale runs (tens to hundreds of events in a 5-minute recording) answer in about 4 ms, so no cache was added.
* A scope above 200 000 events is refused with `analytics_scope_too_large` instead of being truncated.
* The synthetic runs are labelled `synthetic` in run metadata and are not CV results.

Playback recommendation (details in [analytics.md](analytics.md#recommended-playback-strategy-for-the-frontend)):

* Replay the preloaded events locally for frame-level changes.
* Fetch backend snapshots with `as_of_ms = playhead` on seek, pause, view change and every 1–2 s.
* Fetch the time series once per run and clip it locally.

## 5. Defects found and fixed during this stage

1. The report cross-check in the visitor adapter reported event indices instead of file line numbers. It now validates during parsing with the real line.
2. My first time-series implementation needed a deep copy for events on bucket boundaries. It was replaced by two linear passes (counts by bucket index; state at inclusive bucket ends), and a test confirms that the last bucket equals the snapshot.
3. The synthetic performance generator could emit `unknown → unknown`. Validation rejected it before anything was written; the generator was fixed.
4. Ruff and mypy findings in new code: nested `if`s, a variadic `Select` type and `SecretStr` in a test. All fixed. No test was weakened.

## 6. Remaining for Stage 5B.2

* Persist Stage 4B's analytical records (`sessions`, `zone_interactions`, `queue_samples`, `spatial_observations`) with domain models and an Alembic migration. That unlocks journey duration and completeness, queue wait and abandonment, journeys without a counter interaction, and heatmaps, which are currently `unavailable_metrics`.
* Record the verified recording duration (`PATCH /api/v1/runs/{id}` `duration_ms`) when it is known. The imported runs have none today, so their timeline ends at the latest event.
* Persistent staff acknowledgement and assignment endpoints. They are frontend-local today.
* Agree the demo cleaning delay and the meaning of `duration_ms` with Otabek. The mismatches above are reported, not resolved.
* Possibly a combined demo run, if the presentation needs the table sample and the G421 visitor events under one run_id. They are separate recordings today and are kept in separate runs.

## 7. Untouched areas

* No file in `unoccupied_tables/`, `frontend/`, `vision/visitor_events/`, `config/cameras/`, `tests/unit/test_visitor_events_*`, `tests/fixtures/visitor_events/`, `outputs/visitor_events/` or `docs/visitor_events.md` / `docs/stage_4b_verification.md` was modified.
* Stage 4A tracking code and settings were not modified.
* README.md, CLAUDE.md, pyproject.toml and uv.lock were not modified by this stage.
* No Git operations were performed.
