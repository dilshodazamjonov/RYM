# Dilshod ↔ Otabek Integration Contract (Table Monitoring) — version 1.1

Version 1.1 (Stage 8B) is backward compatible with 1.0 files. The consumer side, with business metric definitions, is in `visitors_monitoring/docs/table_contract.md`.

## 0. What changed in 1.1

- **Camera id:** the G421 configs write `"camera_id": "G421"` (this product's camera id). Files written with `cam_g421` are imported only with an explicit `--camera-alias cam_g421=G421`. Their ids are unchanged.
- **Timestamps:** `ts_ms = round(frame_index * 1000 / fps)`, with frame 0 at 0 ms. Before 1.1, `CAP_PROP_POS_MSEC` read two frames late (+66.7 ms) on the MEVA AVIs.
- **Run manifest:** written next to the events (`--out-manifest`, default `<events stem>.manifest.json`). It holds the recording file name, SHA-256, frame count, fps, frame size, `ts_convention: frame_index`, `offset_ms: 0`, the config file and its SHA-256, and the occupancy-only tables. The consumer refuses events whose recording differs from the run's.
- **Dismissal:** switching dirty monitoring off emits `cleaning_dismissed` (reason `dirty_monitoring_disabled`), never `cleaning_resolved`. Nobody cleaned the table, so it is not a cleaning or a verification. The pre-1.1 form (`cleaning_resolved` + `dirty_disabled_by_system`) is still recognised as a dismissal by the consumer and by `analytics.py`.
- **Timing fields:** `arrival_ms` on the occupied `table_state` (start of the seated presence that confirmed it), `departure_ms` on the dirty `table_state` after a departure, `dirty_since_ms` on every cleaning event, and `clear_since_ms` on `cleaning_resolved`.
- **Only `cleaning_resolved` with reason `sustained_clear_verified` is a camera confirmation.** The consumer treats any other reason as an unconfirmed closing that needs review.
- **`review_needed` ends the incident.** No later event resolves it.
- **Notifications:** exactly one per outcome. `cleaned` is sent once per resolution, and never for a dismissal (`monitoring_disabled`).
- No detector, model, weight or threshold changed.


Files to share with Dilshod immediately:
- Camera config schema: `configs/camera_config.schema.json`
- Sample camera config: `configs/sample_camera_hall.json`
- Sample state changes & incidents (JSONL): `handoff/sample_table_events.jsonl`

## 1. Camera Config Format

Each clip/camera has one JSON file defining:
- `camera_id`, `clip_id`, `video_path`, `split` (`dev` | `eval` | `demo`), `resolution`, `fps_hint`, `sample_fps`
- `tables[]`:
  - `table_id`: stable ID (`"T01"`, `"T02"`, `"T04"`, ...)
  - `zone`: floor zone label (`"window"`, `"center"`, ...)
  - `seat_count`: integer seat capacity
  - `table_outline`: normalized `[x, y]` polygon (`0.0..1.0`) covering the tabletop
  - `seat_zones[]`: normalized `[x, y]` polygons covering seating positions around the table
  - `excluded`: boolean (for reserved/closed tables)
- `thresholds`: smoothing, hysteresis, grace period, cleaning alert delay, and occlusion/dropout rules (ms)

Using normalized `[0.0, 1.0]` coordinates lets both backend/frontend overlays and CV inference stay resolution-independent.

## 2. Table & Cleaning Event JSONL Format

One compact JSON object per line, matching `tasks.md`:

- **Required keys on every event:** `run_id`, `event_id`, `ts_ms`, `camera_id`, `type`, `table_id`
- **Timestamps:** `ts_ms` is integer milliseconds from the start of the recording.
- **Replay safety:** `event_id` and `incident_id` are deterministic hashes of `(run_id, camera_id, table_id, type, ts_ms, ...)`. Importing the same replay twice yields identical IDs so SQLite deduplication (`INSERT OR IGNORE`) works cleanly.
- **`type` values:**
  - `table_state` — includes `state` (`occupied` | `clear` | `dirty` | `unknown`), optional `prev_state`, `confidence`, `reason`
  - `cleaning_opened` — includes `incident_id`, `duration_ms`, optional `snapshot_path`
  - `cleaning_resolved` — sustained visible clearance (the only camera-verified outcome); shares the exact same `incident_id` and `table_id`, includes `duration_ms = clear_since_ms - dirty_since_ms`, optional `snapshot_path`, and (1.1) `dirty_since_ms`, `clear_since_ms`
  - `review_needed` — shares the exact same `incident_id` and `table_id` when guests reoccupy an uncleared table before visible clearing; ends the incident; (1.1) `dirty_since_ms`
  - `cleaning_dismissed` (1.1) — dirty monitoring switched off while the incident was open; ends it without a cleaning; `duration_ms = ts_ms - dirty_since_ms`
- **Optional timing fields (1.1):** `departure_ms` (dirty `table_state` after a departure: when the guests were last seen), `dirty_since_ms`, `clear_since_ms`; run-timeline ms, never later than `ts_ms`.

## 3. Live Process Outputs (For Web App & Live Notifications)

Run `scripts/run_live_process.py` to process a video stream and emit both strict backend events and site-ready live notifications:

- **Clean tabletop reference (automatic):**
  - `--reference-video <12am_or_quiet.mp4>` — scans the earliest 12 AM / quiet recording and builds a per-table temporal-median clean reference crop.
  - `--reference-frame <clean_12am.jpg>` — registers clean references from a single empty-room snapshot.
  - `--auto-reference` — automatically finds the fewest-people / cleanest frames per table from the input video itself.
- **Strict backend JSONL (`--out-events`):** Flushed line-by-line in real time with ONLY Section 2 contract keys (validated against `visitors_monitoring`'s `parse_table_event_line`).
- **Run manifest (`--out-manifest`, 1.1):** recording identity and timestamp convention for the consumer's recording check (see section 0).
- **Live site notifications (`--out-notifications` and/or `--stream-stdout`):** One NDJSON object per announced change (one per outcome; the state change accompanying a resolution or dismissal is not announced twice) with `action` (`occupied` | `emptied_clean` | `emptied_dirty` | `needs_cleaning` | `cleaned` | `review_needed` | `monitoring_disabled` | `visibility_lost` | `visibility_restored` | `initial_state`), `table_id`, `zone`, `seat_count`, `ts_ms`, `state`, `message`, `event_id`, and optional `incident_id` / `duration_ms` / `snapshot_path`.
- **Dirty detection controls:**
  - Global toggle: `--disable-dirty` (or `thresholds.enable_dirty_detection: false`) tracks `occupied` / `clear` / `unknown` only and emits no dirty alerts.
  - Per-table toggle: `--disable-dirty-table T06` (or `tables[].monitor_dirty: false`) disables dirty alerts on specific tables (e.g., permanent condiment stations) while still monitoring occupancy.
  - Runtime override: `TableStateMachine.disable_dirty_status(ts_ms)` dismisses any active cleaning incident (`cleaning_dismissed`, reason `dirty_monitoring_disabled`; never `cleaning_resolved`) and transitions `dirty -> clear` with the same reason (meaning "no longer monitored", not "cleared").
- **Live floor snapshot (`--out-live-state`):** Atomically updated JSON (`tables[]` with `dirty_monitoring_enabled`, `open_cleaning_alerts[]`, `recent_notifications[]`) so the web UI can render current occupancy & dirty alerts without replaying the entire log.
- **Offline shift analytics (`--out-analytics`, `--out-heatmap`, optional `--compare-events`):** Generated post-run (not live) with occupancy, turnover, cleaning delays, seating heatmap PNG, multi-case location-issue flags, and a bottom-level `low_attention_seats` summary for clean tables left unoccupied while other tables have guests.
