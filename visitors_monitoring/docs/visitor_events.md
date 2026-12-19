# Visitor events (Stage 4B)

Stage 4B turns anonymous Stage 4A tracks into visitor intelligence:

* directional entries and exits;
* visitor sessions;
* zone stays;
* queue waiting;
* counter interactions;
* customer journeys;
* heatmap-ready spatial data.

It runs on tracking JSONL alone. PyTorch, YOLO, a GPU, a database, FastAPI and video are not needed; video is used only for the optional verification render.

Code: `src/delever_visitors/vision/visitor_events/`. Tests: `tests/unit/test_visitor_events_*.py`. Measured results: [stage_4b_verification.md](stage_4b_verification.md).

## Architecture

```text
tracks/<run>/<cam>.jsonl  (TrackedFrameRecord, Stage 4A public contract)
  -> export.read_tracking_records   validated line by line, partial/failed inputs refused
  -> engine.VisitorEventEngine      one instance per run and camera, streaming
       observation filter           confirmed only; predicted ignored; tentative buffered
       reliability                  clipped / occluded / unstable boxes give no floor point
       crossings.GateTracker        two-line doorway state machine per track and gate
       sessions                     one session per tracker identity and visit
       zone visits                  debounced polygon membership, dwell, qualification
       queue heuristic              sustained slow presence in the queue area
       spatial bins                 time-weighted reliable floor positions
  -> export.OutputWriters           JSONL files, report.json (atomic directory rename)
  -> annotate (optional)            verification MP4; decodes video, never runs YOLO/ByteTrack
```

| Module | Responsibility |
| --- | --- |
| `geometry.py` | Point-in-polygon with boundary tolerance, signed distance, finite segment crossing, polygon area/simplicity, convex hull. Pure Python. |
| `config.py` | `CameraConfig` JSON schema and validation. Holds every coordinate and threshold. |
| `crossings.py` | `LineSide` (hysteresis side of one finite line) and `GateTracker` (entry/exit sequence). |
| `engine.py` | Sessions, zones, queue, spatial aggregation, metrics, display state. |
| `records.py` | Versioned analytical output models (schema 1.0); these are not backend events. |
| `export.py` | Input checks, output directory, writers, report. |
| `annotate.py` | Verification video. |
| `cli.py`, `__main__.py` | `validate-config`, `process`, `summarize`, `annotate`. |
| `synthetic.py` | Builds synthetic trajectories into valid tracking records, for tests and demos only. |
| `errors.py` | Stage errors (`core/errors.py` was read-only during the parallel work). |

Importing the package loads no OpenCV, NumPy, PyTorch, Ultralytics, SQLAlchemy or FastAPI; a test checks this. Business logic has no file, CLI or rendering code.

## Coordinates

These are the normalised image coordinates of `domain.observations`:

* origin at the top-left corner;
* x grows to the right, y grows downwards;
* both are in [0, 1];
* points are `[x, y]`.

The floor-contact point is the box's `bottom_center` from the tracking record. No undistortion is applied: the wide-angle image is used as is, so distances and speeds are in image units, not metres.

## Camera configuration

Runtime files live in `config/cameras/visitor_events/<camera_id>.json`. The synthetic test camera is the complete reference: `tests/fixtures/visitor_events/synthetic_camera.json`.

```json
{"schema_version": "1.0", "camera_id": "G421", "status": "draft",
 "geometry_source": "config/cameras/drafts/G421_geometry.json (visual review of grid stills)",
 "frame_width": 1920, "frame_height": 1072,
 "gates": [{"gate_id": "...", "threshold": [[x, y], [x, y]], "interior": [[x, y], [x, y]],
            "enabled": true, "counting": false}],
 "zones": [{"zone_id": "...", "kind": "counter", "polygon": [[x, y], ...],
            "min_dwell_ms": 3000, "accept_clipped": true}],
 "thresholds": {"crossing": {}, "zones": {}, "queue": {}, "sessions": {},
                "reliability": {}, "spatial": {}}}
```

* **Gates.**
  * `threshold` is the physical door threshold. `interior` is a confirmation line a short way inside the room.
  * The inside is derived: it is the side of the threshold on which the interior line lies. Both interior endpoints must lie strictly on that side, and the lines must not touch.
  * `enabled: false` ignores a gate.
  * `counting: true` makes its confirmed crossings count in totals and produce `entered`/`exited` events. Non-counting gates still record confirmed crossings in `crossings.jsonl`. Sessions remember the gate, but these visits are not "complete".
* **Zone kinds.**
  * `counter`: the customer side of the service counter.
  * `queue`: a candidate area only.
  * `coffee`, `seating`, `lounge`, `other`: business zones.
  * `occlusion`: floor points inside it are unreliable (for example the foreground sign).
  * `exterior`: outside the room, for example seen through glass. No session opens there.
* **Per-zone overrides.** `enter_ms`, `exit_ms` and `min_dwell_ms` can be set per zone.
* **`accept_clipped`** (default false). Edge-truncated boxes whose bottom-centre falls in the zone count as presence evidence for that zone only, never for crossings, other zones or density. It exists for the G421 counter, which sits at the bottom-left image edge, where customers' feet are out of frame (see the verification report).
* **Validation.** The loader checks:
  * identifiers and coordinate bounds;
  * at least 3 points per polygon, no repeated points, non-zero area, no self-intersection;
  * non-degenerate lines;
  * unique gate and zone IDs, in one shared namespace because both appear as `zone_id` on events;
  * that thresholds are integer milliseconds and mutually consistent;
  * frame-size consistency;
  * unknown fields.

  At run time, records of another camera or tracking run are rejected.

### G421 and G420 (runtime configurations)

The geometry drafts were supplied by the user and stored unchanged:
`config/cameras/drafts/G421_geometry.json` (SHA-256 `fc579c00…`) and `G420_geometry.json` (`2f919ef3…`).
`config/cameras/visitor_events/G421.json` and `G420.json` were generated from them programmatically, with every coordinate copied verbatim. **No coordinate was adjusted during calibration** (see the verification report).

| Camera | Gates | Zones (kind) | Notes |
| --- | --- | --- | --- |
| G421 | `glass_right` **counting**; `glass_middle`, `glass_far` enabled, not counting (diagnostic) | `counter` (counter, `min_dwell_ms` 3000, `accept_clipped`), `queue` (queue), `coffee` (coffee), `tables` (seating), `lounge` (lounge), `sign` (occlusion) | The upper-left wooden doors have no gate. Totals are **monitored-door entries/exits (`glass_right`)**, not total venue visitors. |
| G420 | `left_pair`, `right_pair`, both enabled, **not counting** | `matL`, `matR` (other, diagnostic), `railL`, `railR` (occlusion) | Separate stairwell scenario: crossings only in `crossings.jsonl` and the report's `crossings_by_gate`. G420 produces no `entered`/`exited` events and is never part of café metrics. |

**Orientation**, checked mathematically and visually. For every gate, both interior endpoints lie on the positive side of the threshold (+0.04 to +0.09 image units), so the derived inside is the room side. In G421 the inward normals point from the glass doors into the café. In G420 they point from the doors onto the landing, so a G420 "exit" means leaving through the doors. The threshold lines lie on the base of the doors in both views. Overlays: `outputs/visitor_events/ve1_contact_sheets/` and the annotated videos.

Experiment-only configurations in the same folder:

* `G421.ab_no_clipped.json` is identical to `G421.json` except `accept_clipped: false` on the counter. It is the A/B variant and is not for production.
* `G421.contract_check.json` and `G420.contract_check.json` are the geometry-free contract checks from before the drafts existed.

## Observation filter and reliability

* **Predicted** positions (`position_source: "predicted"`) are ignored and counted in the report.
* **Tentative** observations are buffered per track (at most `max_tentative_buffer`). They are replayed as evidence when the track is confirmed, and dropped if it never is.
* An observation has no floor point when:
  * **clipped**: the box touches the left, right or bottom edge (within `edge_margin` 0.004), so the feet are out of frame;
  * **occluded**: the bottom-centre is inside an `occlusion` zone;
  * **unstable**: the box height changed by more than `max_height_ratio` (1.35) against the track's reference height. Stage 4A measured detector boxes switching between upper-body and full boxes on G421, which moves the bottom-centre by 0.5–1.2 box heights in 100 ms. A new size held for `unstable_reset_ms` (1500 ms) becomes the reference.

  Such observations keep the track and session alive. They never move a person across a line or into or out of a zone, except for `accept_clipped` zones.

## Crossing rules

Entry means the threshold is crossed inward, then the interior line inward. Exit means the interior line outward, then the threshold outward.

* **Sides.** A line side is taken only when the point is more than `hysteresis` (0.006) from the line. Jitter inside the band changes nothing. An optional `hysteresis_box_fraction` (default 0, disabled) widens the band to a fraction of the box height. Calibration showed that a wider band cannot separate the one false G420 crossing from real G421/G420 crossings, which are equally shallow; see the verification report.
* **Finite lines.** A side flip counts as a crossing only if the movement from the last point on the old side passes through the finite segment, lengthened by `endpoint_tolerance` (0.01). Walking around the end of a door, or parallel to it, is not a crossing.
* **First position.** A track's first position only initialises the sides. Track creation and track disappearance never cause crossings.
* **Turning back.** Threshold in and then out again (or the reverse for exits) aborts the sequence and is counted as a diagnostic.
* **Uncertain candidates.** These are written to `crossings.jsonl` with `status: "uncertain"` and a reason, and are excluded from every total:
  * `observation_gap`: the evidence spans a gap longer than `max_step_gap_ms` (1500 ms);
  * `slow_completion`: the sequence took longer than `max_completion_ms` (10 s);
  * `first_seen_in_doorway`: the track started between the lines (at most once per track);
  * `no_interior_crossing`: the threshold was crossed outward by a track that was in the room, without the interior line before it;
  * `track_ended_in_doorway` or `recording_ended_in_doorway`: an unfinished sequence.
* **No global cooldown.** Every track has its own state, so several people can enter together. A genuine re-entry after a confirmed exit is counted again.
* **Event time.** The event `ts_ms` is the first observation past the first line of the sequence. Because the event is emitted when the second line is crossed, `events.jsonl` is in emission order, not strictly in `ts_ms` order; the backend orders by `(ts_ms, event_id)`.

## Session lifecycle

A session belongs to one tracker identity. Sessions are never merged across tracks: there is no re-identification, face or appearance matching. Session IDs are `<track_id>.s<n>`.

| `origin` | Meaning |
| --- | --- |
| `present_at_start` | First observed within `start_grace_ms` (1 s) of the first record. Never generates an entry, but takes part in zone analytics. |
| `confirmed_entry` | Confirmed entry crossing (`entry_counted` says whether the gate counts). |
| `uncertain_entry` | An uncertain entry candidate opened or labelled the session. |
| `appeared` | First observed mid-recording inside the room without crossing evidence (fragmentation, occlusion, an unconfigured door). |

| `end` | Meaning |
| --- | --- |
| `confirmed_exit` | Confirmed exit crossing. The track counts as outside until it enters again. |
| `uncertain_exit` | An uncertain exit candidate was the last word. Later room activity clears it. |
| `track_lost` | Not observed for `track_retention_ms` (5 s, above the tracker's 3 s). This is **not** a departure. |
| `recording_ended` | Still open at the end of the input: incomplete. |
| `reentered` | A new confirmed entry by the same track found the session already in the room. |

* **Upgrade.** A session without inside evidence (no entry, no qualifying zone stay), for example someone first seen outside the door, is upgraded to `confirmed_entry` when it enters.
* **Complete.** A session is `complete` only with a confirmed entry *and* a confirmed exit at counting gates. Only complete sessions have `visit_duration_ms` (exit − entry).
* **Observability.** `reliable_coverage` is the share of the session's observed span bridged by reliable observations (gaps up to `max_gap_ms`). `max_reliable_gap_ms` includes the trailing gap. Observability is `sufficient` when the coverage is at least 0.6 and the largest gap is at most `max_unobserved_gap_ms` (3 s). A longer gap could hide a counter visit.
* **`uncertainty_reasons`.** Lists why a session is not a clean observation:
  * `present_at_start`, `no_entry_observed`, `no_exit_observed`;
  * `track_lost`, `recording_ended`, `insufficient_observation`;
  * `uncertain_entry`, `uncertain_exit`;
  * `entry_gate_not_counting`, `exit_gate_not_counting`.

## Zones

Each session has an independent visit state per business zone, so **overlapping zones** each get their own interaction (a lounge inside a seating area gives both). The states are `out → entering → in ⇄ leaving → out`:

* **Entering.** The visit starts after continuous presence for `enter_ms` (600 ms); its start time is the first in-zone observation.
* **Leaving.** The visit ends after continuous absence for `exit_ms` (1000 ms); its end time is the first out-of-zone observation. Shorter excursions (boundary oscillation) are absorbed.
* **Qualification.** A stay qualifies once its dwell reaches `min_dwell_ms` (default 2000 ms; counter 3000 ms in the recommended G421 setup). Shorter stays are transient and only counted in the report. Only qualifying stays are written and added to the journey.
* **Gaps.**
  * Each visit measures gaps from its own last evaluation.
  * A gap above `max_gap_ms` (1500 ms) ends the visit at the last in-zone time with `end_reason: "unobserved"` and `complete: false`; no dwell accumulates across it.
  * Irregular frame intervals are handled by using `ts_ms` deltas everywhere.
* **End reasons.** Visits closed by the session get `session_exit`, `track_lost`, `recording_ended` or `session_closed`. Only `left_zone` is `complete`.
* **Quality.** Visits with any unreliable sample are `quality: "degraded"`.
* **Recording granularity.** No per-frame records: one record per qualifying stay.

## Queue heuristic

Presence in the queue polygon alone is not waiting, because the polygon overlaps a walkway.

* **Candidate.** A qualifying stay in a `queue` zone.
* **Speed.** It is the displacement over the last `speed_window_ms` (1.5 s) divided by the elapsed time, and is computed only when the window is at least half full.
* **Confirmed waiting.** Slow time (speed ≤ `max_wait_speed`, 0.04 image units/s) accumulated inside the queue area reaches `min_slow_ms` (5 s). Stationary people qualify, and so do slowly advancing ones (about 0.01/s). Walkers at around 0.1/s do not. Reaching the counter is not required.
* **Connected to the counter** (`max_chain_gap`, 0.15; null disables it). Slow time only counts while the person's last in-queue floor point is within 0.15 of a counter polygon, or within 0.15 of another queue member that is linked (a chain built each processed frame). Added after G421 calibration: a man standing beside the entrance inside the broad drafted queue polygon (31.7–56.8 s, 0.29 from the real line) was counted as waiting. The rule is applied only when a counter zone exists.
* **Outcome**, decided when the queue stay ends:
  * `reached_service`: a qualifying counter interaction starts after the queue stay began, within `service_link_ms` (5 s) of leaving the queue area;
  * `left_queue_area`: the person is still observed after that window with no counter interaction, or exited through a gate. This is not "left the restaurant";
  * `unknown`: the stay or session ended by a gap, a lost track or the recording end.
* **Progress.** `progress_toward_counter` (start distance minus end distance to the first counter zone's centroid) is recorded as a diagnostic.
* **Queue length.** The current length is the number of linked sessions in confirmed waiting. `queue_samples.jsonl` writes candidates and waiting per queue zone on a `sample_interval_ms` (1 s) recording-time grid. The report holds:
  * the peak and its time;
  * `mean_waiting_time_weighted`: the waiting count integrated over processed time, with gaps capped at `max_gap_ms`;
  * the outcome counts;
  * the observed wait durations of complete waiting stays only. Incomplete stays are never given a zero or partial waiting time.

The values are uncalibrated starting points, chosen as follows:

* 5 s of slow time separates waiting from pausing;
* 0.04/s is about a tenth of a slow walk across the frame;
* 1.5 s windows smooth detector jitter at 5–10 FPS.

Calibrate them only on the calibration recording against labelled examples.

## Customer journeys and metrics

A journey is the actual chronological sequence:

* an origin token: `entry`, `entry?`, `present_at_start` or `appeared`;
* the kinds of the qualifying zone stays, with consecutive repeats collapsed;
* an end token: `exit`, `exit?`, `lost` or `recording_ended`.

Example: `entry>queue>counter>coffee>exit`. No sequence is mandatory.

| Report field | Definition |
| --- | --- |
| `confirmed_entries` / `confirmed_exits` | Confirmed crossings of counting gates (= `entered`/`exited` events). |
| `uncertain_*_candidates` | Uncertain candidates by reason; never counted. |
| `completed_visits` | Sessions with confirmed entry and exit at counting gates. |
| `completed_visits_with/without_counter_interaction` | Of those, with/without a qualifying counter stay. |
| `incomplete_sessions` | All other sessions. |
| `completed_visits_assessable` | Completed and sufficiently observed. |
| `observed_counter_interaction_rate` | numerator = assessable completed visits with a counter interaction; denominator = assessable completed visits. Both are written explicitly; `value` is null when the denominator is 0. |
| `potentially_unserved_departures` | Assessable completed visits without an observed counter interaction (session IDs listed). |
| `crossings_by_gate` | `<gate>:<entry|exit>:<confirmed|uncertain>` counts, including non-counting gates. |
| `scope` | States that totals are monitored-door counts at the listed counting gates. |

Incomplete and not-assessable visits are excluded from the rate. **A counter interaction is not a purchase, and a visit without one is not proof of no purchase.** None of these figures is a verified purchase, a lost sale or a conversion rate.

## Spatial observations (heatmap-ready)

`spatial_observations.jsonl` holds one record per track and `bin_ms` (1 s) bin of reliable observed floor points:

* the mean position;
* `weight_ms`: each observation represents the time since the track's previous reliable observation, capped at `max_weight_ms` (1 s). It is 0 after a gap above `max_gap_ms`. Totals are therefore frame-rate invariant: the same walk at 5 and 10 FPS gives the same person-seconds, as a test checks;
* the number of samples;
* the zones containing the mean point;
* `session_id`, null outside sessions (for example in the exterior or after an exit).

Predicted, clipped, occluded and unstable positions are excluded. Low traffic at a seat is not interpreted here; that belongs to the analytics stage.

## Outputs

Outputs go to `outputs/visitor_events/<run_id>/<camera_id>/`. They are written to `<camera_id>.partial/` and renamed when complete. An existing directory is refused without `--overwrite`, and a failed run leaves only the partial directory with a `failed` report.

| File | Content |
| --- | --- |
| `events.jsonl` | Existing domain events, schema 1.0, `source: visitor_pipeline`: `entered`/`exited` (`zone_id` = gate), `cashier_visited` (`zone_id` = counter zone, `ts_ms` = stay start), `track_lost` (only for sessions with a counted entry that end lost). IDs come from `make_visitor_event_id`, so `(run_id, event_id)` deduplication works unchanged. |
| `crossings.jsonl` | `GateCrossingRecord` for every confirmed or uncertain decision, with `counted` and the `event_id` when one was emitted. |
| `sessions.jsonl` | `SessionRecord` (fields above). |
| `zone_interactions.jsonl` | `ZoneInteractionRecord`. Queue stays carry `queue_status`, `queue_outcome`, `slow_ms` and `progress_toward_counter`. |
| `spatial_observations.jsonl` | `SpatialObservation`. |
| `queue_samples.jsonl` | `QueueSample`. |
| `report.json` | Status; input provenance (path, SHA-256, tracking report status and parameters, tracking run); effective configuration; output line counts; all counts and rates; queue summary; duration distributions; processing and gate diagnostics; interpretation; warnings. |
| `annotated.mp4` | Optional, with `process --video`. |

The same input and configuration give byte-identical JSONL files (tested). Only the report's wall-clock fields differ.

## CLI

```bash
uv run --no-sync python -m delever_visitors.vision.visitor_events validate-config --config config/cameras/visitor_events/G421.json
```

```bash
uv run --no-sync python -m delever_visitors.vision.visitor_events process --tracks outputs/tracks/<tracking_run>/G421.jsonl --config config/cameras/visitor_events/G421.json --run-id <new_run_id> [--video <recording>] [--output-dir DIR] [--overwrite] [--allow-unverified-input]
```

```bash
uv run --no-sync python -m delever_visitors.vision.visitor_events summarize --run-id <run_id> --camera-id G421
```

```bash
uv run --no-sync python -m delever_visitors.vision.visitor_events annotate --tracks <tracks.jsonl> --config <config.json> --video <recording> --run-id <run_id> --output <file.mp4>
```

* **Input checks.** `process` refuses `.partial` files, summary files, and tracking files whose `reports/<run>/<cam>.tracking.json` is missing or not `completed`, unless `--allow-unverified-input` is given.
* **Exit codes.** 0 ok, 2 usage, 3 invalid input or configuration, 4 output exists.
* **Annotation.** The renderer replays the same tracks through a fresh engine, so the drawn state equals the outputs. It checks each record's frame index, timestamp and size against the decoded frame, and holds frames on the source frame rate. The overlays are:
  * door lines (threshold red, interior yellow; thin for non-counting gates);
  * zone outlines;
  * thin boxes with `#n | state | queue:... | at counter`;
  * floor points (filled when reliable);
  * header: time, entries, exits, waiting;
  * MEVA credit.

## Experimental recovery options (Stage 4B.1, all off by default)

The frozen `G421.json` / `G420.json` do not use these options. Profiles live in `config/cameras/visitor_events/experimental/`, and the recommended one is `G421.R_recommended.json`. Evidence and numbers are in the verification report, section "Stage 4B.1".

| Option | Effect |
| --- | --- |
| `stitching: {max_gap_ms: 500, scope: "doorways", …}` | Conservative tracklet stitching before the engine (`stitching.py`). Unambiguous one-to-one links only, for short gaps at doorways. Every candidate with its metrics and accept/reject reason is written to `associations.jsonl`; `report.json` → `stitching` holds the parameters, a summary and `journeys` (journey ID → original tracker IDs). Event and session `track_id`s become journey IDs `J<first tracker ID>`. Offline only: the whole recording is read first. |
| `thresholds.crossing.mode: "regions"` (+ `lateral_margin`, `min_outside_ms`, `region_min_ms`) | Region doorway logic (`RegionGateTracker`). It counts people who enter or leave sideways along the glass. An outside stay of at least 1 s and recent inside evidence are required, and a track first seen inside never enters. |
| `thresholds.reliability.occluder_overlap: 0.25` | A box whose lower half is covered by a person standing in front gives no doorway evidence. Zones and density still use it. |
| `thresholds.zones.max_gap_ms: 3000` | Zone visits bridge gaps up to the tracker's 3 s retention instead of ending at 1.5 s. Dwell may then include up to 3 s unobserved. |
| `stitching.queue_to_counter` | Links the queue front to a counter start. It found no candidates on the calibration recording; not recommended. |
| `stitching.max_hidden_fraction` | Rejects links through mostly hidden boxes. Off: at 0.5 it also removed a correct door link. |

The annotated video shows, for stitched journeys, `#<current tracker ID> (J <chain>)`. In regions mode it also draws the outside region (orange) and the doorway hull (cyan), and lists the crossings decided in the last 3 s (confirmed in green, uncertain in amber).

## Frontend integration recommendations

Metric readiness was measured on the G421 calibration recording; details are in the verification report.

| Metric | Status | How to present it |
| --- | --- | --- |
| Confirmed entries (`glass_right`) | Available with limitations | "Entries via monitored door": confirmed, with uncertain candidates shown separately. It undercounts: fragmentation at the glass door turns real entries into uncertain candidates. |
| Confirmed exits | Available with limitations | As entries. Stronger undercount: people leaving along the glass never cross the interior line. |
| Observed counter interactions | Available with limitations | Sessions with at least one qualifying counter stay, and stays. Never "purchases". One person can appear as two sessions after fragmentation. |
| Queue length (peak, time-weighted mean, 1 s samples) | Available with limitations | Estimated waiting people in line. Small sample; uncalibrated. |
| Customer waiting time | Insufficient evidence | Only complete waiting stays count; one in the calibration recording. Show the count of complete versus incomplete stays. |
| Coffee station utilisation | Available with limitations | Stays and dwell. Sign occlusion and fragmentation split stays. |
| Seating (`tables`) and lounge utilisation | Available with limitations | Stays and dwell. Seated people are often partly hidden. |
| Movement heatmap | Available | From `spatial_observations.jsonl` (`weight_ms`, reliable points only). Under-represents the counter edge and the area behind the sign. |
| Completed visit duration | Insufficient evidence | Zero completed visits in the 5-minute calibration recording. |
| Completed visits without counter interaction | Insufficient evidence | Denominator 0. Never present as walkouts or lost sales. |

Never show tracking-ID counts as visitor counts, lost tracks as walkouts, or counter interactions as purchases. Label G421 totals "monitored door (right glass)".

## Known limitations

* **Geometry.** The geometry is a visual draft. It was verified by eye on the calibration recording, not with labelled crossings.
* **Interior line.** People walking along the inside of the G421 glass, between the threshold and the interior line, and then out through the door are only uncertain exits (`no_interior_crossing`).
* **Leaning on a closed door.** A partly hidden person leaning on a closed door can cross the 0.006 band (G420-9 at 38 s, at a non-counting gate). No band width separates this from real shallow crossings.
* **No ground truth.** No threshold is calibrated against labelled observations, and no accuracy is claimed.
* **Tracker identities.** A session is a tracker identity. Fragmentation (the main G421 failure mode measured in Stage 4A) splits one person into `track_lost` + `appeared` sessions, which are incomplete and excluded from the visit metrics. The visit metrics are therefore conservative and cover only cleanly tracked visits.
* **Image-space geometry.** There is no undistortion; speeds and the queue thresholds are in image units and depend on perspective.
* **Staff.** Staff are excluded from customer counter interactions only by the customer-side polygon. A staff member standing on the customer side is counted.
* **Clipped boxes.** Clipped boxes outside `accept_clipped` zones carry no position, so people at the frame edge contribute presence but no zone or density information.
* **Overlapping cameras.** G420 and G421 are never combined. There is no cross-camera identity.

## Integration changes needed later (not made in Stage 4B)

The following files were read-only during the parallel Stage 4A/4B work.

1. **Ingestion.** `events.jsonl` already validates against `domain.events.Event` and can be imported with the existing ingestion service. A small CLI or integration adapter (like `cli/import_table_events.py`) is needed to feed it.
2. **Analytical records.** `crossings`, `sessions`, `zone_interactions`, `spatial_observations` and `queue_samples` are **not** accepted by the backend today. Stage 5 needs:
   * domain models (or a move of `records.py` into `domain/`);
   * tables and an Alembic migration;
   * query endpoints.

   Until then they are files only.
3. **Errors.** `vision/visitor_events/errors.py` could move into `core/errors.py`.
4. **Settings and worker.**
   * A `Settings` field for the visitor-event output directory could be added. Today it uses `Settings.output_dir / "visitor_events"`.
   * A `worker.py` subcommand alias could be added. Today the stage uses its own `python -m delever_visitors.vision.visitor_events`.
5. **Docs.** CLAUDE.md and README should mention Stage 4B and its CLI.
6. **Live use.** For live sources the engine can consume `TrackingStage.process()` results directly. It is already streaming and bounded; only the wiring is missing.
