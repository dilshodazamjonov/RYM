# Event contracts (schema 1.0)

Source of truth: [`src/delever_visitors/domain/events.py`](../src/delever_visitors/domain/events.py).
This page explains the rules behind the code.

## Common fields

| Field | Type | Notes |
| --- | --- | --- |
| `schema_version` | `"1.0"` | Internal schema version. Defaults to the current version. |
| `event_id` | identifier | Deterministic, chosen by the producer, unique within a run. Never regenerated. |
| `run_id` | identifier | One processed recording or one live session, e.g. `demo1`. |
| `camera_id` | identifier | e.g. `door`, `hall`. |
| `ts_ms` | int ≥ 0 | Run-timeline milliseconds (see *Time*). Strict integer: `2000.0`, `"2000"` and `true` are rejected. |
| `type` | discriminator | One of the nine types below. |
| `source` | enum | `visitor_pipeline`, `table_pipeline` or `analytics`. Restricted per type. |
| `confidence` | float 0–1, optional | Finite, booleans rejected. |

Identifiers are non-empty strings without whitespace (≤ 256 characters). UUIDs are not required: `P03`, `T04`, `demo1` and `inc_T04_76000_d086020f` are valid. Unknown fields are rejected on every model.

## Event types

| Type | Source | Required | Optional |
| --- | --- | --- | --- |
| `entered`, `exited`, `cashier_visited`, `track_lost` | `visitor_pipeline` | `track_id` | `zone_id` |
| `table_state` | `table_pipeline` | `table_id`, `state` | `prev_state` (must differ from `state`), `reason`, `snapshot_path`, `departure_ms` (1.1, dirty only) |
| `cleaning_opened` | `table_pipeline` | `table_id`, `incident_id`, `duration_ms` | `reason`, `snapshot_path`, `dirty_since_ms` (1.1) |
| `cleaning_resolved` | `table_pipeline` | `table_id`, `incident_id`, `duration_ms` | `reason`, `snapshot_path`, `dirty_since_ms`, `clear_since_ms` (1.1) |
| `review_needed` | `table_pipeline` | `table_id`, `incident_id` | `duration_ms`, `reason`, `snapshot_path`, `dirty_since_ms` (1.1) |
| `cleaning_dismissed` (1.1) | `table_pipeline` | `table_id`, `incident_id`, `duration_ms` | `reason`, `snapshot_path`, `dirty_since_ms` |
| `potential_location_issue` | `analytics` (default) or `table_pipeline` | `table_id`, `opportunity_count` ≥ 1, `selection_count` ≥ 0 and ≤ opportunities | `reason` |

Requiring `duration_ms` on opened/resolved events follows Otabek's `INTEGRATION_CONTRACT.md`, where both events "include" it. The older README example without `duration_ms` is therefore not accepted.

Table events may also carry `producer_camera_id`. Only the importer sets it, when an explicit `--camera-alias` maps a legacy producer camera id such as `cam_g421` to `G421`.

**Stage 8B (producer contract 1.1):** incident outcomes, the timing fields, camera and recording identity and the metric definitions are specified in [table_contract.md](table_contract.md). In short:

- `cleaning_resolved` is the only camera-verified clearance.
- `cleaning_dismissed` means monitoring was switched off. So does a legacy `cleaning_resolved` with reason `dirty_disabled_by_system`. Neither is ever a cleaning.
- `review_needed` ends the incident.

Interpretation limits:

- `cashier_visited` means the track entered the cashier zone. It does not confirm a purchase.
- `track_lost` marks an incomplete visit. It never implies a walkout.
- `potential_location_issue` prompts a manager review. It does not prove that a location is poor.

## Table states and model labels

| Model class | Normalised state |
| --- | --- |
| `occupied` | `occupied` |
| `unoccupied_clean` | `clear` |
| `unoccupied_dirty` | `dirty` |
| *(none)* | `unknown`: an unreliable or insufficient observation, decided by the state machine |

`normalize_table_label` raises `UnrecognizedModelLabelError` for any other label. Matching ignores case and surrounding whitespace only. Otabek's `normalize_table_class_name` also accepts aliases such as `dirty` and `clean`; ours does not, so an unexpected class can never be read as a clean table.

## Time

| Clock | Where it lives | Meaning |
| --- | --- | --- |
| Recording-relative | `ts_ms` (recorded runs) | Milliseconds from the start of the video. Independent of playback speed. |
| Live monotonic | `ts_ms` (live runs) | Monotonic elapsed milliseconds since the run started. Immune to wall-clock jumps. |
| UTC wall clock | `analysis_runs.started_at_utc` | Event wall time = `started_at_utc + ts_ms`. Not stored per event. |
| Ingestion time | `operational_events.ingested_at` | When the backend stored the event. Never replaces `ts_ms` and is never used for durations. |

Playback at 1×, 2×, 5× or 10× only changes how quickly the stored timeline is presented. Business events are computed once from the video timeline, so a cleaning alert at `ts_ms=76000` stays at 76000 at every speed.

High-frequency per-frame detections use `DetectionObservation` (`domain/observations.py`) and are never embedded in business events. Events reference evidence only through `snapshot_path`.

## Identifiers and deduplication

- **Table events:** Otabek generates the IDs: `t_<table>_<ts>_<sha1[:10]>` for states, `c_...` for cleaning events and `inc_<table>_<ts>_<sha1[:8]>` for incidents. They are preserved byte-for-byte.
- **Visitor events:** `make_visitor_event_id` produces `v_<track_id>_<ts_ms>_<sha1[:10]>`. The hash covers `[run_id, camera_id, track_id, type, ts_ms, zone_id]`. Two tracks crossing at the same instant get different IDs. Repeated crossings by one track differ by `ts_ms`, or by `zone_id` when two lines fire in the same frame.
- **Persistence key:** primary key `(run_id, event_id)` in `operational_events`. Re-inserting an existing key with equivalent content is a no-op, so re-importing or replaying a run creates no duplicates and resends no notifications. The same key with *different* content is rejected as a conflict and the whole batch is rolled back. Details: [backend.md](backend.md#event-ingestion).

## Table pipeline adapter

`integrations/table_pipeline_jsonl.py` reads Otabek's JSONL handoff without importing his package. It applies these rules:

1. One JSON object per non-blank line. The file is read as UTF-8 and a leading BOM is tolerated.
2. Every record needs `run_id`, `event_id`, `ts_ms`, `camera_id`, `type` and `table_id`. `type` must be a table event type.
3. The adapter sets `schema_version` to the current version and `source` to `table_pipeline`. A record that already carries either field, or `producer_camera_id`, is rejected.
4. All producer values are kept unchanged. The adapter generates no IDs, shifts no timestamps, applies or recomputes no cleaning delay and does not open snapshot files.
5. The adapter rejects unknown fields, duplicate keys and `NaN`/`Infinity`. Errors name the source and line (`file:line: detail`) and do not echo record values.

### Cleaning delay discrepancy

Our default `cleaning_alert_delay_ms` is **30 000 ms**, the intended demo value. Otabek's `configs/sample_camera_hall.json` uses **60 000 ms**, and his sample `cleaning_opened` carries `duration_ms: 60000`. The producer owns its timer: a received `cleaning_opened` is final, and the application never applies a second delay. Our setting applies only to incidents the application might derive itself. The G421 configurations use 60 000 ms as well (Stage 8B did not change any producer threshold).
