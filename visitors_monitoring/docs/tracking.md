# Anonymous person tracking (Stage 4A)

Status: **verified on WSL/CPU on 2026-12-19** ([stage_4a_verification.md](stage_4a_verification.md)). Tests, Ruff and mypy pass; replays, direct runs and a 24-run calibration matrix on the G421 calibration recording were executed and reconciled; the defaults below were selected from that matrix. CUDA is untested.

Tracking turns per-frame person detections into anonymous trajectories, separately for each run and camera. It knows nothing about restaurants: there are no visitors, entrances, queues, zones or business events here (Stage 4B and later). Track IDs are tracker identities, **not visitors**. One person can receive several IDs (missed detections, long occlusion), and in a crowd an ID can pass to another person. No face, appearance embedding, biometric or cross-camera matching is used.

## Architecture

```mermaid
flowchart LR
    JSONL["observations/RUN/CAM.jsonl<br/>(existing detections)"] -->|track-replay| STAGE
    VIDEO["video / webcam / RTSP"] --> DET["run_detection<br/>source · timestamps · sampler · YOLO"]
    DET -->|"track: every processed frame"| STAGE["TrackingStage<br/>vision/tracking/run.py"]
    DET --> OBS["observations + detection report<br/>(as detect)"]
    STAGE --> TRK["ByteTrackTracker<br/>Ultralytics BYTETracker"]
    TRK --> BOOK["TrackBook<br/>lifecycle bookkeeping"]
    BOOK --> OUT["tracks/RUN/CAM.jsonl<br/>tracks/RUN/CAM.summaries.jsonl<br/>reports/RUN/CAM.tracking.json"]
    STAGE -.optional.-> MP4["videos/RUN/CAM.tracking.mp4"]
```

Both modes use the same `TrackingStage`, tracker adapter and bookkeeping. Direct video tracking reuses `worker.run_detection` unchanged except for an optional per-frame consumer, so decoding, timestamps, sampling and detection are not duplicated. Its detection JSONL is kept, so the same detections can be replayed later with other tracking settings without running YOLO again.

| Module | Responsibility |
| --- | --- |
| `domain/tracks.py` | JSONL contracts `TrackedFrameRecord`, `TrackObservation`, `TrackSummary` (Pydantic only) |
| `vision/tracking/config.py` | `TrackingConfig` (validated thresholds, `lost_track_ms`) and the tracking defaults |
| `vision/tracking/base.py` | `Tracker` protocol and its per-frame result (`TrackState`, `TrackEnd`, `TrackerStep`) |
| `vision/tracking/bytetrack.py` | Thin adapter over `ultralytics.trackers.byte_tracker.BYTETracker` |
| `vision/tracking/lifecycle.py` | `TrackBook`: tracker-independent lifecycle, invariants, counters (`TrackingStats`) |
| `vision/tracking/export.py` | Output paths and `TrackingReport` (the JSONL files use the shared `AtomicJsonlWriter` of `vision/export/observations.py`) |
| `vision/tracking/annotate.py` | Optional annotated video (colours, labels, trails, anchors) |
| `vision/tracking/run.py` | `TrackingStage`, `run_tracking_replay`, `run_tracking_video` |
| `vision/worker.py` | CLI `track` and `track-replay`; `run_detection(..., frame_consumer=...)` |

Nothing imports NumPy, OpenCV or Ultralytics at import time. The adapter loads Ultralytics in offline mode and checks for `lap` when a tracker is created. One tracker instance belongs to one run and camera; there is no global tracking state.

## Dependencies and compatibility

* ByteTrack comes from the installed `ultralytics` package (`vision` extra). `lap` was already a declared dependency for exactly this. Nothing new is installed or downloaded.
* The adapter uses `BYTETracker(args)`, `update(results, img)`, and the attributes `tracked_stracks`, `lost_stracks`, `frame_id` and `TrackState`. On each track it uses `track_id`, `is_activated`, `state`, `frame_id`, `idx`, `score`, `xyxy` and `mark_removed()`. These were read and exercised against Ultralytics **8.4.248**.
* **Ultralytics compatibility.** Because the adapter reads these internals, `pyproject.toml` bounds Ultralytics to `>=8.4.248,<8.5`, the only tested version. Older releases reported `idx` within the high- or low-confidence subset; the adapter now checks that a matched track's `score` equals the confidence of the detection at `idx` and raises `TrackingError` otherwise, instead of attaching another person's box. Before widening the range, rerun `pytest -m vision` (the ByteTrack audit tests in `tests/vision_integration/test_tracking_bytetrack.py`).
* Ultralytics 8.4.248 gives each tracker instance its own ID counter. Older 8.3.x releases used a process-wide counter. The adapter therefore numbers tracks itself (1, 2, … per instance). It raises `TrackingError` if the backend ever reissues an ID within a run, rather than silently reusing it.
* Ultralytics is AGPL-3.0 (already a dependency of the detector).

## ByteTrack association

For every processed frame, in timeline order:

1. **Expiry (adapter, video time).** Every track not observed for more than `lost_track_ms` is removed before association. This includes a tracked track across a long timestamp gap.
2. **Prediction.** Kalman prediction of confirmed tracks (tracked and lost): constant velocity in box centre, aspect and height.
3. **First association.** Tracks are matched with **high** detections (confidence ≥ `high_threshold`, default 0.30):
   * the cost is 1 − IoU, multiplied by the detection score when `fuse_score` is on;
   * linear assignment (`lap`) only accepts pairs with cost ≤ `match_threshold` (default 0.80);
   * lost tracks can be recovered here.
4. **Second association.** Still-unmatched tracks that were **tracked** (not lost) are matched with **low** detections (`low_threshold` < confidence < `high_threshold`, default 0.10–0.30):
   * this stage uses IoU alone, with a fixed limit of 0.5;
   * this is how partly hidden people keep their track;
   * low detections never start a track and never revive a lost one;
   * tracked tracks still unmatched become **lost**.
5. **Tentative tracks.** Tentative tracks are matched with the remaining high detections (IoU limit 0.7). A matched tentative track becomes **confirmed**; an unmatched one is removed (end reason `unconfirmed`).
6. **New tracks.** Remaining high detections with confidence ≥ `new_track_threshold` (default 0.30) start tentative tracks.
7. **Duplicate merging.** Ultralytics drops the shorter of a tracked and a lost track that overlap with IoU > 0.85 (end reason `merged_duplicate`).

### Threshold selection (measured on the G421 calibration recording)

| Setting | Default | Why |
| --- | --- | --- |
| `--conf` (detector) | 0.10 | Stage 3.5 found that weak boxes of 0.10–0.30 include occluded, seated and edge people. Raw counts at 0.10 must never be counted directly. |
| `--track-high-thresh` | 0.30 | Equal to the Stage 3.5 detection baseline. A 0.10 run filtered at 0.30 matched the 0.30 run frame for frame. |
| `--new-track-thresh` | 0.30 | Only confident boxes start identities. It must be at least the high threshold. |
| `--track-low-thresh` | 0.10 | Second-stage band 0.10–0.30. It must not be below `--conf`: otherwise boxes in between would never reach the tracker, so the CLI refuses that. |
| `--match-thresh` | 0.80 | Compared with 0.70: 0.70 doubled the track IDs (129 vs 64 in 0–60 s) and its extra IDs were, on inspection, the same people. The extra "jumps" at 0.80 were the same person's box switching between partial and full extent, not identity switches. |
| `--lost-track-ms` | 3000 | Compared with 2000 and 5000: 2000 fragmented slightly more (56 vs 53 confirmed IDs in 180–240 s); 5000 removed no further IDs and added riskier re-associations after more than 3 s. It must exceed the processing interval (100 ms at 10 FPS). |
| `--imgsz` (`track`) | 960 on every device | Compared with 640: fewer confirmed IDs for the same tracked time (32 vs 35, 53 vs 62), longer tracks, more people seen, at 1.8–2.2× the CPU inference time. `--imgsz 640` remains for speed. The report records whether the size was explicit or the default (`detection_image_size_source`). |
| `--target-fps` | 10 (`track`), every record (`track-replay`) | 10 FPS is the processing target. Replay keeps the rate the observations were recorded at. |

The comparison is label-free (no ground truth; see the verification report, section 5). Tune only on the calibration recording; `cafe_main` is reserved for evaluation.

## Track lifecycle

| State (`status`) | ByteTrack meaning | Written as |
| --- | --- | --- |
| `tentative` | Started from one high detection, not yet activated | Observed entry (thin grey box in the video) |
| `confirmed` | Activated: matched again in the next processed frame | Observed entry |
| `lost` | Confirmed earlier, not matched in this frame | Nothing by default. With `--include-predicted`, the Kalman prediction marked `position_source: "predicted"`, `confidence: null`, clipped to the frame and omitted once it leaves it |
| removed | Ended (`unconfirmed`, `expired`, `merged_duplicate`, or `run_ended` at the end) | One line in `summaries.jsonl` |

* **Confirmation.** A track started in a later frame is confirmed when it is matched in the *next processed frame*. Tracks started in the very first processed frame are confirmed immediately (Ultralytics behaviour). A single-frame false box therefore stays tentative and ends as `unconfirmed`.
* **Observations versus predictions.** Only observations update `first_observed_ts_ms`, `last_observed_ts_ms` and `observation_count`. The visible-track counts include only observed confirmed tracks, so predictions are never counted as sightings.
* **IDs.** IDs have the form `<camera_id>-<n>`, with `n` starting at 1 for every run and camera. They are unique within `(run_id, camera_id)` and never reused there. Tentative tracks that end unconfirmed also consume numbers, so confirmed IDs can have gaps.
* **What an ending means.** An expired or lost track means the tracker stopped following someone. It is **not** a departure, and a cashier visit is not a purchase.

## Timestamp handling

* All times are the observation records' run-timeline milliseconds (decoder PTS with exact fallback; see [vision.md](vision.md)). Frame indices are the original decode indices; one processed frame is not one video frame.
* Expiry is measured in video time (`ts_ms`), so empty frames, sampling gaps and decoder gaps are handled consistently.
  * Frames without detections still advance the tracker, which is how tracks become lost.
  * A gap longer than `lost_track_ms` ends every track; the report counts such gaps and adds a warning.
* **Limitation:** ByteTrack's Kalman model advances one step per processed frame, whatever the time gap. At an irregular gap the motion prediction under- or over-shoots. At the sampled 10 FPS of the MEVA recordings the gaps are a constant 100 ms.
* Timestamps must strictly increase within a run; replay rejects files that do not.

## Observation schema (`tracks/<run>/<camera>.jsonl`)

One `TrackedFrameRecord` per processed frame, including frames without detections or tracks:

```json
{"schema_version": "1.0", "run_id": "g421_cal_trk1", "camera_id": "G421",
 "source_run_id": "g421_cal_trk1", "frame_index": 1800, "ts_ms": 60000, "ts_source": "pts",
 "frame_width": 1920, "frame_height": 1072, "detection_count": 11,
 "tracks": [{"track_id": "G421-7", "status": "confirmed", "position_source": "observed",
             "bbox": {"x_min": 0.512, "y_min": 0.268, "x_max": 0.611, "y_max": 0.742},
             "confidence": 0.88,
             "center": {"x": 0.5615, "y": 0.505}, "bottom_center": {"x": 0.5615, "y": 0.742},
             "first_observed_ts_ms": 41200, "last_observed_ts_ms": 60000,
             "age_ms": 18800, "observation_count": 186}]}
```

(Illustrative values, not output of a run.)

* **Fields.**
  * `source_run_id` is the detection run the boxes came from; in replay it usually differs from `run_id`.
  * `detection_count` counts the input detections of that frame, at all confidences.
  * Observed boxes are the detector's boxes, unsmoothed.
* **Points.** `center` and `bottom_center` are derived from `bbox` and validated against it. `bottom_center` is the anchor for later floor geometry.
* **Validation.** The records enforce these rules:
  * no duplicate track IDs in a frame;
  * no more observed tracks than detections;
  * an observed track has `last_observed_ts_ms == ts_ms`;
  * a prediction has `last_observed_ts_ms < ts_ms`;
  * `age_ms == ts_ms - first_observed_ts_ms`.

`tracks/<run>/<camera>.summaries.jsonl` holds one `TrackSummary` per track. It covers:

* confirmation and end reason;
* first and last observation (time and frame);
* observed duration;
* observation and low-confidence counts;
* lost episodes, recoveries and the longest gap;
* mean confidence;
* first and last bottom-centre.

`reports/<run>/<camera>.tracking.json` (`TrackingReport`, schema 1.0) contains:

* status and end reason;
* source provenance: mode, observation file and SHA-256, detection report, model version, detection confidence, image size and its source, device;
* the effective parameters, with the confirmation and expiry rules spelled out;
* track counts: created, confirmed, unconfirmed (never confirmed), short-lived under 1 s, the end reasons `ended_unconfirmed`, `ended_expired`, `ended_merged_duplicate` and `active_at_end` (they add up to the IDs created), lost at least once, recovered;
* the duration distribution of confirmed tracks;
* diagnostics: detections per confidence band, low-confidence matches, mean and maximum visible confirmed tracks, timestamp gaps;
* performance: tracking ms per frame, end-to-end FPS and detector inference ms.

It contains no IDF1, HOTA, MOTA or identity-switch counts: these need ground truth.

## Offline replay (no model, no GPU)

```bash
uv run --no-sync python -m delever_visitors.vision track-replay --observations outputs/observations/<run>/<camera>.jsonl --run-id <tracking_run>
```

* Every record is tracked in file order. The camera is taken from the file (`--camera-id` only asserts it).
* `--target-fps`, `--start-ms`, `--end-ms` and `--max-frames` re-sample or cut the records on their original timestamps.
* If the detection report sits next to the observations (`outputs/reports/<run>/<camera>.json`), its model and settings are copied into the provenance. A warning appears when the detections were filtered above the low threshold: Stage 3.5 runs at confidence 0.30 contain no low band.
* `--annotate --video <recording>` decodes the recording only to draw. It must be the same recording, decoded with the same `--timestamps`: every record's frame index, timestamp and size are checked against the decoded frame.
* Files with several cameras or runs, non-increasing timestamps or invalid lines are refused (exit 3). Outputs written so far stay as `.partial`, and the report says `failed`.

## Direct video tracking

```bash
uv run --no-sync python -m delever_visitors.vision track --video <recording> --camera-id <cam> --run-id <run> --weights models/visitors/yolo11n.pt [--device cpu|cuda:0] [--imgsz 960] [--annotate]
```

This writes the detection outputs of `detect` (observations JSONL and `reports/<run>/<camera>.json`), the tracking outputs above and, with `--annotate`, `videos/<run>/<camera>.tracking.mp4`. Existing outputs of the run are refused before anything is opened unless `--overwrite` is given.

The annotated video shows:

* coloured boxes per confirmed track;
* the label `#<n> <confidence>`;
* a bottom-centre dot;
* a trail of the last `--trail-ms` (default 2000 ms);
* thin grey boxes for tentative tracks;
* a header with camera, recording time, frame and the confirmed tracks visible.

Frames are held on the source's frame rate, so the video lasts as long as the processed span even at 10 FPS processing: a direct run of 0–60 s gives 60.000 s. A replay with `--video` ends at the last tracked frame (59.83 s for records 0–59.8 s), because it decodes only up to the last record.

## Known limitations

* **IDs are not people.** Long occlusions (longer than `lost_track_ms`), people leaving and re-entering, and crowded overlaps produce new IDs or switches. ByteTrack has no appearance model, by design.
* **Motion model.** IoU-only association needs overlap between the prediction and the new box. Fast motion at low FPS, or large timestamp gaps, can break tracks.
* **Low band.** Low-confidence boxes keep only currently tracked tracks alive. A track that is already lost can only be recovered by a high detection.
* **First frame.** Tracks of the first processed frame are confirmed without a second observation.
* **Duplicates.** Persistent duplicate boxes from the detector produce duplicate tracks; only tracked-versus-lost duplicates are merged.
* **Measured on G421 (calibration).** Fragmentation is the main failure: frame edges, the glass doorway, people passing in front of each other and the coffee urn give the same person new IDs. In ten reviewed trajectories, one clear identity switch occurred when two men crossed in the queue (every tested configuration made it), and one ID started on a box merging two people. The detector also alternates between partial and full boxes for one person, moving `bottom_center` by 0.5–1.2 box heights in 100 ms; Stage 4B must filter the anchor before using it for line crossings.
* **Frame boxes.** Positions are image coordinates of a wide-angle lens. Floor geometry and undistortion are Stage 4B decisions.
* **Live sources.** Memory is bounded by the active tracks and trails, but a live run must be stopped explicitly (Ctrl+C, `--max-frames` or `--end-ms`), as with `detect`.

## Verification

Executed results, the calibration matrix, review images and the scripts that produced them: [stage_4a_verification.md](stage_4a_verification.md) and `outputs/comparisons/stage_4a_tracking/`. To rerun the checks from `visitors_monitoring/`:

```bash
uv run --no-sync ruff check .
```

```bash
uv run --no-sync mypy
```

```bash
uv run --no-sync pytest -m "not integration and not vision" -q
```

```bash
uv run --no-sync pytest -m vision -q
```

Reconcile a tracking run's outputs with its input and report (one line per check):

```bash
uv run --no-sync python outputs/comparisons/stage_4a_tracking/scripts/verify_tracking.py --run-id g421_cal_trk_final_0_60 --camera-id G421
```
