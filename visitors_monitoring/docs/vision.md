# Video processing and inference worker (Stages 3 and 3.5)

Status: verified on WSL/CPU on 2026-12-19, including real MEVA footage and YOLO11n inference; see [stage_3_5_verification.md](stage_3_5_verification.md). The RTX 4060 GPU path is not yet tested. No accuracy, latency or throughput figure in this project is a measurement until a run's report says so. MEVA-specific workflow: [meva.md](meva.md).

The worker is independent of FastAPI and PostgreSQL. It turns a recording or a live camera into per-frame person observations (JSONL) and a run report. Anonymous multi-object tracking (Stage 4A: `track`, `track-replay`) is described in [tracking.md](tracking.md). Visitor counting, line crossings, cashier visits, queues and heatmaps are Stage 4B and later.

## Architecture

```mermaid
flowchart LR
    SRC["Video source<br/>file · webcam · RTSP<br/>vision/sources"] --> TS["Timestamps<br/>PTS or index/FPS · monotonic<br/>vision/timestamps"]
    TS --> SMP["Frame sampler<br/>time grid, start/end, max frames<br/>vision/sampling"]
    SMP -->|PROCESS| DET["YOLO person detector<br/>offline, local .pt<br/>vision/detection"]
    SMP -->|SKIP| SRC
    DET --> REC["FrameObservationRecord<br/>domain/frame_observations"]
    REC --> JSONL["observations/RUN/CAMERA.jsonl"]
    REC -.optional.-> VID["videos/RUN/CAMERA.annotated.mp4"]
    SMP --> REP["reports/RUN/CAMERA.json"]
```

| Module | Responsibility |
| --- | --- |
| `domain/frame_observations.py` | JSONL record contract (Pydantic only); converts to `DetectionObservation` for Stage 4 |
| `vision/frames.py` | `VideoFrame` (pixels stay here, never serialised), `SourceMetadata` |
| `vision/timestamps.py` | Recording PTS normalisation and fallback, live monotonic timeline |
| `vision/sources/` | `Capture` protocol + OpenCV implementation; recorded and live sources with cleanup and reconnects |
| `vision/sampling.py` | Drift-free timestamp-based sampling |
| `vision/detection/` | Device selection; Ultralytics adapter implementing `domain.observations.Detector` |
| `vision/pipeline.py` | Orchestration with injectable source, detector, sinks, clock and cancel event |
| `vision/export/` | Output paths and overwrite protection, streaming JSONL, run report, annotated video |
| `vision/calibration.py` | Nearest-frame still extraction, coordinate grid, contact sheet, manifest |
| `vision/worker.py` | CLI (`inspect`, `validate`, `detect`, `frames`, `track`, `track-replay`) and `run_detection` |
| `vision/tracking/` | Stage 4A anonymous tracking (ByteTrack adapter, lifecycle, exports); see [tracking.md](tracking.md) |

Dependency isolation: OpenCV, PyTorch and Ultralytics are imported lazily by `vision/optional_deps.py` when a command needs them. Importing any module loads no library, model or GPU; the API never imports `delever_visitors.vision`. Without the `vision` extra the backend and the lightweight tests work; vision commands then fail with "Install the vision extra" (exit code 3).

## Sources

| Source | CLI | Notes |
| --- | --- | --- |
| Recorded file | `--video PATH` | MP4, AVI, MPG/MPEG, MOV, WebM, ... as far as the installed OpenCV/FFmpeg build decodes them. The first frame is decoded before a file is accepted; the extension alone proves nothing. |
| Webcam | `--webcam INDEX` | Local camera index (0, 1, ...). |
| RTSP | `--rtsp-env VAR` | URL read from environment variable `VAR`, so credentials never appear on the command line; logs, reports and errors show `rtsp://***@host/...`. |

Source metadata (`metadata` in `inspect`/`validate`, `source` in reports) is what the container **reports** before decoding: camera ID, source type, redacted label, width, height, nominal FPS, `reported_frame_count` and `reported_duration_ms` (files only). Unknown or implausible values (0, negative, NaN, FPS above 1000) are `null`, never guessed.

Reported counts can be wrong. A CAVIAR clip reported 17 frames (680 ms) but decoded to 1500 frames ending at 59 961 ms. Reported values are therefore **never** used to stop decoding, compute timestamps or size buffers; decoding always runs to the decoder's real end (or the requested window). `metadata_check` compares them with what was decoded:

| `frame_count_status` | Meaning |
| --- | --- |
| `consistent` | Reached the end; decoded count within 2 frames / 1 % of the reported one |
| `exceeded` | More frames decoded than reported: reported count and duration are unreliable (detected and warned as soon as it happens, even in partial runs) |
| `short` | Stream ended clearly before the reported count (truncation or decode failure); `end_reason: "ended_early"` |
| `not_reported` | The container gives no frame count |
| `not_comparable` | Processing stopped early (time window, frame limit, cancel) and nothing is wrong so far |

`decoded_span_ms` (last minus first decoded timestamp) is the measured video duration covered. Errors: missing file → exit 3; unopenable or undecodable file → exit 3/1; decoder exceptions become `VideoDecodeError`.

Live sources: a reader thread keeps only the newest frame (capacity 1). If inference is slower than the camera, older frames are dropped and counted (`live_frames_dropped`); memory and latency stay bounded. Open/read failures trigger reconnection with exponential backoff (0.5 s doubling to 8 s); after 5 consecutive failures the run fails with `LiveSourceUnavailableError`. Ctrl+C ends a live run normally (`status: completed`, `end_reason: stopped_by_user`).

## Timestamps

All operational times are integer milliseconds on the run timeline (see [event contracts](event_contracts.md#time)).

| Source | `ts_ms` | `ts_source` |
| --- | --- | --- |
| Recorded, decoder PTS valid | `PTS - PTS(frame 0)` (OpenCV `CAP_PROP_POS_MSEC` read right after `read()`) | `pts` |
| Recorded, PTS missing/NaN/negative/not increasing | `round(frame_index × 1000 / nominal_fps)` with exact fractions, bumped to previous + 1 if needed | `fallback` |
| Recorded, `--timestamps frame_index` | index formula for every frame (constant-frame-rate footage only) | `frame_index` |
| Live | monotonic elapsed time since the source first connected; reconnects do not reset it | `monotonic` |

* `frame_index` is the original decode-order index; it is never renumbered after sampling.
* Without a usable nominal FPS, a frame without a valid PTS stops the run (`TimestampError`, exit 1) instead of guessing a frame rate.
* NTSC rates are exact (29.97 = 30000/1001), so there is no drift: frame 107 892 of a 29.97 fps file is at 3 599 996 ms.
* Processing speed and playback speed never change timestamps; the same file yields the same timeline on any machine.
* The report's `timing.quality` is `exact`, `mostly_exact` (≤ 1 % fallbacks), `degraded`, `frame_index` or `monotonic`. Check it with `validate` before trusting a new camera's footage.
* Live UTC wall time is the run's `started_at_utc`; it is never mixed into `ts_ms`. Network/decoder buffering before a frame reaches `read()` is not measured or subtracted.

## Sampling

`--target-fps` (default 10, from `DELEVER_VISITORS_INFERENCE_TARGET_FPS`) is a rate of **video time**. Sampling slots lie on a fixed grid `origin + k × 1000 / fps` ms; a frame is processed when it reaches the next unfilled slot. Consequences:

* no cumulative drift (one hour at any source/target combination yields the target count within one frame);
* targets above the source rate process every frame once; `--every-frame` disables sampling;
* duplicate or backwards frames are never processed twice;
* `--start-ms` is inclusive, `--end-ms` exclusive, `--max-frames` counts processed frames. Frames before the start are decoded and skipped (no keyframe seeking, so results are deterministic).

Gaps between processed frames follow the source's frame grid (e.g. 25 fps → 10 fps alternates 120/80 ms). **Stage 4 must use the `ts_ms` difference between consecutive records**, never `1 / target_fps`.

## Detector

`YoloPersonDetector` implements `domain.observations.Detector`:

* `--weights` (or `DELEVER_VISITORS_PERSON_MODEL_PATH`) must be an existing local `.pt` file. URLs, hub references and bare names such as `yolo11n.pt` without a file are rejected **before** Ultralytics is imported, so nothing is downloaded. Ultralytics is imported with `YOLO_OFFLINE=True` and `YOLO_AUTOINSTALL=False` (best effort: relies on Ultralytics honouring these variables).
* The model is loaded once per run. Its `task` must be `detect`.
* The person class is found by name in the model's `names` mapping, not assumed to be index 0. A model without a `person` class is rejected.
* Settings: `--conf` (0.30), `--iou` (0.45), `--imgsz` (640, multiple of 32), `--device`, `--half`.
* Devices: `auto` → `cuda:0` if PyTorch sees one, else `cpu`; `cpu`; `cuda` = `cuda:0`; `cuda:N`. An explicitly requested GPU that is missing is an error (exit 5), never a silent CPU fallback. `--half` needs CUDA (with `auto` on CPU it is switched off).
* Boxes come from Ultralytics `xyxyn` (normalised to the original frame, which is never resized). Overshoots up to 1e-3 are clamped; non-finite values, out-of-range confidences, larger overshoots and empty boxes are rejected and counted (`rejected_detections`). Empty results are normal.
* `model_version` = `<weights stem>@<first 12 hex of SHA-256>` identifies the exact checkpoint.
* No tracking, identities, face recognition or demographic attributes.

## Output contract

```text
outputs/observations/<run_id>/<camera_id>.jsonl            completed run only
outputs/observations/<run_id>/<camera_id>.jsonl.partial    being written, failed or cancelled
outputs/reports/<run_id>/<camera_id>.json                  every run that started processing
outputs/videos/<run_id>/<camera_id>.annotated.mp4          --annotate, completed run only
```

`run_id` and `camera_id` used in paths must be 1–128 letters, digits, `.`, `_` or `-`, starting with a letter or digit, and not a reserved Windows name. Existing outputs (including a leftover `.partial`) are never overwritten without `--overwrite`. A `.jsonl` file is always complete: it is published by atomic rename only after a successful run.

One JSON line per **processed** frame, including frames without detections:

```json
{"schema_version":"1.0","run_id":"demo1","camera_id":"door","frame_index":300,"ts_ms":12000,"ts_source":"pts","frame_width":1280,"frame_height":720,"detections":[{"class_label":"person","confidence":0.87,"bbox":{"x_min":0.41,"y_min":0.22,"x_max":0.52,"y_max":0.91},"model_version":"person_detector@3f2a9c41d0b7"}]}
```

(Illustrative values; not output of a real run.) Boxes are `xyxy` fractions of the original frame, origin top-left. No pixels are stored. Read records with `domain.frame_observations.parse_frame_record`; `record.to_detection_observations()` yields the existing `DetectionObservation` contract.

The report (`schema_version` 1.1) contains: status (`completed`, `failed`, `cancelled`), end reason (`eof`, `ended_early`, `sampling_limit`, `cancelled`, `stopped_by_user`, `unavailable`), error, UTC start/finish, reported source metadata, `metadata_check`, sampling and inference settings (resolved device, model version, person class IDs), timing quality counts, the **source timeline** covered (video ms) and **processing statistics** measured on this machine:

| Field | Meaning |
| --- | --- |
| `frames_decoded`, `frames_processed`, `frames_skipped` | Decoder and sampler counts |
| `raw_person_detections` | Person boxes summed over processed frames. One person visible in 100 processed frames counts 100 times: **not a visitor count** (needs tracking, Stage 4) |
| `frames_with_detections`, `frames_without_detections`, `mean_detections_per_processed_frame`, `max_detections_in_one_frame` | Per-frame detection statistics |
| `rejected_detections` | Invalid boxes dropped by the adapter |
| `wall_time_s`, `decode_fps`, `effective_processing_fps` | Wall-clock time; decoded and processed frames per wall second (end to end) |
| `inference_calls`, `inference_ms_total`, `inference_ms_mean/min/max` | Time spent in the detector call (pre/post-processing included) |

Output paths and warnings complete the report.

## Annotated debug video

`--annotate` writes boxes, class, confidence, camera ID, frame index and video time on a copy of each processed frame. Frames are placed on a constant-rate timeline (the source's nominal FPS, else the target FPS) by holding the newest processed frame, so the debug video has the real duration — not sped up by sampling. Limitations: variable-frame-rate footage is shown on a constant grid (±1 output frame); the `mp4v` codec depends on the OpenCV build; frames of a different size than the first are skipped. No window is ever opened.

## Calibration stills (`frames`)

```bash
uv run --no-sync python -m delever_visitors.vision frames --video <VIDEO> --camera-id <CAM> --run-id <RUN> --at 0 30 60 --grid --contact-sheet
```

* `--at` takes video times in seconds; each gets the **nearest** decoded frame (ties → earlier). The recording is decoded sequentially with the normal source and timestamps, and decoding stops after the last requested time. Memory holds one previous frame plus small thumbnails.
* Output in `outputs/calibration/<camera_id>/<run_id>/` (`--output-dir` changes the parent):
  * `frames/*.png` — untouched frames at original resolution;
  * `grid/*_grid.png` — copies with a labelled grid (`--grid`, `--grid-divisions`, default 10 → every 0.1). Labels give normalised `x`/`y` (origin top-left, the camera-config convention) and the pixel position, `pixel = normalised × (size − 1)`;
  * `contact_sheet.png` — labelled thumbnails (`--contact-sheet`);
  * `manifest.json` — requested and actual times, offsets, frame indices, sizes, file names, reported metadata, warnings. Written last: no manifest means an incomplete extraction.
* Negative, non-finite or > 24 h times are rejected (exit 2). Times beyond the end (more than one frame interval after the last frame) are listed as `out_of_range` without an image, and the command exits 6 after saving the others.
* An existing extraction for the same camera and run is never mixed or replaced without `--overwrite`; use a new `--run-id` instead.
* No geometry is drawn or assumed.

## Configuration

| Setting (`DELEVER_VISITORS_…`) | Default | CLI override |
| --- | --- | --- |
| `PERSON_MODEL_PATH` | unset | `--weights` |
| `INFERENCE_DEVICE` | `auto` | `--device` |
| `PERSON_DETECTION_CONFIDENCE` | `0.30` | `--conf` |
| `PERSON_DETECTION_IOU` | `0.45` | `--iou` |
| `INFERENCE_IMAGE_SIZE` | `640` | `--imgsz` |
| `INFERENCE_TARGET_FPS` | `10` | `--target-fps` / `--every-frame` |
| `INFERENCE_HALF_PRECISION` | `false` | `--half` / `--no-half` |
| `OUTPUT_DIR` | `outputs` | `--output-dir` |

Per-run values (source, camera, run ID, time window, frame limit, overwrite, annotation) are CLI arguments only.

## Resources you provide

| Path | Contents |
| --- | --- |
| `data/raw/visitors/` | MEVA recordings (see [meva.md](meva.md)); `caviar/`, `restaurant/`, `demo/` for other footage. Git-ignored; nothing is downloaded. |
| `models/visitors/` | Person detector weights `.pt` with a `person` class, e.g. a COCO-pretrained Ultralytics YOLO detection checkpoint you download yourself. |
| `config/cameras/` | Per-camera geometry for Stage 4 (none yet; never invented). |

## Exit codes

0 success · 1 processing failure · 2 invalid arguments/settings/identifiers · 3 missing or unreadable input, weights or library · 4 output exists · 5 device unavailable · 6 `frames`: some requested times beyond the recording (others saved) · 130 cancelled.

## Manual validation

All commands run from `visitors_monitoring/` with dependencies already installed (`uv sync --extra backend --extra vision` once), hence `uv run --no-sync`. The MEVA workflow with exact commands is in [meva.md](meva.md). Generic forms, with `<VIDEO>` a file under `data/raw/visitors/` and `<WEIGHTS>` a `.pt` under `models/visitors/`:

```bash
uv run --no-sync python -m delever_visitors.vision inspect --video <VIDEO> --camera-id <CAM>
uv run --no-sync python -m delever_visitors.vision validate --video <VIDEO> --camera-id <CAM> --target-fps 10
uv run --no-sync python -m delever_visitors.vision detect --video <VIDEO> --camera-id <CAM> --run-id <RUN> --weights <WEIGHTS> --device cpu --start-ms 0 --end-ms 60000 --annotate
```

Compare `processing.effective_processing_fps` and `inference_ms_mean` in `outputs/reports/<run>/<camera>.json` between CPU and GPU runs; those are the only performance numbers to quote.

## Known limitations

* OpenCV cannot distinguish end of file from a decode failure; `ended_early` relies on the container's frame count, which is unreliable for some formats (`metadata_check` says when).
* Frames before `--start-ms` (and before a calibration time) are decoded sequentially, not seeked: extracting at 285 s decodes the first 285 s. This is deterministic but takes decoder time.
* The meaning of `CAP_PROP_POS_MSEC` (current vs next frame) can differ between OpenCV backends and versions; `validate` shows the first timestamps and fallback counts so this can be checked per file.
* Variable-frame-rate files: PTS timing is correct; `--timestamps frame_index` would be wrong for them.
* FFmpeg inside OpenCV may print its own diagnostics to stderr; whether they can include RTSP URLs depends on the build. Our code never logs the raw URL.
* Live timestamps include network/decoder latency before `read()` returns.
* Windows PyTorch wheels from PyPI are CPU-only: the GPU run needs a CUDA index configured first (not guessed here).

## Stage 4 integration

* Consume `outputs/observations/<run>/<camera>.jsonl` record by record (streaming); frames without detections are present, so gaps in time are explicit.
* Feed detections to ByteTrack in `ts_ms` order per camera; use real `ts_ms` deltas, not the target FPS.
* Use `BoundingBox.bottom_center` as the ground-contact point for line crossings and zones.
* Per-camera geometry must come from `config/cameras/` (not yet provided).
* `model_version` changes when the weights change; do not mix runs with different versions in one track.
