# Stage 3.5 verification (executed 2026-12-19, WSL, CPU)

Everything below was **executed** unless marked *not verified*. Detection quality notes are visual observations on a handful of frames, not precision/recall: no ground-truth annotations exist.

**Verdict: PARTIAL PASS.** Engineering checks, video validation, calibration extraction and two of three inference experiments pass. The G421 calibration recording (`2018-03-07.16-50-00.16-55-00.school.G421.r13.avi`) is **not on this machine**, so Experiment A, the G421 calibration stills and the optional parameter experiment could not run (external blocker; nothing is downloaded automatically).

## Machine and runtime

| Item | Value |
| --- | --- |
| CPU | Intel Core Ultra 7 258V, 8 logical CPUs visible to WSL2 |
| Memory (WSL) | 23 GiB |
| OS | Linux 6.18.33.2-microsoft-standard-WSL2 |
| Python | 3.12.14, project `.venv` via `uv run --no-sync` |
| GPU | none used (`torch.cuda.is_available()` = False) |
| Versions | opencv-python 5.1.0.95 (FFmpeg backend), numpy 2.5.5, torch 2.16.0 (CPU), torchvision 0.29.2, ultralytics 8.4.248, lap 0.5.14, pydantic 2.14.4, fastapi 0.168.3, sqlalchemy 2.1.10, pytest 9.2.0, ruff 0.17.8, mypy 2.5.0 |

No dependency was installed or upgraded. Ultralytics ran with `YOLO_OFFLINE=True` (also set by the adapter); the model loaded from `models/visitors/yolo11n.pt` (SHA-256 `0ebbc80d4a76…`, reported as `model_version` `yolo11n@0ebbc80d4a76`).

## Local inputs found

| File in `data/raw/visitors/` | SHA-256 (prefix) | Role |
| --- | --- | --- |
| `2018-03-07.17-20-00.17-25-00.school.G421.r13.avi` | `722ab1b4873d` | G421 main (evaluation/demo) |
| `2018-03-07.17-20-00.17-25-00.school.G421.r13 (1).avi` | `722ab1b4873d` | **byte-identical duplicate** of the main recording, not the calibration file |
| `2018-03-07.17-20-01.17-25-01.school.G420.r13.avi` | `a64cff0bf986` | G420 entrance |
| `2018-03-07.16-50-00.16-55-00.school.G421.r13.avi` | — | **missing** (also absent from the Windows Downloads, Desktop, Videos and Documents folders) |

## Engineering checks

| Check | Result |
| --- | --- |
| `ruff check .` | pass |
| `ruff format --check .` | pass (one line in `calibration.py` reformatted) |
| `mypy` (strict, 97 files) | pass |
| Unit + API tests (`-m "not integration and not vision"`) | 827 passed |
| Synthetic vision tests | 4 passed |
| Real-input vision tests (G420 recording, `yolo11n.pt`, CPU) | 4 passed (the calibration recording was unavailable; G420 is not reserved for evaluation) |
| PostgreSQL integration tests | 16 skipped: no isolated test database configured (`DELEVER_VISITORS_TEST_DATABASE_URL` unset); 1 passed (sample contents, no DB) |

## Video validation (full decode, 10 FPS sampling)

| | G421 main | G420 entrance | G421 calibration |
| --- | --- | --- | --- |
| Codec / resolution | H.264 / 1920×1072 | H.264 / 1920×1072 | file missing (exit 3) |
| Nominal FPS | 30.0 | 30.0 | — |
| Reported frames / duration | 9001 / 300 033 ms | 9001 / 300 033 ms | — |
| Decoded frames / span | 9001 / 300 000 ms | 9001 / 300 000 ms | — |
| `metadata_check` | consistent | consistent | — |
| Timing quality | mostly_exact (8999 PTS, 2 fallbacks) | mostly_exact (8999 PTS, 2 fallbacks) | — |
| Selected at 10 FPS | 3001, every gap exactly 100 ms | 3001, every gap exactly 100 ms | — |
| Decode errors / ended early | none / no | none / no | — |
| Wall time, decode throughput, peak RSS | 9.96 s, 903 frames/s, 198 MB | 10.13 s, 889 frames/s, 197 MB | — |

Anomalies investigated:

* OpenCV's `CAP_PROP_POS_MSEC` is 66.67 ms for frame 0 of both files (two-frame H.264 decoder offset). The timestamper's first-frame normalisation maps it to 0 ms, so all timestamps equal `index × 1000/30` within 1 ms.
* The last two frames (8999, 9000) report a position of 0 ms (decoder flush). They are rejected and receive the exact index fallback (299 967 and 300 000 ms), which is why quality is `mostly_exact` rather than `exact`. Correct behaviour, no fix needed.
* Container metadata matched decoding here. The CAVIAR-style mismatch (17 reported vs 1500 decoded frames) is covered by unit tests: decoding never stops at the reported count.

## Calibration stills

| Run | Requested (s) | Result |
| --- | --- | --- |
| `G421/g421_main_20180307_1720` | 30 60 120 200 208 210 215 230 250 270 285 | 11 extracted, every offset 0 ms, decoding stopped at 285 s (8551 frames) |
| `G420/g420_entr_20180307_1720` | 0 30 60 120 180 240 290 | 7 extracted, every offset 0 ms (8701 frames) |
| `G421/g421_cal_20180307_1650` | 0 30 60 120 180 240 | blocked: file missing (exit 3) |

Verified by script: every clean PNG is pixel-identical to an independently decoded frame at the manifest's frame index; all 22 grid lines lie at `round(k/10 × (size − 1))`; files on disk equal the files listed in each manifest; contact sheets show the requested frames with correct labels. Grid images were inspected visually after the label fix below.

## Scene observations (from the stills; no geometry defined)

**G421 (café):** wide-angle ceiling view with visible barrel distortion at the edges.

* **Service counter:** at the left edge, with a staff member standing partly outside the frame. There's a snack basket on the counter and hot-drink urns beside it.
* **Queue:** customers line up from the counter towards the centre of the room. At 30–120 s the queue is dense, with heavy overlap.
* **Coffee/condiment station:** round high tables at the lower right with cups and a thermos.
* **Entrances:** two sets of glass doors to the outside, one at the back centre and a larger set at the right; people outside are visible through the glass. Wooden double doors at the upper left lead to an interior room.
* **Seating:** sofas at the upper left and café tables in the centre.
* **Occluders and difficulties:** a whiteboard on an easel stands in the lower centre. Bright windows backlight the doors. Seated people overlap and some are cut by the frame edges.

**G420 (entrance):** a stairwell view from above onto two pairs of glass-paned exit doors with floor mats.

* A group of about 10–12 people stands at the doors at 0–30 s; the area is empty from 120 s on.
* The stair railings in the foreground occlude legs, and the high windows and door panes are strongly backlit.
* G420 and G421 do not show the same doors; no shared geometry or identity should be assumed.

## Inference experiments (YOLO11n, defaults: conf 0.30, IoU 0.45, imgsz 640, CPU)

| | B: G421 main 200–295 s @ 10 FPS | C: G420 0–30 s @ 5 FPS | A: G421 calibration 0–60 s @ 5 FPS |
| --- | --- | --- | --- |
| Status | completed (`sampling_limit`) | completed (`sampling_limit`) | blocked (file missing) |
| Frames decoded / processed | 8851 / 950 | 901 / 150 | — |
| Raw person detections (not visitors) | 9676 | 1370 | — |
| Frames without detections | 0 | 0 | — |
| Detections per frame: min / mean / max | 5 / 10.19 / 14 | 7 / 9.13 / 10 | — |
| Inference ms: mean / min / max (first call = warm-up) | 49.8 / 22.4 / 514 | 68.4 / 23.7 / 841 | — |
| End-to-end processing FPS (incl. decoding skipped frames) | 12.2 | 9.4 | — |
| Wall time, peak RSS | 77.7 s, 1.0 GB | 16.0 s, 1.0 GB | — |
| Annotated video | 2850 frames @ 30 FPS = 95.0 s (window 200–295 s) | 900 frames @ 30 FPS = 30.0 s | — |

Output checks (script):

* Every JSONL record parses against the contract, with record count equal to frames processed and detection totals equal to the report.
* All boxes are normalised and valid; every label is `person`; one `model_version`.
* Timestamps are strictly increasing with exact 100 ms (B) and 200 ms (C) steps.
* Reports validate against schema 1.1.
* The annotated videos are fully readable and their durations match the processed windows.

Stability: in B the per-frame count varies by 0.63 boxes between consecutive frames on average (max 3), 16 % of boxes have confidence < 0.40 and 11.6 % touch a frame edge; in C the change is 0.13 and 1.8 % are < 0.40.

## Visual detection quality (annotated frames at 208, 230, 250, 285 s of B and 0, 29 s of C)

* **Detected reliably:** standing and walking customers in the queue and open floor, people at the counter and coffee station, most seated customers, and the dense entrance group on G420.
* **Missed:**
  * the counter staff member when mostly outside the left edge (208 s). A diagnostic over B finds a box at that far-left counter position in only 72 % of frames;
  * a seated man on the sofa (208 s);
  * people visible only through the glass doors (208 s);
  * one heavily occluded person behind another in the queue (250 s);
  * a person entering at the right edge (285 s);
  * on G420, a partly hidden person by the wall: 0.33 at 0 s, missed at 29 s, so the result sits right at the 0.30 threshold.
* **False positives:** none seen on the inspected frames: no boxes on urns, the whiteboard, chairs, door glass or reflections.
* **Overlaps:** nearby seated people get separate boxes, but labels and boxes overlap heavily in the upper-left seating cluster. Neighbouring boxes are easy to confuse there, which matters for tracking.

## Defects found and corrected

1. **Calibration grid labels were unreadable at the edges.** `x=0.90` and `x=1.00` overlapped at the right edge, `x=0.00` and `y=0.00` collided in the top-left corner, and the outlined text looked doubled. A new `grid_labels()` lays labels out in alternating row pairs, right-aligns the last one and stacks y labels; each label is drawn on a filled box. Regression tests check that no labels overlap and all stay inside 1920×1072, 1920×1080 and 1280×720 frames. The stills from this session were regenerated with `--overwrite`.
2. **Formatting:** one line in `calibration.py` (ruff format).

No defect was found in decoding, timestamps, sampling, the metadata check, detection, JSONL/report export or annotated video timing. `outputs/*/experiment_001` and all recordings and weights were left untouched.

## Remaining limitations

* G421 calibration recording missing: tuning and calibration-specific checks could not run. Tuning on the reserved main recording was deliberately avoided.
* Accuracy is unmeasured (no ground truth). The observations above come from 6 frames.
* Edge-of-frame people (counter staff), occluded queue members and people behind glass are the main miss modes; counts fluctuate frame to frame.
* CPU throughput: about 20–50 ms per inference at 640 px; end-to-end 9–12 FPS including decoding of skipped frames. The RTX 4060 has not been tested.
* `--start-ms` and frame extraction decode from the start of the file (about 10 s per 5-minute clip here).

## Recommended Stage 4 prerequisites

1. Provide `2018-03-07.16-50-00.16-55-00.school.G421.r13.avi` in `data/raw/visitors/`, or decide explicitly whether geometry may be drawn on main-recording stills (same fixed camera).
2. Define geometry from the grid stills, as normalised points per camera: G421 entrance line(s) for the back-centre and right glass doors, the counter/service zone, queue area, coffee station and seating; G420 door line. The interior wooden doors at the upper left need a decision (entrance or not).
3. For ByteTrack, keep low-confidence detections available (for example run detection at conf ≈ 0.1 and let the tracker's high/low thresholds decide). 16 % of G421 boxes are below 0.40 and the occluded person on G420 sits at 0.33.
4. Compare imgsz 960 and a larger checkpoint (for example YOLO11s, which you would provide) against the 640/YOLO11n baseline on the calibration recording only, focusing on edge and occluded people.
5. Annotate a small ground-truth subset of `cafe_main.avi` (people per frame, entries/exits) before claiming accuracy.
6. Run the CUDA experiment on the Windows RTX 4060 (CUDA-enabled PyTorch needed) and record its report.
