# Dilshod ↔ Otabek Integration Contract (Table Monitoring)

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
  - `cleaning_resolved` — shares the exact same `incident_id` and `table_id`, includes total `duration_ms` and optional `snapshot_path`
  - `review_needed` — shares the exact same `incident_id` and `table_id` when guests reoccupy an uncleared table before visible clearing

## 3. Live Process Outputs (For Web App & Live Notifications)

Run `scripts/run_live_process.py` to process a video stream and emit both strict backend events and site-ready live notifications:

- **Clean tabletop reference (automatic):**
  - `--reference-video <12am_or_quiet.mp4>` — scans the earliest 12 AM / quiet recording and builds a per-table temporal-median clean reference crop.
  - `--reference-frame <clean_12am.jpg>` — registers clean references from a single empty-room snapshot.
  - `--auto-reference` — automatically finds the fewest-people / cleanest frames per table from the input video itself.
- **Strict backend JSONL (`--out-events`):** Flushed line-by-line in real time with ONLY Section 2 contract keys (validated against `visitors_monitoring`'s `parse_table_event_line`).
- **Live site notifications (`--out-notifications` and/or `--stream-stdout`):** One NDJSON object per transition with `action` (`occupied` | `emptied_clean` | `emptied_dirty` | `needs_cleaning` | `cleaned` | `review_needed` | `visibility_lost` | `visibility_restored`), `table_id`, `zone`, `seat_count`, `ts_ms`, `state`, `message`, `event_id`, and optional `incident_id` / `duration_ms` / `snapshot_path`.
- **Dirty detection controls:**
  - Global toggle: `--disable-dirty` (or `thresholds.enable_dirty_detection: false`) tracks `occupied` / `clear` / `unknown` only and emits no dirty alerts.
  - Per-table toggle: `--disable-dirty-table T06` (or `tables[].monitor_dirty: false`) disables dirty alerts on specific tables (e.g., permanent condiment stations) while still monitoring occupancy.
  - Runtime override: `TableStateMachine.disable_dirty_status(ts_ms)` cleanly resolves any active cleaning incident (`cleaning_resolved`) and transitions `dirty -> clear`.
- **Live floor snapshot (`--out-live-state`):** Atomically updated JSON (`tables[]` with `dirty_monitoring_enabled`, `open_cleaning_alerts[]`, `recent_notifications[]`) so the web UI can render current occupancy & dirty alerts without replaying the entire log.
- **Offline shift analytics (`--out-analytics`, `--out-heatmap`, optional `--compare-events`):** Generated post-run (not live) with occupancy, turnover, cleaning delays, seating heatmap PNG, multi-case location-issue flags, and a bottom-level `low_attention_seats` summary for clean tables left unoccupied while other tables have guests.
