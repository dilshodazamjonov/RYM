# Stage 5B.2 API: staff actions, replay sessions, media timing, visitor analytics

Status: see [stage_5b_2_verification.md](stage_5b_2_verification.md). This page extends [analytics.md](analytics.md), whose five Stage 5B.1 routes are unchanged.

## Enabling the backend (feature switch)

All Stage 5B.2 routes are registered only when **`DELEVER_VISITORS_ENABLE_STAGE_5B2=true`**. Without the switch they answer 404, and the 5B.1 routes behave exactly as before. The routes need Alembic revision **0002**, which only adds tables:

```bash
# from visitors_monitoring/, with DELEVER_VISITORS_DATABASE_URL pointing at the target database
uv run --no-sync alembic upgrade head          # 0001 -> 0002, existing rows untouched
DELEVER_VISITORS_ENABLE_STAGE_5B2=true uv run --no-sync python -m delever_visitors.api
```

The API is local development only. There is no authentication. CORS allows `http://localhost:5173` by default (`DELEVER_VISITORS_CORS_ALLOWED_ORIGINS`), with methods GET, POST, PATCH and OPTIONS.

## 1. Replay sessions

Every staff action belongs to a **replay session**: one shared demo replay of one run. All clients that should see the same assignments use the same `session_id`. Ordinary analytics never include actions.

* **Start a fresh session** (it starts clean):

  ```http
  POST /api/v1/runs/demo1/replay-sessions
  {"label": "staff demo"}
  → 201 {"session": {"session_id": "rs_1f0c…", "run_id": "demo1", "label": "staff demo", "created_at": "…Z"}, "created": true, "action_count": 0}
  ```

* **Join or reload a session** on any client. Its actions are restored:

  ```http
  POST /api/v1/runs/demo1/replay-sessions
  {"session_id": "rs_1f0c…"}
  → 200 {"session": {…}, "created": false, "action_count": 1}
  ```

  You can also choose a readable id up front, such as `{"session_id": "demo-2026-12-19-a"}`. Ids match `[A-Za-z0-9_.:-]{1,64}`. An id that belongs to another run returns 409 `replay_session_conflict`.

* **Read a session:** `GET /api/v1/runs/{run_id}/replay-sessions/{session_id}` → `{session, created: false, action_count}`. An unknown session returns 404 `replay_session_not_found`.

Keep the `session_id` in the URL or local storage so that a reload restores the session.

## 2. Staff actions on cleaning incidents

```http
POST /api/v1/runs/{run_id}/incidents/{incident_id}/actions
{
  "session_id": "rs_1f0c…",
  "camera_id": "hall",
  "action_type": "acknowledge",          // "I'll take it"; or "still_in_use" ("Still in use")
  "actor_id": "staff-aziz",              // unverified demo label
  "recording_ts_ms": 80000,              // the playhead when the button was pressed
  "idempotency_key": "6f1d…",            // new random key per button press, reused on retry
  "note": "optional, ≤500 chars"
}
```

| Response | When |
| --- | --- |
| **201** `ActionResult` | Stored |
| **200** `ActionResult` with `replayed: true` | Retry with the same `idempotency_key` and identical payload. Nothing new is stored. |
| 409 `idempotency_conflict` | Same key, different payload |
| 409 `invalid_incident_action`, `details.reason` = `not_open` | No `cleaning_opened` at or before `recording_ts_ms`. `details.opened_at_ms` is included. |
| 409 `invalid_incident_action`, reason `already_resolved` | `cleaning_resolved` at or before `recording_ts_ms` |
| 409 `invalid_incident_action`, reason `already_claimed` / `review_already_requested` | That action type already exists for this incident in this session. `details` names the first `action_id`, `actor_id` and `recording_ts_ms`. |
| 409 `invalid_incident_action`, reason `out_of_order` | A later action already exists for this incident. Start a new session to replay from an earlier time. |
| 404 `incident_not_found` / `replay_session_not_found` / `run_not_found` | Unknown incident, session or run |
| 422 `incident_camera_mismatch` | The incident exists, but not on `camera_id`. `details.cameras` lists its cameras. |
| 422 `validation_error` | Malformed body |

`ActionResult` = `{action, replayed, state}`:

* **`action`** contains:
  * `action_id` (server generated) and `idempotency_key`;
  * `session_id`, `run_id`, `camera_id` and `incident_id`;
  * **`table_id`**, derived from the incident's own events, never sent by the client;
  * `action_type`, `actor_id`, `actor_verified: false` and `note`;
  * **`recording_ts_ms`**: replay time;
  * **`created_at`**: server time, UTC.
* **`state`** is the incident state (below) at the action's `recording_ts_ms`.

Rules:

* Neither action resolves the incident or marks a table clean. Only the table pipeline's `cleaning_resolved` does, and the camera events are never changed.
* All actions of a session are serialised by a database row lock. Two competing claims always produce one 201 and one 409, whatever the timing.
* GET requests, polling and seeking never create actions. No notification is sent.

### Incident state in a session

```http
GET /api/v1/runs/demo1/incidents/inc_T04_76000_d086020f/actions?session_id=rs_1f0c…&camera_id=hall&as_of_ms=90000
```

```json
{"session_id": "…", "run_id": "demo1", "camera_id": "hall", "incident_id": "inc_T04_76000_d086020f",
 "table_id": "T04", "as_of_ms": 90000, "staff_status": "assigned",
 "opened_at_ms": 76000, "resolved_at_ms": null, "producer_review_at_ms": null,
 "elapsed_since_open_ms": 14000,
 "assignment": {"action_id": "…", "actor_id": "staff-A", "actor_verified": false, "acknowledged_at_ms": 80000},
 "staff_review": null, "history": [{…action…}], "hidden_later_actions": 0}
```

| Field | Meaning |
| --- | --- |
| `staff_status` | `not_open` / `open_unassigned` / `assigned` / `review_requested` / `resolved`. Review covers the staff `still_in_use` action and the producer's `review_needed`. |
| `elapsed_since_open_ms` | `as_of_ms − opened_at_ms` while open: the time since the alert opened. It is **not** a hands-on cleaning time. |
| `history` | Actions with `recording_ts_ms <= as_of_ms`, oldest first |
| `hidden_later_actions` | Actions recorded after `as_of_ms`, which are hidden after a rewind. They are never deleted. |

### Staff board (one request per refresh)

```http
GET /api/v1/runs/demo1/replay-sessions/{session_id}/incidents?as_of_ms=90000[&camera_id=hall][&status=open]
```

The response is `{session_id, run_id, camera_id, timeline, performance, incidents: [{incident, staff_status, assignment, staff_review, visible_actions, hidden_later_actions}], actor_note}`:

* `incident` is exactly the 5B.1 `CleaningIncident` at `as_of_ms`;
* `performance` is the camera-event cleaning performance, unchanged by actions.

Suggested polling: the board on seek and pause, and about every 1–2 s during playback. Never poll per frame.

## 3. Units and conventions

* Every `*_ms` value is recording-timeline milliseconds and is independent of playback speed.
* `created_at` is server UTC time.
* Inclusive instants: a response at `as_of_ms = T` includes everything at `T`.
* Errors keep the `{"error": {"code", "message", "details"}}` shape.

## 4. Media timing

```http
GET /api/v1/runs/ve3_g421_cal_final_full/media
→ {"run_id": "ve3_g421_cal_final_full", "run_duration_ms": 300033,
   "cameras": [{"camera_id": "G421", "media_id": "2018-03-07.16-50-00.16-55-00.school.G421.r13.avi",
                "duration_ms": 300033, "duration_verified": true, "offset_ms": 0,
                "coverage_start_ms": 0, "coverage_end_ms": 300000, "frame_count": 9002, "nominal_fps": 30.0,
                "source": {"kind": "decoder_report", "report_run_id": "g421_cal_trk_final_full", …}}],
   "offset_rule": "media_position_ms = ts_ms - offset_ms"}
```

* **Offset sign.** `media_position_ms = ts_ms − offset_ms`. For this project's recordings the run timeline is the decoder timeline (`ts_ms = PTS − PTS(first frame)`), so `offset_ms = 0`. A source whose first frame is not at 0 is refused rather than given an invented offset.
* **`duration_ms`** is the verified decoded span: the timestamp of the last frame relative to the first. It is set only from a decoder report that read the file to its end with a frame count consistent with the container. The container's own `reported_duration_ms` (300 067) is shown in `source`, but it is not trusted. When `duration_ms` is verified, the run's `duration_ms` is set to it, so the analytics default instant becomes 300 033 (`as_of_source: "run_duration"`).
* **Partial decodes** have `duration_ms: null` and `duration_verified: false`. Only `coverage_*` is stored.
* **Coverage** is the processed span. Visitor metrics exist only inside it, and after it `current_waiting` is null with a reason.
* **Without media** (Otabek's `demo1`/`hall` sample has no clip in the repository), `cameras` is `[]`. The 5B.1 timeline keeps the latest-event fallback. For stream endpoints without a duration, the default instant is the export's processed end (`as_of_source: "processed_coverage"`).
* `media_id` is a file name only. The API exposes no paths and no file-reading endpoint. Map `media_id` to a local video URL in the frontend.

## 5. Importing Stage 4B outputs

```bash
uv run --no-sync python -m delever_visitors.cli.import_visitor_events \
  outputs/visitor_events/ve3_g421_cal_final_full/G421/events.jsonl \
  --run-id ve3_g421_cal_final_full --create-run --with-streams \
  --media-report outputs/reports/g421_cal_trk_final_full/G421.json
```

* Without `--with-streams` or `--media-report`, the command imports events only, exactly as in 5B.1.
* `--with-streams` also imports `sessions.jsonl`, `zone_interactions.jsonl`, `queue_samples.jsonl` and `spatial_observations.jsonl`. Each stream is optional, and a missing stream makes only its own metrics unavailable.
* Every record is validated before anything is written: schema 1.0, run and camera matching `report.json`, bounds within the processed coverage, references from stays and bins to sessions, and the spatial weight bound. Errors name `file:line`.
* Events, streams and media are written in **one transaction**. Rows are deduplicated on the producer's keys, and an identical re-import adds 0 rows.
* A changed record, or a stream re-imported with a different SHA-256, is a 409-class error (`visitor_stream_conflict`, `run_media_conflict`) and nothing is written.
* An existing event-only run gains its streams without duplicating events.
* Two producer details are preserved:
  * Queue samples may repeat an instant: Stage 4B writes a forced closing sample at the final timestamp. Both rows are kept with `seq` 0 and 1, and analytics use `seq` 0.
  * A spatial bin is split when the track's session changes, so the key is `(track_id, bin_start_ts_ms, session_id or "")`.

## 6. Queue

```http
GET /api/v1/runs/{run_id}/analytics/queue?as_of_ms=180000&bucket_ms=30000[&camera_id=G421]
```

Each entry of `zones[]` reports the following:

| Field | Meaning |
| --- | --- |
| `current_waiting`, `current_candidates` | Sample at or before `as_of_ms`, valid for `sample_interval_ms` (1 s). `null` with `current_reason` inside a gap or after the coverage. |
| `peak_waiting`, `peak_waiting_at_ms` | Over the samples up to `as_of_ms` |
| `mean_waiting` | Time-weighted over **covered** time only. Gaps are excluded, not counted as zero. |
| `covered_ms`, `coverage_pct`, `gap_ms` | Observation coverage of the queue samples |
| `completed_waits` | Dwell of confirmed-waiting stays that observably left the queue area and whose end was decided by `as_of_ms`. Includes the sample size. |
| `wait_exclusions` | `in_progress`, `ended_without_leaving` (loss, gap or recording end) and `started_at_recording_start` (start unobserved) |
| `outcomes`, `queue_to_counter_transitions` | Outcomes decided by `as_of_ms`. `reached_service` is a queue-to-counter transition, not a purchase. |
| `buckets[]` | Same bucket rules as 5B.1: half-open buckets, the last closed at `as_of_ms`. Each has `mean_waiting` (null without coverage), `max_waiting`, `mean_candidates` and `covered_ms`. |

`queue_abandonment` is always in `unavailable_metrics`: leaving the queue polygon is not leaving the venue.

## 7. Sessions, zones and journeys

```http
GET /api/v1/runs/{run_id}/analytics/journeys?as_of_ms=180000[&camera_id=G421]
```

* **`counter_interactions`** and **`counter_tracker_identities`** count qualified counter stays: observed contact, not purchases.
* **`zones[]`** reports, per zone:
  * `qualified_stays`, `active_stays`, `tracker_identities`;
  * `dwell_ms_total`, clipped to `as_of_ms`;
  * `completed_stays` statistics.
* **`journeys`** reports:
  * `sessions_started` and `sessions_active` (tracker sessions, not people);
  * `sessions_ended_by_reason`, counting only ends the producer could decide by `as_of_ms`;
  * `origins`;
  * `completed_journeys`: a confirmed entry and exit at counting gates, with the exit decided by `as_of_ms`;
  * `completed_journey_duration`;
  * the counter interaction rate (with, without, assessable).
* **`journey_patterns`** are the final journey strings. They are given only at or after the end of the processed coverage; earlier they appear in `unavailable_metrics`.

**No future leakage.** A stay counts from its qualification time, `start + min_dwell_ms` (3 000 ms for the counter, 2 000 ms otherwise). Its dwell is clipped to the playhead. An end, outcome or completion counts only once the producer could decide it: exit hold, gap limit, track retention, crossing completion, or the end of coverage. Every threshold comes from the export's own effective configuration, and a missing threshold makes the metric unavailable rather than guessed.

In the real G421 exports there are **0 completed journeys**: no session has a confirmed entry and exit at the counting gate. So `completed_journeys: 0`, `completed_journey_duration` is all null, and `counter_interaction_rate` is null with `counter_interaction_rate_reason`. Positive cases are covered by the labelled synthetic fixture.

## 8. Movement heatmap

```http
GET /api/v1/runs/{run_id}/analytics/heatmap?as_of_ms=180000&from_ms=0&grid_w=32&grid_h=18[&camera_id=G421]
```

* **Grid.** `grid_w` and `grid_h` are each 4–96 (default 32×18). `cells[row][col]` holds person-seconds. The coordinates are normalised image coordinates with the origin at the top left, x left to right and y top to bottom. `col = min(floor(x·W), W−1)` and `row = min(floor(y·H), H−1)`, so x = 1.0 or y = 1.0 falls in the last cell.
* **Mass.** Each cell holds the time-weighted observed person-seconds of Stage 4B's reliable floor points. Predicted, clipped, occluded and unstable positions are excluded by the producer. `weight_ms` is 0 after a gap, so no dwell accumulates through gaps.
* **Window.** A bin is included only when `from_ms ≤ bin_start` and `bin_end ≤ as_of_ms`. That allows up to one bin (1 s) of lag but never future data. `included_until_ms` reports the effective end.
* **Mass check.** `mass_check` compares the grid total with an independent SQL sum of the eligible bin weights; `equal` was true in every verified request. The aggregation runs in SQL, and raw spatial rows are never loaded.
* **Interpretation.** These are tracker identities, not unique people, and not table utilisation.

## 9. Examples and handoff

* **Real responses.** `outputs/analytics/stage_5b_2/examples/` holds sanitised real HTTP responses: session, actions, retry, errors, board, rewind, queue, journeys, heatmap and media.
* **Reproduce.** `outputs/analytics/stage_5b_2/scripts/verify_live.py` (two clients, restart, reconciliation), `two_browser_contexts.mjs` and `benchmark.py`.
* **API base.** The verification API ran at `http://127.0.0.1:8766`. A normal deployment runs on `http://127.0.0.1:8000`, in which case a Vite proxy or `VITE_API_BASE` points there.

### Question for Otabek (not sent)

Per `INTEGRATION_CONTRACT.md`, `cleaning_opened` "includes `duration_ms`" and `cleaning_resolved` "includes total `duration_ms`", but the contract does not say when those durations start. For T04 in the sample:

| Event | Producer `duration_ms` | `ts_ms − dirty_ts_ms` |
| --- | --- | --- |
| `cleaning_opened` | 60 000 | 76 000 − 31 000 = 45 000 |
| `cleaning_resolved` | 98 000 | 119 000 − 31 000 = 88 000 |

> Do both `duration_ms` values start before the `dirty` classification (for example when the guests left), and is that the same start for both?

Until he answers, the backend reports both values side by side and flags the difference as a diagnostic.
