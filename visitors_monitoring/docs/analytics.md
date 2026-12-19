# Analytics API (Stage 5B.1): frontend integration contract

Status: implemented and verified on WSL on 2026-12-19 against PostgreSQL 18 and a live API. See [stage_5b_verification.md](stage_5b_verification.md).

The analytics layer replays the operational events stored for a run (Otabek's table events and Stage 4B visitor events) at any **recording instant**. It projects table states, cleaning incidents, visitor counts and chart series. It adds no new storage, migration or service. It reads the existing `operational_events` table through the existing FastAPI app.

Real responses for several playback instants are in [`outputs/analytics/examples/`](../outputs/analytics/examples/). They were written from live HTTP responses by `outputs/analytics/scripts/stage5b1_verify.py`. Use them as fixtures; nothing in them was edited by hand.

## Architecture

```text
operational_events (PostgreSQL)
  -> AnalyticsService.load            one read transaction, 3 queries:
                                      run · per-camera summary · events with ts_ms <= as_of_ms
  -> domain.analytics (pure Python)   timeline · inventory · replay · projection · timeseries
  -> Pydantic response models         domain/analytics/models.py
  -> GET /api/v1/runs/{run_id}/analytics/*
```

| Module | Role |
| --- | --- |
| `domain/analytics/timeline.py` | Resolves `as_of_ms`, checks bucket sizes. |
| `domain/analytics/inventory.py` | Validates the table inventory (zone, seats, excluded) stored in run metadata. |
| `domain/analytics/replay.py` | One ordered pass over the events: table state segments, incidents, visitor counters. |
| `domain/analytics/projection.py` | Builds response models from a finished replay; one replay serves every section. |
| `domain/analytics/timeseries.py` | Buckets event counts and samples state at each bucket end. |
| `application/analytics.py` | Loads the data (no pagination limit, bounded at 200 000 events) and calls the pure functions. |
| `api/routes/analytics.py` | Thin handlers. |

The analytics code imports no FastAPI, SQLAlchemy, YOLO, ByteTrack, OpenCV or GPU code (checked by `tests/unit/test_layering.py`).

## Endpoints

All are `GET` and share these query parameters:

| Parameter | Type | Meaning |
| --- | --- | --- |
| `as_of_ms` | int ≥ 0, optional | Recording instant (the video playhead, run-timeline ms). Only events with `ts_ms <= as_of_ms` are used. |
| `camera_id` | identifier, optional | Restrict to one camera. |

| Path | Extra parameters | Returns |
| --- | --- | --- |
| `/api/v1/runs/{run_id}/analytics/overview` | none | `RunOverview`: table counts, inventory status, cleaning performance, visitor metrics per camera, unavailable metrics, attention items, diagnostics |
| `/api/v1/runs/{run_id}/analytics/tables` | none | `TablesAnalytics`: counts, inventory, one `TableSnapshot` per table, diagnostics |
| `/api/v1/runs/{run_id}/analytics/incidents` | `status` (repeatable: `open`, `review`, `resolved`) | `IncidentsAnalytics`: performance over **all** incidents in scope, plus the filtered incident list |
| `/api/v1/runs/{run_id}/analytics/visitors` | none | `VisitorsAnalytics`: `CameraVisitorMetrics` per camera, unavailable metrics, interpretation notes |
| `/api/v1/runs/{run_id}/analytics/timeseries` | `bucket_ms` ∈ {5000, 10000, 30000, 60000, 300000, 900000}, default 10000 | `TimeseriesAnalytics` over `[0, as_of_ms]` |

Examples:

```http
GET /api/v1/runs/demo1/analytics/incidents?as_of_ms=90000
GET /api/v1/runs/demo1/analytics/incidents?as_of_ms=90000&status=open&status=review
GET /api/v1/runs/demo1/analytics/tables?camera_id=hall&as_of_ms=31000
GET /api/v1/runs/ve3_g421_cal_final_full/analytics/visitors?as_of_ms=180000
GET /api/v1/runs/demo1/analytics/timeseries?bucket_ms=30000&as_of_ms=90000
```

### Errors

The errors use the existing shape: `{"error": {"code", "message", "details?"}}`.

| Status | Code | When |
| --- | --- | --- |
| 404 | `run_not_found` | Unknown run |
| 422 | `validation_error` | Malformed parameter (negative `as_of_ms`, whitespace in `camera_id`, unknown `status`) |
| 422 | `invalid_query` | `bucket_ms` not allowed, or more than 2 000 buckets |
| 422 | `camera_required` | `timeseries` without `camera_id` on a run with several cameras. `details.cameras` lists them. |
| 422 | `analytics_scope_too_large` | More than 200 000 events in scope. Nothing is truncated. |
| 503 | `database_not_configured` / `database_unavailable` | As for every database endpoint |

An unknown `camera_id` on a known run returns an empty result. `timeline.limitations` explains why.

## Replay semantics

* **Inclusive instant.** A response at `as_of_ms = T` contains every event with `ts_ms <= T`. The sample's `cleaning_opened` at 76 000 is absent at 75 999 and active at 76 000 with `elapsed_since_open_ms = 0`.
* **Order.** Events are applied in `(ts_ms, event_id)` byte order, the backend's existing event order. Events with equal timestamps are therefore applied in a fixed order. Every derived value at `T` reflects every event at `T`.
* **No leakage.** Each request replays from the start of the recording, so seeking backwards rebuilds the earlier state. Future resolutions, journeys and diagnostics never appear.
* **Clocks.** Only `ts_ms` is used. Ingestion time and the system clock are never read. Playback speed changes nothing.
* **Default instant** (`as_of_ms` omitted), reported in `timeline`:
  1. the run's `duration_ms` when it is recorded (`as_of_source: "run_duration"`);
  2. otherwise the latest stored event in scope (`"latest_event"`), with a limitation note, because the recording may be longer;
  3. with neither, 0 (`"none"`).
* **Clamping.** A request after a recorded `duration_ms` is clamped to it (`as_of_clamped: true`). Without a duration, a request after the latest event is used as given. The playhead is evidence that the recording reaches that instant, so the last known states extend to it, and a limitation note says so.

## Tables

`TableSnapshot` describes one table, keyed by `(camera_id, table_id)`.

| Field | Meaning |
| --- | --- |
| `current_state` | `occupied`, `clear`, `dirty` or `unknown`. A table never observed is `unknown` with `observed: false`. |
| `state_since_ms`, `observed_state_duration_ms` | Start of the current state and `as_of_ms - state_since_ms`. A repeated identical state does not reset them. |
| `state_since_observed` | `false` when the state began at the table's first observation or right after `unknown`. The duration is then a lower bound. |
| `available` | `clear`, not excluded and no active cleaning incident. `unknown` is never available, and neither is a dirty unoccupied table. |
| `requires_attention` | `dirty` or an active (open or review) incident |
| `zone`, `seat_count`, `excluded`, `in_inventory` | Only from the validated camera inventory (see below). `null` otherwise, never guessed. |
| `active_incident_id` | The active incident on this table (the most recent if, unusually, several) |
| `location_issue` | Latest upstream `potential_location_issue` event, if any. The backend never infers one from low utilization. |

`TableCounts` covers only non-excluded tables. `monitored_tables = occupied + clear + dirty + unknown`, `available ≤ clear`, and `never_observed ⊆ unknown`.

### Utilization (`TableSnapshot.utilization`, window `[0, as_of_ms]`)

| Field | Definition |
| --- | --- |
| `unobserved_ms` | Before the first `table_state` event. Never assumed empty. |
| `occupied_ms`, `clear_ms`, `dirty_ms`, `unknown_ms` | Time integrated between state changes. The last state runs to `as_of_ms`. |
| `reliable_observed_ms` | `occupied_ms + clear_ms + dirty_ms` |
| `occupancy_pct` | **Observed occupancy:** `occupied_ms / reliable_observed_ms × 100`. Unknown and unobserved time are excluded from the denominator. `null` without reliable time. |
| `observation_coverage_pct` | `reliable_observed_ms / window_ms × 100` |
| `completed_occupancy_episodes` | **Completed dining duration:** occupied episodes whose start (from clear or dirty) and end (to clear or dirty) were both observed. Count, mean, median, min and max. |
| `incomplete_occupancy_episodes` | Ended episodes already underway at the first observation, or interrupted by `unknown`. Excluded from the statistics so that dropouts cannot create completed sessions. |
| `current_occupancy_ms`, `current_occupancy_start_observed` | The ongoing episode, if any |
| `dirty_to_clear` | Dirty episodes with an observed start that ended in an observed `clear` |

Observed occupancy is a share of reliably observed time. Completed dining duration is the length of a fully observed seating. One table can have high occupancy and no completed episode, for example when guests were already seated when the recording started.

### Inventory (zones and seats)

The table importer stores the inventory in run metadata when the run is created:

```bash
uv run --no-sync python -m delever_visitors.cli.import_table_events \
  ../unoccupied_tables/handoff/sample_table_events.jsonl --run-id demo1 --create-run \
  --camera-config ../unoccupied_tables/configs/sample_camera_hall.json
```

Only `camera_id` and, for each table, `table_id`, `zone`, `seat_count` and `excluded` are read and validated. The configuration's `camera_id` must appear in the event file. Run metadata cannot change, so an existing run without this inventory is refused. `inventory.complete` means that every camera with table events has an inventory and every observed table is listed in it. It describes the monitored cameras, not the restaurant: Otabek's sample config lists T01, T02 and T04 only.

## Cleaning incidents

The key is `(run_id, camera_id, incident_id)`, exactly as produced. `cleaning_opened` makes the incident active at its own `ts_ms`; the backend adds no second delay. `review_needed` sets `status: review` (still active). `cleaning_resolved` closes the incident. Table states never open or close an incident: `clear` or `unknown` does not resolve it.

The backend keeps these measurements separate and never merges them into one "cleaning time":

| Field | Measurement |
| --- | --- |
| `time_since_dirty_ms` | `as_of_ms − dirty_since_ms` while active: how long the table has looked dirty |
| `elapsed_since_open_ms` | `as_of_ms − opened_at_ms` while active: age of the alert (use this for "time since request") |
| `alert_to_resolution_ms` | `resolved_at_ms − opened_at_ms` |
| `dirty_to_open_ms`, `dirty_to_resolution_ms` | Timestamp-derived, from the dirty state covering `opened_at_ms` |
| `producer_open_duration_ms`, `producer_resolution_duration_ms`, `producer_review_duration_ms` | The producer's `duration_ms`, exactly as stored |

When `dirty_start_observed` is true and a producer duration differs from the timestamp-derived one, the incident has the diagnostic `producer_open_duration_mismatch` or `producer_resolution_duration_mismatch`. Both values are returned unchanged.

Otabek's sample, T04:

| Value | Amount |
| --- | --- |
| Dirty at | 31 000 |
| Opened at | 76 000 |
| Producer open duration | 60 000, against a derived 45 000 |
| Resolved at | 119 000 |
| Producer resolution duration | 98 000, against a derived 88 000 |
| Alert to resolution | 43 000 |

Other diagnostics: `missing_opening_event`, `repeated_opening_event`, `repeated_review_event`, `event_after_resolution`, `incident_table_mismatch`, `prev_state_mismatch`, `conflicting_duplicate_event`, `multiple_active_incidents` and `invalid_camera_inventory`.

Real incident at `as_of_ms=90000` (from `demo1_incidents_as_of_90000.json`, abridged):

```json
{"incident_id": "inc_T04_76000_d086020f", "camera_id": "hall", "table_id": "T04",
 "status": "open", "active": true, "review_status": "not_requested",
 "opened_at_ms": 76000, "elapsed_since_open_ms": 14000, "alert_to_resolution_ms": null,
 "dirty_since_ms": 31000, "dirty_start_observed": true, "time_since_dirty_ms": 59000,
 "dirty_to_open_ms": 45000, "producer_open_duration_ms": 60000,
 "reason": "dirty_threshold_exceeded", "snapshot_path": "snapshots/demo1_hall_T04_dirty.jpg",
 "diagnostic_codes": ["producer_open_duration_mismatch"]}
```

### Cleaning performance (`CleaningPerformance`)

* Counts: `incidents_total`, `opened_incidents`, `active_incidents` (open + review), `open_incidents`, `review_incidents`, `resolved_incidents`, `incidents_missing_opening`.
* `alert_to_resolution`: statistics over resolved incidents that have an opening. An open incident is never counted as a zero-length resolution.
* `oldest_active_incident`: the active incident with the earliest opening.
* `total_observed_dirty_ms` and `dirty_to_clear`: over all monitored tables.

Staff acknowledgement and assignment are not stored by the backend in this stage. They remain local to the frontend; no acknowledgement time is invented.

## Visitors

`CameraVisitorMetrics` holds one camera's metrics. Cameras are **never summed**, so G420 and G421 always appear as separate entries.

| Field | Meaning |
| --- | --- |
| `entries`, `exits` | Confirmed `entered` / `exited` crossings at monitored gates. Other entrances are not observed. |
| `gates[]` | Entries and exits per gate `zone_id` |
| `cashier_visit_events` | Observed counter interactions. **Not purchases.** |
| `tracks_with_cashier_visit` | Distinct **tracker identities** with an interaction. Not people, because tracks fragment. |
| `track_lost_events` | Lost tracks. Never counted as exits. |
| `entries_minus_exits` | Net crossings. **Not occupancy:** there is no verified initial count. |

`unavailable_metrics` lists metrics that need Stage 4B analytical files not yet in the backend, each with `value: null` and a reason:

* journey duration;
* verified journey completeness;
* queue wait;
* queue abandonment;
* complete journeys without a counter interaction;
* movement heatmap.

A missing metric is not a measured zero. Conversion is never computed from tracker IDs.

Visitor events are imported only from completed Stage 4B outputs:

```bash
uv run --no-sync python -m delever_visitors.cli.import_visitor_events \
  outputs/visitor_events/<run_id>/<camera_id>/events.jsonl --run-id <run_id> --create-run
```

The importer applies these rules:

* Every record must be a schema 1.0 visitor event of exactly that run. Producer IDs, `ts_ms`, `track_id`, `zone_id` and `confidence` are preserved.
* The file is refused if it is inside `*.partial`, if its `report.json` is not `completed`, or if it is an analytical file such as `sessions.jsonl`.
* Errors name `file:line`.
* The file is ingested as one atomic, idempotent batch. A conflicting duplicate rolls back the whole file.

## Time series

Bucket `i` covers `[i·bucket_ms, (i+1)·bucket_ms)`. The last bucket ends at `as_of_ms` and is closed (`end_inclusive: true`). The series never goes past `as_of_ms`, and empty buckets appear only inside `[0, as_of_ms]`.

* **Event counts** (`entries`, `exits`, `cashier_visits`, `track_lost`) are events inside the bucket.
* **State values** (`occupied_tables`, `available_tables`, `dirty_tables`, `unknown_tables`, `active_incidents`) are the state at `end_ms`, including events at `end_ms`. That is exactly the snapshot at `as_of_ms = end_ms`. An event on a boundary is counted in the bucket that starts there, but it is already part of the state value of the previous bucket's end.
* The last bucket's state values always equal `/overview` at the same `as_of_ms`.

Real last bucket of `demo1_timeseries_30s_as_of_90000.json`:

```json
{"start_ms": 60000, "end_ms": 90000, "end_inclusive": true, "entries": 0, "exits": 0,
 "cashier_visits": 0, "track_lost": 0, "occupied_tables": 1, "available_tables": 1,
 "dirty_tables": 1, "unknown_tables": 0, "active_incidents": 1}
```

## Overview attention items

`attention[]` is ordered by priority, then age:

1. `cleaning_review`
2. `cleaning_open`
3. `dirty_without_incident`
4. `unknown` (camera visibility, or not yet observed)

Each item has `since_ms`, `elapsed_ms` and a neutral English `message`, for example `"Table T04: cleaning requested 14 s ago"`.

## Recommended playback strategy for the frontend

Do not call the analytics endpoints at video frame rate.

1. When a run is selected, load its events once, either through `GET /events` with full pagination or from a frontend fixture. Replay them locally in the existing deterministic reducer for frame-level changes such as task cards, table colours and timers. Derive timers from `opened_at_ms`/`ts_ms` and the playhead, never from the wall clock.
2. Fetch `overview` (and `incidents` and `tables` when those views are open) from the backend on **seek, pause, view change and about every 1–2 s of playback**. Pass `as_of_ms = playhead`, cancel stale requests and treat the backend response as the verified aggregate.
3. Fetch `timeseries` once per run and bucket size with `as_of_ms` omitted. Clip the chart to the playhead locally. Every bucket's state is the snapshot at `end_ms`, so a clipped series stays consistent. Alternatively, refetch on seek.

Measured latency on the live API:

| Run | Events | Latency per request |
| --- | --- | --- |
| Demo-size runs | 11–17 | ~4 ms |
| Synthetic | 9.6 k | ~115 ms |
| Synthetic | 115 k | ~1.6 s |

## Limitations

* `duration_ms` is not recorded for the imported runs. Their timelines end at the latest stored event, and responses report this as a limitation.
* The inventory covers only cameras whose configuration was supplied at run creation.
* Journey, queue and heatmap metrics wait for Stage 5B.2, which needs persistence for Stage 4B's analytical files.
* Each request replays its scope from the start (bounded at 200 000 events). There is no caching, because none was needed at the measured sizes (see the verification report).
* Staff acknowledgement is not persisted.
