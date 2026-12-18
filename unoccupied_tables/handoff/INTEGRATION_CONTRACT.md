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
