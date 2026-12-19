# Stage 3.5 verification (executed 2026-12-19, WSL, CPU)

Everything below was **executed** unless marked *not verified*. Detection quality notes come from manual review of frames and random crops, not precision/recall: no ground-truth annotations exist.

**Verdict: PASS (WSL/CPU scope).** Everything in scope was executed and passed:

* engineering checks;
* full validation of all three recordings;
* calibration stills for all three runs;
* Experiments A, B and C;
* the detector configuration comparison on the calibration recording.

Two areas are outside this verification:

* the PostgreSQL integration tests (skipped: no isolated test database is configured);
* the Windows RTX 4060 GPU path.

The verification ran in two passes on the same day. The first had no G421 calibration recording. The second ran after it was added. All results below are current.

## Machine and runtime

| Item | Value |
| --- | --- |
| CPU | Intel Core Ultra 7 258V, 8 logical CPUs visible to WSL2 (PyTorch uses 7 threads) |
| Memory (WSL) | 23 GiB |
| OS | Linux 6.18.33.2-microsoft-standard-WSL2 |
| Python | 3.12.14, project `.venv` via `uv run --no-sync` |
| GPU | none used (`torch.cuda.is_available()` = False) |
| Versions | opencv-python 5.1.0.95 (FFmpeg backend), numpy 2.5.5, torch 2.16.0 (CPU), torchvision 0.29.2, ultralytics 8.4.248, lap 0.5.14, pydantic 2.14.4, fastapi 0.168.3, sqlalchemy 2.1.10, pytest 9.2.0, ruff 0.17.8, mypy 2.5.0 |

No dependency was installed or upgraded. Ultralytics ran with `YOLO_OFFLINE=True` (the adapter also sets it). The model loaded from `models/visitors/yolo11n.pt` (SHA-256 `0ebbc80d4a76…`, reported as `model_version` `yolo11n@0ebbc80d4a76`).

## Local inputs

| File in `data/raw/visitors/` | Size | SHA-256 (prefix) | Role |
| --- | --- | --- | --- |
| `2018-03-07.16-50-00.16-55-00.school.G421.r13.avi` | 146 804 198 B | `88b21714a672` | G421 calibration (`cafe_calibration`) |
| `2018-03-07.17-20-00.17-25-00.school.G421.r13.avi` | 156 206 006 B | `722ab1b4873d` | G421 main (`cafe_main`, reserved for evaluation/demo) |
| `2018-03-07.17-20-01.17-25-01.school.G420.r13.avi` | 68 140 220 B | `a64cff0bf986` | G420 entrance |

The calibration recording is stored under its original MEVA name, not as `cafe_calibration.avi`. It was used as is and not renamed. The byte-identical duplicate `… G421.r13 (1).avi` from the first pass is no longer present.

### Calibration recording differs from the main recording

* SHA-256, file size and decoded frame count (9002 vs 9001) all differ.
* Decoded frames 0, 900, 1800 and 3600 (0, 30, 60 and 120 s) are never pixel-identical. Their mean absolute grey-level difference is 35–41, and their correlation with the main recording is 0.41–0.55.
* The median background of the sampled frames correlates at 0.64. The comparison frames contain different people, and the light changes between 16:50 and 17:20.
* Visual check: same fixed G421 view, with the counter, urns, easel, sofas and both glass entrances at the same pixel positions, and different people. It is not the G420 view (mean difference 55–60).

## Engineering checks (final regression, after all runs)

| Check | Result |
| --- | --- |
| `ruff check .` | pass |
| `ruff format --check .` | pass, 106 files (one line in `calibration.py` was reformatted in the first pass) |
| `mypy` (strict, 97 files) | pass |
| Unit + API tests (`-m "not integration and not vision"`) | 827 passed |
| Synthetic vision tests | 4 passed |
| Real-input vision tests, calibration recording, `yolo11n.pt`, CPU | 4 passed (`test_inspect`, `test_validate_first_ten_seconds`, `test_detect_short_segment`, `test_calibration_frames`) |
| Real-input vision tests, G420 recording (first pass) | 4 passed |
| PostgreSQL integration tests | 16 skipped: no isolated test database (`DELEVER_VISITORS_TEST_DATABASE_URL` unset); 1 passed (sample contents, no DB). No database was contacted. |

## Video validation (full decode, 10 FPS sampling)

| | G421 calibration | G421 main | G420 entrance |
| --- | --- | --- | --- |
| Codec / resolution | H.264 / 1920×1072 | H.264 / 1920×1072 | H.264 / 1920×1072 |
| Nominal FPS | 30.0 | 30.0 | 30.0 |
| Reported frames / duration | 9002 / 300 067 ms | 9001 / 300 033 ms | 9001 / 300 033 ms |
| Decoded frames / span | 9002 / 300 033 ms | 9001 / 300 000 ms | 9001 / 300 000 ms |
| `metadata_check` | consistent | consistent | consistent |
| Timing quality | mostly_exact (9000 PTS, 2 fallbacks) | mostly_exact (8999 PTS, 2 fallbacks) | mostly_exact (8999 PTS, 2 fallbacks) |
| Selected at 10 FPS | 3001, every gap exactly 100 ms | 3001, every gap exactly 100 ms | 3001, every gap exactly 100 ms |
| Decode errors / ended early | none / no | none / no | none / no |
| Wall time, decode throughput, peak RSS | 10.17 s, 885 frames/s, 197 MB | 9.96 s, 903 frames/s, 198 MB | 10.13 s, 889 frames/s, 197 MB |

`inspect` succeeds on all three files (exit 0, no warnings).

Anomalies investigated:

* **First frame:** OpenCV's `CAP_PROP_POS_MSEC` reads 66.67 ms for frame 0 (two-frame H.264 decoder offset). The timestamper's first-frame normalisation maps it to 0 ms, so all timestamps equal `index × 1000/30` within 1 ms.
* **Last two frames:** they report a position of 0 ms (decoder flush). The timestamper rejects these and uses the exact index fallback, which is why quality is `mostly_exact` rather than `exact`. This is correct behaviour.
* **Container metadata:** it matched decoding in all three files. The CAVIAR-style mismatch (17 reported vs 1500 decoded frames) is covered by unit tests: decoding never stops at the reported count.

## Calibration stills

| Run | Requested (s) | Result |
| --- | --- | --- |
| `G421/g421_cal_20180307_1650` (calibration) | 0 30 60 120 180 240 | 6 extracted, every offset 0 ms, decoding stopped at 240 s (7201 frames), 9.1 s, 215 MB |
| `G421/g421_main_20180307_1720` (main) | 30 60 120 200 208 210 215 230 250 270 285 | 11 extracted, every offset 0 ms, decoding stopped at 285 s (8551 frames) |
| `G420/g420_entr_20180307_1720` | 0 30 60 120 180 240 290 | 7 extracted, every offset 0 ms (8701 frames) |

Verified by script for every run:

* every clean PNG is pixel-identical to an independently decoded frame at the manifest's frame index;
* all 22 grid lines lie at `round(k/10 × (size − 1))`;
* files on disk equal the files listed in the manifest.

Contact sheets and grid images were inspected visually. Labels are readable after the label fix below.

## Scene observations (from the stills; no geometry defined)

**G421 (café):** wide-angle ceiling view with visible barrel distortion at the edges. Both G421 recordings show the same layout.

* **Service counter:** at the left edge, with a staff member standing partly outside the frame, a snack basket on the counter and hot-drink urns beside it.
* **Queue:** customers line up from the counter towards the centre. It is dense at 0–60 s (calibration) and 30–120 s (main).
* **Coffee/condiment station:** round high tables at the lower right with cups and a thermos.
* **Entrances:** two sets of glass doors to the outside, one at the back centre and a larger set at the right. People outside are visible through the glass. Wooden double doors at the upper left lead to an interior room.
* **Seating:** sofas at the upper left and café tables in the centre. From 120 s on in the calibration recording, many people sit there, including an elderly woman on a chair by the urns.
* **Occluders and difficulties:** a whiteboard on an easel in the lower centre, bright windows backlighting the doors, overlapping seated people, and people cut by the frame edges.

**G420 (entrance):** a stairwell view from above onto two pairs of glass-paned exit doors with floor mats.

* A group of about 10–12 people stands at the doors at 0–30 s; the area is empty from 120 s on.
* Stair railings occlude legs in the foreground, and the windows and door panes are strongly backlit.
* G420 and G421 do not show the same doors; no shared geometry or identity should be assumed.

## Inference experiments (YOLO11n, defaults: conf 0.30, IoU 0.45, imgsz 640, CPU)

| | A: G421 calibration 0–60 s @ 5 FPS | B: G421 main 200–295 s @ 10 FPS | C: G420 0–30 s @ 5 FPS |
| --- | --- | --- | --- |
| Status | completed (`sampling_limit`) | completed (`sampling_limit`) | completed (`sampling_limit`) |
| Frames decoded / processed | 1801 / 300 | 8851 / 950 | 901 / 150 |
| Raw person detections (not visitors) | 2865 | 9676 | 1370 |
| Frames without detections | 0 | 0 | 0 |
| Detections per frame: min / mean / max | 6 / 9.55 / 13 | 5 / 10.19 / 14 | 7 / 9.13 / 10 |
| Inference ms: mean / min / max (max = first-call warm-up) | 33.6 / 21.0 / 198 | 49.8 / 22.4 / 514 | 68.4 / 23.7 / 841 |
| End-to-end processing FPS (incl. decoding skipped frames) | 13.5 | 12.2 | 9.4 |
| Wall time, peak RSS | 22.2 s, 1.0 GB | 77.7 s, 1.0 GB | 16.0 s, 1.0 GB |
| Annotated video | 1800 frames @ 30 FPS = 60.0 s | 2850 frames @ 30 FPS = 95.0 s | 900 frames @ 30 FPS = 30.0 s |
| Count change between processed frames (mean / max) | 0.35 / 2 | 0.63 / 3 | 0.13 / 2 |
| Boxes with confidence < 0.40 | 3.8 % | 16.0 % | 1.8 % |

Output checks by script, for all runs:

* every JSONL record parses against the contract;
* record count equals frames processed, and detection totals equal the report;
* all boxes are normalised and valid, every label is `person`, and there is one `model_version`;
* timestamps are strictly increasing with exact steps (200 ms in A and C, 100 ms in B);
* reports validate against schema 1.1;
* annotated videos are fully readable and match the processed windows.

A rerun of Experiment A without `--annotate` produced identical detections in every frame, so inference is deterministic on this setup.

## Visual detection quality at default settings

Frames reviewed: 0, 15, 30, 45 and 59 s of A; 208, 230, 250 and 285 s of B; 0 and 29 s of C.

* **Detected reliably:** standing and walking customers in the queue and open floor, people at the counter and coffee station, most seated customers, and the dense entrance group on G420.
* **Missed:**
  * a woman in a dark jacket at the coffee station, partly behind the easel (A, 59 s);
  * a woman partly hidden behind a man at the right glass doors (A, 30 s);
  * the counter staff member when mostly outside the left edge (B, 208 s). A box sits at her position in only 72 % of B frames;
  * a seated man on the sofa (B, 208 s);
  * one heavily occluded person in the queue (B, 250 s);
  * a person entering at the right edge (B, 285 s);
  * people visible only through the glass doors;
  * on G420, a partly hidden person by the wall, at 0.33 at 0 s and missed at 29 s.
* **False positives:** none seen at confidence ≥ 0.30. A 0.39 box between two walking women (A, 0 s) covers either a partly hidden person or a bag; I could not tell which.
* **Overlaps:** seated clusters at the upper left produce heavily overlapping boxes, which matters for tracking.

## Detector configuration comparison (calibration recording only)

The reserved main recording was **not** used for any comparison or tuning.

**Setup**

* **Segments:** two 60 s segments of the calibration recording: 0–60 s (dense counter queue, walking traffic, both entrances) and 180–240 s (many seated people, counter, coffee station).
* **Sampling:** 5 FPS, giving 300 frames per segment.
* **Configurations:** YOLO11n, confidence 0.30 or 0.10 × imgsz 640 or 960, IoU 0.45, CPU. Eight `detect` runs, executed one at a time without annotation.
* **Run IDs:** `g421_cal_20180307_1650_cpu_{0_60|180_240}_c{030|010}_i{640|960}`.
* **Outputs and review material:** `outputs/comparisons/g421_cal_20180307_1650_conf_imgsz/`.

### Cost

A controlled benchmark ran all four configurations in one process. It used the same 40 calibration frames (every 3 s of both segments), excluded 5 warm-up calls per configuration, and interleaved 3 rounds in rotated order. That gave 120 calls per configuration, each timed around `YoloPersonDetector.detect`.

| Configuration | Median ms/frame | p90 ms | Min ms | Pipeline runs: processed frames/s at 5 FPS target | Peak RSS (run) |
| --- | --- | --- | --- | --- | --- |
| conf 0.30, 640 | 32.9 | 97.5 | 24.7 | 10.2–23.6 | 0.99 GB |
| conf 0.10, 640 | 32.1 | 60.2 | 23.6 | 9.4–19.4 | 1.19 GB |
| conf 0.30, 960 | 70.3 | 152.8 | 52.2 | 6.6–7.0 | 1.01 GB |
| conf 0.10, 960 | 68.6 | 177.5 | 55.1 | 4.1–7.4 | 1.21 GB |

* **Confidence threshold:** costs nothing measurable.
* **imgsz 960:** about 2.1× the per-frame CPU cost of 640.
* **Timing noise:** this laptop CPU throttles. p90 is 2–3× the median, and the same configuration varied up to 2× between pipeline runs, so compare medians.
* **Real time:** at imgsz 960 and a 5 FPS target, CPU processing ran at 0.8–1.5× real time. At 10 FPS it would be about 1.5–2.5× slower than real time.
* **Output size:** conf 0.10 enlarges the observation JSONL by 4–21 %.

### Label-free statistics (both segments, 600 frames)

| | conf 0.30, 640 | conf 0.10, 640 | conf 0.30, 960 | conf 0.10, 960 |
| --- | --- | --- | --- | --- |
| Boxes/frame, 0–60 s | 9.55 | 10.96 (+1.41 low) | 9.71 | 10.17 (+0.46 low) |
| Boxes/frame, 180–240 s | 10.68 | 13.22 (+2.54 low) | 11.11 | 13.16 (+2.05 low) |
| Count change between frames, 0–60 s | 0.35 | 0.77 | 0.23 | 0.53 |
| Count change between frames, 180–240 s | 0.46 | 1.18 | 0.55 | 0.95 |

"Low" means 0.10 ≤ confidence < 0.30.

* **Subset property (checked):** a conf 0.10 run filtered at ≥ 0.30 is identical to the conf 0.30 run in 600/600 frames at both image sizes. Lowering the detector threshold changes nothing for any consumer that keeps the 0.30 cut.
* **Low-confidence boxes:**
  * 62–84 % of them match a box in an adjacent frame (IoU ≥ 0.5), so they are mostly persistent, not noise.
  * 40–50 % lie at least 80 % inside a confident box, so they are fragments or duplicates of a person already detected.
  * They roughly double frame-to-frame count flicker, so they must never be counted directly.
* **Resolution agreement at ≥ 0.30:** 2813 (0–60 s) and 3070 (180–240 s) box pairs match between 640 and 960. 960 has 364 boxes with no 640 match, and 640 has 187 with no 960 match.

### Manual review

These are my readings of random crops (seed 7, 20 per category), with the other configuration's boxes drawn. They are approximate and are not precision or recall.

| Category (pool size) | Reading of 20 random boxes |
| --- | --- |
| 960-only at ≥ 0.30 (364) | 20/20 on real people. About 5 are people 640 did not box at all: a person in the back doorway behind the glass (14 s, 28 s), the seated man on the sofa (29 s), the woman behind the easel (46 s), and a seated woman with her back to the camera (207 s). About 7 are the same person with a different extent; 960 usually gives a full-body box where 640 gives an upper body. About 8 are crowded-seating cases where 960 separates people that 640 boxes together or differently. |
| 640-only at ≥ 0.30 (187) | 20/20 on real people, mostly the same person with a different extent. There are two real 640-only finds that 960 keeps below 0.30: a brown-haired woman leaning over the coffee table (34–35 s), and the elderly woman seated by the urns (219–227 s, 5 of the 20 tiles). |
| Low 0.10–0.30 at 640 (1184) | 2 clearly not people: a potted plant (0.25) and a ceiling light fixture (0.10). About 10 duplicate or fragment an already-boxed person. About 7 are real people without a confident box (seated, at frame edges, partly hidden). 1 is unclear (urn region). |
| Low 0.10–0.30 at 960 (751) | No non-person boxes. About 9 are duplicates or fragments. About 10 are real people without a confident box: sofa seating, a person in the back doorway, legs at the right edge, a woman behind a man at the right doors. 1 is unclear. |

**Full-frame comparisons** (`G421_cal_t*_conf_imgsz.jpg`) at 33.8, 59.0, 194.2 and 232.8 s.

960 at ≥ 0.30 adds:

* the woman behind the easel (59 s, 0.51). At 640 she appears only inside a 0.20 box merged with a neighbour.
* a person at the right edge (194 s).
* the man behind the woman at the coffee station (233 s, 0.37 at 960, 0.16–0.26 at 640).
* a seated person at the centre table (233 s).

960 loses the brown-haired woman at 33.8 s (0.50 at 640, 0.22 at 960).

### Recommendation for Stage 4 tracking (G421)

Use **YOLO11n at imgsz 960 with the detector threshold at conf 0.10** (IoU 0.45). Let the tracker decide by confidence:

* Boxes ≥ 0.30 start and match tracks. They are exactly the confident boxes of a conf 0.30 run at that size.
* Boxes 0.10–0.30 only extend existing tracks, as in ByteTrack's second association step. They never start a track and are never counted.

Reasons:

* **The threshold is free.** conf 0.10 costs nothing, and the low boxes contain the occluded, seated and edge people that tracks need to survive occlusion by the easel, the queue and the seating.
* **960 gives better boxes for tracking.** It produces more full-body boxes (the box bottom will matter for line and zone tests), recovers more occluded, doorway and seated people, and in the reviewed sample had no non-person low-confidence boxes, against 2/20 at 640.
* **The cost is acceptable for offline work.** 960 costs about 2.1× on CPU, which is fine for recorded clips: a 5-minute clip at 10 FPS takes an estimated 7–12 minutes on this laptop. On the RTX 4060 it is expected to be cheap, but that is *not verified*.

Fallback: imgsz 640, conf 0.10, when near-real-time CPU processing is required. That accepts more upper-body boxes and fragments.

**Not changed:** the CLI defaults remain conf 0.30 / imgsz 640. Track thresholds, ByteTrack settings and G420's configuration are Stage 4 decisions to be checked there. This comparison covers G421 only, two 60 s segments at 5 FPS.

## Defects found and corrected

1. **Calibration grid labels were unreadable at the edges** (first pass).
   * Symptoms: `x=0.90` and `x=1.00` overlapped at the right edge, `x=0.00` and `y=0.00` collided in the corner, and the outlined text looked doubled.
   * Fix: a new `grid_labels()` lays labels out in alternating row pairs, right-aligns the last one and stacks the y labels. Each label is drawn on a filled box.
   * Regression tests check that no labels overlap and all stay inside 1920×1072, 1920×1080 and 1280×720 frames.
2. **Formatting:** one line in `calibration.py` (ruff format).

No defect was found in decoding, timestamps, sampling, the metadata check, detection, JSONL/report export or annotated video timing. No code changed in the second pass. `outputs/*/experiment_001`, all recordings and the weights were left untouched.

## Output paths (all under `visitors_monitoring/outputs/`)

* **Calibration stills:** `calibration/G421/g421_cal_20180307_1650/`, `calibration/G421/g421_main_20180307_1720/` and `calibration/G420/g420_entr_20180307_1720/`. Each contains `frames/`, `grid/`, `contact_sheet.png` and `manifest.json`.
* **Experiment runs:** `{reports,observations,videos}/g421_cal_20180307_1650_cpu_0_60/`, `…/g421_main_20180307_1720_cpu_200_295/` and `…/g420_entr_20180307_1720_cpu_0_30/`.
* **Configuration comparison:**
  * the 8 runs `{reports,observations}/g421_cal_20180307_1650_cpu_{0_60,180_240}_c{030,010}_i{640,960}/`;
  * in `comparisons/g421_cal_20180307_1650_conf_imgsz/`: `cpu_latency_benchmark.json`, `label_free_comparison.json`, four full-frame comparisons, and the crop sheets `review_*.jpg` (`*_other_res.jpg` show the other resolution's boxes in blue).

## Remaining limitations

* **Accuracy is unmeasured** (no ground truth). The quality statements come from manual review of about 20 frames and 120 crops.
* **The comparison is narrow:** one camera, two minutes, 5 FPS. G420 was not compared.
* **Persistent miss modes** in every configuration: people mostly outside the frame edge, heavily occluded queue members, and people behind glass.
* **Timing:** CPU timings are noisy (throttling), and the RTX 4060 has not been tested.
* **Seeking:** `--start-ms` and frame extraction decode from the start of the file, which takes about 10 s per 5-minute clip here.

## Stage 4 prerequisites

1. **Geometry:** draw it from the calibration grid stills (`calibration/G421/g421_cal_20180307_1650/grid/`) as normalised points per camera:
   * G421: entrance lines for the back-centre and right glass doors, the counter/service zone, queue area, coffee station and seating;
   * G420: the door line;
   * a decision on whether the interior wooden doors at the upper left count as an entrance.
2. **Detector configuration:** confirm the recommendation above (imgsz 960, conf 0.10, tracker thresholds 0.30 / 0.10).
3. **Ground truth:** annotate a small subset of the main recording (people per frame, entries/exits) before claiming accuracy.
4. **GPU run:** on the Windows RTX 4060, install a CUDA-enabled PyTorch build and rerun Experiment B with `--device cuda:0 --half --imgsz 960 --conf 0.10`, then record the report.
5. **Optional:** compare YOLO11s (weights to be provided) against YOLO11n at 960 on the same calibration segments, focusing on the brown-haired woman and the elderly woman by the urns, which only 640 kept at ≥ 0.30.
