# Table pipeline contract 1.1 and the cleaning workflow (Stage 8B, 8B.1)

This contract is agreed between the table pipeline (`unoccupied_tables/`, Otabek) and this product (`visitors_monitoring/`). The producer side is in `unoccupied_tables/handoff/INTEGRATION_CONTRACT.md`. Both describe the same version.

The consumer schema stays `"1.0"`. Contract 1.1 adds one event type and optional fields only. Every file written before 1.1 still imports, and keeps its event IDs and meaning, except for the dismissal defect described below.

## 1. Identity

### Camera

| Rule | Detail |
| --- | --- |
| Canonical id | This project's camera id, e.g. `G421` for the MEVA café. The producer's G421 configs now write `"camera_id": "G421"`. |
| Legacy id | `cam_g421` (producer before 1.1). The importer refuses it unless `--camera-alias cam_g421=G421` is given. Event ids, incident ids and timestamps are then unchanged. The stored `camera_id` becomes `G421` and the original is kept in `producer_camera_id`. |
| Other cameras | Ids that are not known aliases pass unchanged (e.g. `hall` for the scripted sample). Cameras are never merged. |
| Staff actions | Must name the canonical camera of the incident's events (`IncidentCameraMismatchError` otherwise). |

### Recording

The producer writes a **run manifest** next to its events, `events.manifest.json` (`--out-manifest`):

```json
{"manifest_version": "1.1", "run_id": "tbl8b_g421_cal_1650_v11", "camera_id": "G421",
 "clip_id": "g421_1650_cafe_lobby",
 "recording": {"media_id": "2018-03-07.16-50-00.16-55-00.school.G421.r13.avi",
               "sha256": "88b21714…6786", "frame_count": 9002, "fps": 30.0,
               "width": 1920, "height": 1072, "duration_ms": 300033},
 "timeline": {"ts_convention": "frame_index", "offset_ms": 0, "sample_fps": 2.0},
 "config": {"file": "g421_1650_cafe_lobby.json", "sha256": "…"},
 "producer": {"package": "delever-vision", "contract_version": "1.1", "detector": "coco_yolo11n"},
 "dirty_monitoring": {"enabled": true, "disabled_tables": ["T06", "T07"]}}
```

`frame_count` and `duration_ms` are null when the producer stopped early (`--max-seconds`). Only a full decode establishes them.

`import_table_events --manifest` checks the following before anything is stored:

- the manifest's run and camera match the events, and no event is later than `duration_ms`;
- **when the run already holds media for that camera** (a visitor export): a manifest is required. Its file name, frame count, frame rate, offset and SHA-256 (when stored) must match, or the file is refused with `RecordingMismatchError`. Events of another recording therefore never join a run;
- a run created by the importer keeps the identity in run metadata `table_recordings.<camera>`, and a later import must carry the same SHA-256.

Measured agreement on the 16:50 G421 recording (Stage 8B): our visitor decoder report and the producer manifest give the same file, 9 002 frames, 300 033 ms span and 30 fps.

### Time

| Item | Convention |
| --- | --- |
| `ts_ms` | `round(frame_index × 1000 / fps)`, frame 0 at 0 ms. This is our decoder timeline for a constant-frame-rate recording, so `offset_ms = 0`. |
| Verified alignment | On both G421 recordings, every frame was compared: 9 002 frames (16:50) and 9 001 (17:20). This project's decoder (`vision.sources.RecordedVideoSource`, `ts_ms = PTS − PTS(frame 0)`) and the producer's frame-index rule give **identical timestamps and identical pixels for every frame**. |
| Pre-1.1 producer | Used OpenCV `CAP_PROP_POS_MSEC` after `read()` without subtracting frame 0's PTS. It is **two frames late (+66/67 ms)**, constant except on the final frame. `import_table_events --legacy-opencv-timeline FPS` moves such a file onto the frame grid. Every legacy `ts_ms` must equal `round((k + 2) × 1000 / fps)` for a frame `k ≥ 0`, or the file is refused. It becomes `round(k × 1000 / fps)`, the original is kept as `producer_ts_ms`, and ids are unchanged. Measured: the corrected Stage 8A 16:50 file equals the 1.1 rerun in all 52 transitions. |
| Sampling | The producer decides at `sample_fps` (2 Hz on G421). Instants are therefore multiples of 500 ms. |
| Decision lag | A state is emitted when the producer *decides*: guests seated 12 s, departure confirmed 25 s after the last seated frame, clear surface confirmed after 6 s, unknown after 2 s (G421 thresholds, unchanged). Contract 1.1 reports the instants these decisions refer to (§3). |

### Inventory

`--camera-config` stores:

- per table: `table_id`, `zone`, `seat_count`, `excluded`, `monitor_dirty`, `table_outline` and `seat_zones`;
- per camera: `clip_id`, `resolution`, `fps_hint` and `sample_fps`. Polygons are in the camera's normalised image coordinates: x right, y down, [0, 1], origin top-left.

- An inventory stored before 8B has only the first four fields. It still matches a config whose core fields agree (`CameraInventory.compatible_with`). Such a run simply has no geometry.
- The API exposes `table_outline`, `seat_zones` and `dirty_monitoring` on every table.
- The frontend draws the polygons on footage when it knows the frame size, from the manifest or the config's `resolution`. Footage of another resolution or length is refused.

### Synchronized table and visitor data

Table events may join a run that already holds visitor data for the same camera only when the recording identity is verified:

- the run has decoder-verified media for the camera;
- the manifest names the same file, frame count, frame rate and offset;
- the SHA-256 matches if stored.

A run with visitor data but no media refuses table events (`RecordingMismatchError`). The run then receives the camera's inventory and `table_recordings` identity **append-only** (`RunRepository.add_camera_metadata`). No stored metadata value is ever replaced. Both producers' events share the run timeline. The UI shows the table workflow and door figures side by side: Manager shows the hall summary plus the door summary; Replay keeps the 40/60 layout with door figures at the playhead. Measured on 16:50 (`ve3_g421_cal_final_full`): 52 table events joined 17 visitor events. Without a manifest, and with the 17:20 manifest, the import was refused.

## 2. Events

| Type | Required | Optional (1.1 additions in bold) |
| --- | --- | --- |
| `table_state` | `table_id`, `state` | `prev_state`, `reason`, `confidence`, `snapshot_path`, **`arrival_ms`** (occupied only), **`departure_ms`** (dirty only) |
| `cleaning_opened` | `incident_id`, `duration_ms` | `reason`, `confidence`, `snapshot_path`, **`dirty_since_ms`** |
| `cleaning_resolved` | `incident_id`, `duration_ms` | `reason`, `confidence`, `snapshot_path`, **`dirty_since_ms`**, **`clear_since_ms`** |
| `review_needed` | `incident_id` | `duration_ms`, `reason`, `confidence`, `snapshot_path`, **`dirty_since_ms`** |
| **`cleaning_dismissed`** | `incident_id`, `duration_ms` | `reason`, `confidence`, `snapshot_path`, `dirty_since_ms` |

All timing fields are run-timeline ms and may not be later than `ts_ms`. `producer_camera_id` and `producer_ts_ms` are set only by the importer (alias, legacy correction); producers are refused if they send them. `clear_since_ms` may not be earlier than `dirty_since_ms`. `departure_ms` is only allowed on a `dirty` state.

**Reasons.** The producer emits `reoccupied_before_clearing`. The frontend's old label key `reoccupied_before_clear` was a typo and is corrected; the illustrative scenario uses the producer's spelling. `dirty_monitoring_disabled` (1.1) and `dirty_disabled_by_system` (pre-1.1) mean "monitoring switched off".

## 3. Incident outcomes (the cleaning state machine)

```
                 table_state dirty (+departure_ms)
 occupied ───────────────────────────────────────► dirty ──(producer alert delay, 60 s observed)──► OPEN
                                                                                                    │
     ┌───────────────────────────────┬───────────────────────────────────┬──────────────────────────┤
     ▼                               ▼                                   ▼                          │
 cleaning_resolved               cleaning_dismissed                  review_needed                  │
 reason sustained_clear_verified or legacy resolved with             (guests seated 20 s            │
 (sustained clear 6 s)           dirty_disabled_by_system             before clearing)              │
     ▼                               ▼                                   ▼                          │
 RESOLVED                        DISMISSED                           REVIEW                         │
 "Cleared"                       "Monitoring disabled"               "Needs review"                 │
 camera_verified = true          camera_verified = false             camera_verified = false        │

 cleaning_resolved with any OTHER or no reason  ──►  UNCONFIRMED  "Needs review" (camera_verified = false)
```

- **Only `sustained_clear_verified` earns camera confirmation.** Any other `cleaning_resolved` reason, or none, is `unconfirmed`. The incident ends, is not counted as a cleaning, needs review, and has the diagnostic code `resolution_without_confirmed_reason`. Example: the Stage 7 synthetic T22 (`synthetic_clear_verified`).
- Exactly one outcome ends an incident. Any later cleaning event for it is kept out with a diagnostic (`event_after_resolution`, `event_after_dismissal`, `event_after_review`, `repeated_review_event`).
- A second `cleaning_opened` for the same incident is ignored (`repeated_opening_event`). The producer opens at most one per dirty episode.
- **Monitoring switched off is never a cleaning.**
  - New producers emit `cleaning_dismissed` plus `table_state dirty→clear` with reason `dirty_monitoring_disabled`.
  - Old ones emitted `cleaning_resolved` with reason `dirty_disabled_by_system`. `is_dismissal` classifies both the same way and adds the `legacy_dismissal_as_resolution` code.
  - The paired clear state does not count as a clearance (`dirty_to_clear` excludes it), and the table is reported `dirty_monitoring: disabled`.
- **Review ends the incident.** The table is no longer blocked, and the incident stays visible as a review record (attention item `cleaning_review`, Manager "Needs review").
- **Camera dropout** (`unknown`) pauses nothing on the consumer side. The dirty episode is *not* restarted: its classification time is the first dirty state before the gap. The time without a view is reported as `unobserved_ms`.

### Staff layer (per replay session)

**Stage 8B.1 (MVP, the default).** The camera finds vacated dirty tables and raises the alert; the employee confirms completion. Camera verification after a completion is switched off (`DELEVER_VISITORS_ENABLE_CAMERA_VERIFICATION=false`, the default; the API reports it at `GET /api/v1/runs/{run_id}/cleaning-workflow`).

| Staff status (MVP) | Business term | Meaning |
| --- | --- | --- |
| `open_unassigned` | Needs cleaning | Alert open, nobody took it |
| `assigned` | In progress | "I'll take it" by one employee (concurrent claims store one) |
| `review_requested` | Needs review | Staff said "Still in use"; the request stays open |
| `completed` | Completed | "Mark as cleaned" by the assignee. The task closes at once (verification `not_required`). Later camera events on the incident (a `cleaning_resolved`, `review_needed` or dismissal) are kept as raw camera facts and never reopen, duplicate or overwrite it. Nothing more is accepted (`already_completed`). |
| `repeat_alert` | Completed (repeat) | A `cleaning_opened` on a table whose dirty episode was already marked cleaned in this session, with no occupied state at or after that completion: the same visit re-raised (e.g. after a dropout or a producer restart). Not a task, not counted, no actions (`repeat_alert`). Any occupancy after the completion makes the next alert a new request. |
| `resolved` | Cleared | The camera confirmed a clear table *before* any employee completion (`camera_only`); counted as `closed_by_camera`, never as a staff completion |
| `reoccupied` | Needs review | `review_needed` before a completion: the assignment ends, later actions refused |
| `dismissed` | Monitoring disabled | Dismissal before a completion: never a cleaning, later actions refused |
| `unconfirmed` | Needs review | Closed by the pipeline without the clearance reason before a completion |

Manager figures (MVP, from the session's stored actions only; averages are means, a missing press leaves the figure unavailable): outstanding requests, completed requests, average response (alert → "I'll take it"), average claim → completion, average alert → completion, completions per employee (unverified demo labels), needs review, monitoring disabled. None is verified physical cleaning time. Repeat alerts are excluded from every figure and counted separately.

**Camera verification switched on** (`DELEVER_VISITORS_ENABLE_CAMERA_VERIFICATION=true`, Stage 7/8B behaviour, kept for future use):

| Staff status | Business term | Meaning |
| --- | --- | --- |
| `open_unassigned` | Needs cleaning | Alert open, nobody took it |
| `assigned` | In progress | "I'll take it" by one employee (concurrent claims store one) |
| `review_requested` | Needs review | Staff said "Still in use"; the incident stays open |
| `staff_completed` | Awaiting verification | "Mark as cleaned" by the assignee; waiting for the camera (or the camera cannot see the table: `unavailable`, the manual completion stands) |
| `verification_review` | Needs review | Marked cleaned, but the camera still sees it dirty/occupied after the grace period (30 s) |
| `resolved` | Cleared | Camera-verified clearance (`verified` after staff, or `camera_only`) |
| `reoccupied` | Needs review | Producer `review_needed`: the assignment ends, later actions are refused (`reoccupied`) |
| `dismissed` | Monitoring disabled | Producer dismissal: the assignment ends, later actions are refused (`monitoring_disabled`) |
| `unconfirmed` | Needs review | Closed without the clearance reason: later actions refused (`closed_unconfirmed`), verification `not_confirmed` |

Actions are refused at or after any outcome (`already_resolved`, `monitoring_disabled`, `reoccupied`, `closed_unconfirmed`). One claim per incident and session: concurrent claims store one (row lock + unique constraint). A staff completion made *before* an outcome is preserved and shown as an unverified manual completion. It is never turned into camera verification. Verification is `verified` only after a `cleaning_resolved`.

**Notifications** (producer `live_notifications.jsonl`): one notification per outcome. A resolution announces `cleaned` once; the accompanying dirty→clear state is not announced again. A dismissal announces `monitoring_disabled`, never `cleaned`. No `(incident, action)` pair is announced twice. The consumer derives everything from events, so these notifications are informative only.

## 4. Business metric definitions

Instants (run timeline):

| Instant | Source | Field |
| --- | --- | --- |
| Guests seated | Producer `arrival_ms`: start of the seated presence that confirmed occupancy (the occupied state is emitted 12 s later). Null for pre-1.1 files and for occupancy present at the first observation | `arrival_at_ms` |
| Customer departure | Producer `departure_ms`: last frame with seated guests before the absence grace. Null for pre-1.1 files and for items left on a table nobody sat at | `departure_at_ms` |
| Dirty classification | Start of the dirty episode covering the alert (the `dirty` table_state), unless it began at the first observation or after a dropout (`dirty_start_observed: false`) | `dirty_since_ms` |
| Alert creation | `cleaning_opened.ts_ms` | `opened_at_ms` |
| Employee acceptance | `acknowledge.recording_ts_ms` (replay session) | `assignment.acknowledged_at_ms` |
| Employee completion | `staff_completed.recording_ts_ms` | `completion.completed_at_ms` |
| Clear surface first seen | Producer `clear_since_ms` (1.1) | `camera_clear_since_ms` |
| Camera clearance confirmation | `cleaning_resolved.ts_ms` | `resolved_at_ms` |
| Incident end | Resolution, dismissal or review | `ended_at_ms` |

Intervals (each reported separately; all are timestamp differences on the replay timeline):

| Interval | Definition | Reported as |
| --- | --- | --- |
| Departure → dirty | `dirty_since_ms − departure_at_ms` (the producer's absence grace, 25 s on G421) | `departure_to_dirty_ms`, workflow `departure_to_dirty` |
| Dirty → alert | `opened_at_ms − dirty_since_ms` (observed starts only) | `dirty_to_open_ms`, workflow `dirty_to_alert` |
| Alert → acceptance | `acknowledged − opened` | workflow `alert_to_claim` |
| Acceptance → completion | `completed − acknowledged`: two button presses | workflow `assignment_to_completion` |
| Completion → camera confirmation | `resolved − completed` (verified only) | workflow `completion_to_verification` |
| Alert → camera confirmation | `resolved − opened` (camera-verified only) | `alert_to_resolution_ms`, workflow `alert_to_ready` |
| Dirty → camera confirmation | `resolved − dirty_since` (observed start, verified only) | `dirty_to_resolution_ms`, workflow `dirty_to_ready` |
| **Occupancy duration** | `departure_at_ms − arrival_at_ms` (both producer instants) | `occupancy_duration_ms`, workflow `occupancy_duration` |
| **Dirty-table duration** | `camera_clear_since_ms − departure_at_ms` (camera-verified only) | `dirty_duration_ms`, workflow `dirty_duration` |
| **Total table turnaround** | `resolved_at_ms − departure_at_ms`: guests leave until the camera confirms the table ready (verified only) | `turnaround_ms`, workflow `turnaround` |
| Unobserved time | `unknown` time between dirty classification (or alert) and the end | `unobserved_ms` |

Business names in the UI:

| UI name | Interval |
| --- | --- |
| Alert response time | Alert → acceptance |
| Employee completion time | Acceptance → completion |
| Camera verification delay | Completion → camera confirmation |
| Guests seated | Occupancy duration |
| Left uncleared | Dirty-table duration |
| Table turnaround | Total table turnaround |

**Exclusions:**

- A value is null, never zero, when an instant it needs is missing: pre-1.1 files, an occupancy already present at the first observation, a dirty start after a dropout. Nulls are left out of statistics.
- Dismissed, reoccupied and unconfirmed incidents never contribute to dirty duration, turnaround, alert→camera or dirty→ready.
- Camera dropouts are not subtracted. They are reported beside the interval (`unobserved_ms`), so an interval spanning them is a wall-time measurement, not an observed one.

**None of these is hands-on cleaning time.** The UI says so wherever they are shown.

Producer durations are stored and shown unchanged, with their own meaning:

- `cleaning_opened.duration_ms`: *observed* dirty time since the departure, with dropouts excluded.
- `cleaning_resolved.duration_ms`: `clear_since_ms − dirty_since_ms`, wall time including dropouts.
- `review_needed` / `cleaning_dismissed` `duration_ms`: `ts_ms − dirty_since_ms`.

The consumer no longer compares them with its own timestamp differences. The former "duration mismatch" diagnostics compared different quantities and fired on every real incident. With 1.1 fields it checks only the producer's internal consistency (`producer_open_duration_inconsistent`, `producer_resolution_duration_inconsistent`).

Counts: `resolved_incidents` (camera-verified), `dismissed_incidents`, `review_incidents` (reoccupied), `unconfirmed_incidents`, `active_incidents` (open = outstanding). Workflow: `outstanding`, `requiring_review` (verification review + still in use + reoccupied), `monitoring_disabled`, `reoccupied`, and completions (staff then camera verified, staff only not verified, camera only).

## 5. Compatibility

| Data | Result |
| --- | --- |
| Pre-1.1 events (`demo1`, `syn_s7_workflow`, Stage 8A outputs) | Import unchanged; ids preserved. `cam_g421` needs the explicit alias. |
| Legacy dismissal (`cleaning_resolved` + `dirty_disabled_by_system`) | Read as a dismissal (fixture `tests/fixtures/stage8b/syn_s8b_producer_e128e89.jsonl`) |
| Stage 7 database (Alembic 0003) | No migration in 8B. Recording identity lives in run metadata JSON; inventories and recordings are added to existing runs append-only. Verified on a copy of the presentation database, including session `rym-judge` |
| Synthetic `syn_s7_workflow` T22 | Was "camera only"; now `unconfirmed`, because its reason is `synthetic_clear_verified` |
| Older API with the new frontend | New fields are optional in the client; the frontend falls back to its own projection |
