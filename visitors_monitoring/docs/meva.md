# MEVA footage (Stage 3.5)

Status: verified on WSL (CPU) on 2026-12-19; results, measurements and the visual review are in [stage_3_5_verification.md](stage_3_5_verification.md). **The G421 calibration recording (16-50-00) is not present yet** — the local file `… G421.r13 (1).avi` is a byte-identical copy of the main recording, not the calibration file.

## Dataset and attribution

MEVA (Multiview Extended Video with Activities), <https://mevadata.org/>, © Kitware Inc. and IARPA, licensed **CC BY 4.0**. Any demo, report or screenshot that shows these frames must credit "MEVA dataset, Kitware Inc. and IARPA, CC BY 4.0".

It replaces CAVIAR as the main visitor footage: CAVIAR only showed a storefront entrance, while MEVA camera G421 shows a café-style space with glass entrance doors, a staffed service counter, queueing customers, seating and a coffee station. That is what entrance counting, queues, counter interactions, dwell time and heatmaps (Stages 4–5) need. None of those features exist yet.

## Files

Place the recordings in `data/raw/visitors/` (git-ignored). Either name works; nothing is renamed automatically.

| Short name | Original MEVA name | Camera | Role | Run ID |
| --- | --- | --- | --- | --- |
| `cafe_calibration.avi` | `2018-03-07.16-50-00.16-55-00.school.G421.r13.avi` | `G421` | Development and calibration | `g421_cal_20180307_1650` |
| `cafe_main.avi` | `2018-03-07.17-20-00.17-25-00.school.G421.r13.avi` | `G421` | Evaluation and demonstration only | `g421_main_20180307_1720` |
| `entrance.avi` | `2018-03-07.17-20-01.17-25-01.school.G420.r13.avi` | `G420` | Separate building entrance | `g420_entr_20180307_1720` |

Weights: `models/visitors/yolo11n.pt` (COCO-pretrained, has a `person` class).

Rules:

* The two G421 recordings share a camera (and later one camera configuration) but are different recording periods, so they always get **different run IDs**.
* G420 gets its **own** camera configuration. G420 and G421 are not assumed to see the same entrance, and identities are never shared between them.
* Tune and calibrate on `cafe_calibration.avi`. Keep `cafe_main.avi` for evaluation and the demo so results are not tuned on the evaluation footage.
* Measured on the two available files: H.264, 1920×1072, 30 FPS, 9001 frames, 300 000 ms decoded span, container metadata consistent. OpenCV reports position 0 for the last two frames; the timestamper falls back to the exact index time for them (`timing.quality` = `mostly_exact`).
* No camera geometry exists yet. Entrance lines, counter polygons and zones will be drawn from the extracted stills and stored per camera under `config/cameras/` in a later stage.

## Workflow

Run from `visitors_monitoring/`. Each command finds the file under either name.

1. `inspect` all three recordings: metadata and a first-frame decode check (no model).
2. `validate` all three: full decode, timestamps, sampling at 10 FPS, `metadata_check`, decode throughput (no model).
3. `frames` from `cafe_calibration.avi` (with grid and contact sheet) to draw geometry, from `cafe_main.avi` to see the demo moments, and from `entrance.avi`.
4. `detect` on a short window of `cafe_calibration.avi` (CPU), then on `cafe_main.avi` 200–295 s with an annotated video (CPU, then CUDA on the RTX 4060).

Example (calibration stills):

```bash
V=data/raw/visitors/cafe_calibration.avi; [ -f "$V" ] || V=data/raw/visitors/2018-03-07.16-50-00.16-55-00.school.G421.r13.avi; uv run --no-sync python -m delever_visitors.vision frames --video "$V" --camera-id G421 --run-id g421_cal_20180307_1650 --at 0 30 60 120 180 240 --grid --contact-sheet
```

Outputs:

| Command | Location |
| --- | --- |
| `frames` | `outputs/calibration/<camera>/<run>/frames/`, `grid/`, `contact_sheet.png`, `manifest.json` |
| `detect` | `outputs/observations/<run>/<camera>.jsonl`, `outputs/reports/<run>/<camera>.json`, `outputs/videos/<run>/<camera>.annotated.mp4` |

Detection experiments use their own run IDs (for example `g421_main_20180307_1720_cpu_200_295`) so CPU and GPU runs never overwrite each other.

## Reading detection results

`raw_person_detections` counts person boxes in every processed frame. A customer standing in the queue for 60 s at 10 processed FPS contributes about 600 boxes: it is **not** a visitor count. Unique visitors, entries, exits, queue length and dwell time need tracking (Stage 4).

## Known limitations

* AVI containers may report wrong frame counts; trust `metadata_check` and `decoded_span_ms`, not `reported_duration_ms`.
* Extraction and `--start-ms` decode from the start of the file (no seeking): late timestamps take longer, never less accurate.
* YOLO11n is small and COCO-trained: expect missed or merged people in crowded queues and partial occlusions. Accuracy has not been measured on MEVA.
* CUDA on Windows needs a CUDA-enabled PyTorch build; the PyPI default on Windows is CPU-only.
