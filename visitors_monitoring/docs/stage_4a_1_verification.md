# Stage 4A.1 verification: doorway detection and alternative trackers

Date: 2026-12-19. WSL2, CPU only (8 threads), Ultralytics 8.4.248 (unchanged), YOLO11n (`models/visitors/yolo11n.pt`, the only weights used), G421 calibration recording only. Footage: MEVA (CC BY 4.0, Kitware Inc. and IARPA). The reserved main recording was not used. Nothing was installed or downloaded.

**Verdict: the dedicated doorway crop does not help and is not recommended. BoT-SORT without Re-ID modestly reduces fragmentation and is the best alternative tested, but it does not fix the doorway undercount. Appearance Re-ID brings no benefit at the doorway for about 1000× the tracking cost.** The production defaults (ByteTrack, Stage 4A) are unchanged. All statements are label-free measurements or manual observations; no accuracy metric is claimed.

## 1. What was built (isolated)

| Path | Content |
| --- | --- |
| `src/delever_visitors/vision/experiments/doorway.py` | Crop from a gate of the camera configuration (read only); `CropDetector` (detects in a crop of the original frame and maps boxes back to full-frame coordinates; drops boxes cut by an inner crop edge); `fuse_records` (global boxes outside the crop's inner area plus doorway boxes inside it, so each person comes from exactly one pipeline) |
| `src/delever_visitors/vision/experiments/trackers.py` | `BotSortTracker`: Ultralytics `BOTSORT` behind the Stage 4A adapter (same expiry in video ms, numbering, index guard); `FrameCapturingSource` supplies decoded frames for Re-ID or GMC |
| `src/delever_visitors/vision/experiments/__main__.py` | CLI `doorway-track`, `tracker-replay`, `fuse` |
| `tests/unit/test_experiments_doorway.py` | 15 tests: crop geometry, pixel rounding, round-trip mapping (1e-12), inner-edge detection, original frame index and time kept, fusion takes each box from one pipeline, mismatched frames refused, the real G421 gate gives the documented crop |
| `tests/vision_integration/test_experiments_botsort.py` | 3 tests on the real Ultralytics BoT-SORT |
| `outputs/experiments/stage_4a_1/` | scripts, metrics, verification, videos, review frames, logs |

No shared code, contract, default, camera configuration, `visitor_events` module, database, API or frontend file was changed. Every output is an ordinary Stage 4A output (observations, tracks, summaries, tracking report) and passes the Stage 4A reconciliation checker (`verify_tracking.py`, all checks, 13 runs). A side file `reports/<run>/G421.experiment.json` records the crop, padding and drop counts.

## 2. Root causes at the problem windows (baseline `g421_cal_trk_final_full`)

Per-frame doorway timelines (`scripts/door_timeline.py`) and crops:

| Time | What happens | Cause |
| --- | --- | --- |
| 11.1 s | A person walks in behind the man standing at the door (#1). Their box shrinks to partial boxes (heights 0.23 → 0.14 → 0.21) and is missed in one frame. #6 is lost; tentative IDs #15, #16 and #18 follow, then #19. A second person (#20) is first detected at 0.18 confidence, already in the doorway | **Occlusion** leading to partial boxes and a missed detection, then association failure. **Late detection** behind the glass |
| 15.4 s | #20's confidence decays from 0.77 to 0.26; it is missed for 2 frames and returns as a 0.13-high partial box. New IDs #22 and #27 follow; boxes at 0.24–0.26 go unmatched in between | Occlusion and partial boxes with low confidence, then association failure |
| 34.2 s | Continuous track #9, confirmed entry | No failure |
| 49.2 s | Continuous track #34 through the doorway | **Event-layer rejection** (walks along the glass between the lines) |
| 70.5 s | Continuous track #74 | Event layer (ambiguous exit) |
| 131.3 s | Track #147 is continuous inside the doorway; it started in the doorway after another ID outside | Fragmentation on approach |
| 147.7 s | #164 is hidden for one frame by #151 crossing in front, and reappears about 77 px further on. The IoU is too low to re-match, so a new ID #174 starts | **Crossing occlusion**, then association failure |
| 246.7 s | Continuous track #379, confirmed entry | No failure |

So the failures do not share a single cause:
- Physical occlusion at the door, with partial boxes and short misses, breaks IoU association: 11.1, 15.4 and 147.7 s.
- Late or weak detection of people behind the glass: #20, #164.
- Event-layer rejection with intact tracks: 49.2 and 70.5 s.

Duplicate detections in the doorway were not observed (0 frames with two doorway boxes above IoU 0.6, in every run).

## 3. Experiments and results (whole 5-minute recording unless stated)

Doorway metrics (`scripts/door_metrics.py`, definitions in its header). The door zone is the foot point in x 0.58–0.88, y 0.30–0.62 around `glass_right`. "Through-door" means one ID was observed both beyond the threshold and inside the interior line.

| Config | Track IDs (confirmed) | Short < 1 s | Doorway detections | Approach detections | Doorway IDs | Through-door IDs | First seen in doorway | Doorway handoffs? | Height jumps? |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| **A. ByteTrack baseline** (full frame, 960) | 457 (177) | 46 | 1638 | 449 | 28 | 11 | 2 | 6 | 5 |
| **B. BoT-SORT, no Re-ID, GMC off** | 404 (153) | 29 | 1638 | 449 | **25** | **12** | 2 | **5** | 5 |
| D1. Doorway crop, pad 0.08, 960, ByteTrack | 114 (58)\* | 22 | 1511 | 366 | 35 | 9 | 5 | 4 | 13 |
| D2. Doorway crop, pad 0.08, 640 | 80 (49)\* | 21 | 1549 | 345 | 34 | 7 | 4 | 4 | 11 |
| D3. Doorway crop, tight (0.04 / 0.35 / 0.08), 960 | 86 (36)\* | 11 | 1327 | 361 | 35 | 7 | 6 | 3 | 15 |
| D4. Doorway crop, wide (pad 0.15), 960 | 171 (84)\* | 25 | 1606 | 417 | 34 | 10 | 2 | 7 | 15 |
| D5. Fused (global + D4 inside the crop), ByteTrack | 529 (202) | 58 | 1606 | 431 | 32 | 11 | 2 | 7 | 15 |
| E. Fused, BoT-SORT | 471 (181) | 38 | 1606 | 431 | 28 | 11 | 2 | 5 | 22 |

\* Doorway-only runs track only the crop, so whole-scene counts are not comparable with A and B.

Scene-wide flags (`inspect_events.py`, same definitions as in Stage 4A):

| Config | Possible fragments | Jumps | Long recoveries |
| --- | --- | --- | --- |
| A | 81 | 86 | 31 |
| B | 62 | 91 | 26 |
| D5 | 93 | 79 | 61 |

**Downstream (current Stage 4B processor, run read-only into `outputs/experiments/stage_4a_1/visitor_events/`).** All four inputs used the same code version (`visitor_events` source hash `7e7f0809`), checked before and after. The other session changed that code during this work; an earlier pass used `6b5fc2e7`. The G421 configuration is unchanged (`00663b44…`).

| Input | Sessions | Ended track lost | Confirmed entries / exits (`glass_right`) | Uncertain entries (first seen in doorway / track ended in doorway) | Uncertain exits | Counter stays |
| --- | --- | --- | --- | --- | --- | --- |
| A. ByteTrack | 165 | 141 | 2 / 1 | 7 (5 / 2) | 4 | 12 |
| B. BoT-SORT | **144** | **123** | 2 / 1 | 6 (5 / 1) | **3** | 12 |
| D5. Fused, ByteTrack | 189 | 168 | 2 / 1 | 7 (5 / 2) | 6 | 13 |
| E. Fused, BoT-SORT | 172 | 151 | 2 / 1 | 7 (5 / 2) | 6 | 13 |

**Re-ID and GMC** (BoT-SORT, windows, detections replayed with frames decoded):

| Window | Config | IDs (confirmed) | Tracking ms/frame | Doorway breaks at 10.0–10.5 s and 14.4–14.7 s |
| --- | --- | --- | --- | --- |
| 8–18 s | ByteTrack | 28 (17) | 1.9 | both present |
| 8–18 s | BoT-SORT | 25 (16) | 2.9 | both present |
| 8–18 s | **BoT-SORT + Re-ID** (encoder: local `yolo11n.pt` embedding, appearance 0.8) | 22 (17) | **4006** (CPU shared with another run) | both present, identical IDs at the doorway |
| 0–60 s | BoT-SORT GMC `none` versus `sparseOptFlow` | 49 (28) both | 2.7 s vs 9.0 s per run | byte-identical tracks |

The 145–151 s Re-ID window was stopped because of its cost and has no result. The native-feature Re-ID path (`model: auto`) was not tested: it needs Ultralytics' own `model.track` predictor, and replayed detections carry no features.

## 4. Visual findings

* **Side-by-side videos** (doorway region; ByteTrack, BoT-SORT and wide crop with ByteTrack at the same timestamps; IDs younger than 1 s labelled "NEW" in red):
  * `outputs/experiments/stage_4a_1/videos/door_9-18s_bytetrack_botsort_crop15.mp4`;
  * `door_145-151s_bytetrack_botsort_crop15.mp4`;
  * key frames: `frames/side_by_side_key_frames.jpg`.

  All three start a new ID at the same moments: 10.8 s (person behind the man at the door), 15.2 s and 148.5 s (two people crossing in the doorway). The person is physically hidden; more pixels do not reveal them. At 15.8 s BoT-SORT keeps `#21`, where ByteTrack starts `#27` and the crop run also fragments.
* **Doorway crop.** The upscaled crop produces more partial-body boxes (height jumps 5 → 11–15) and more doorway IDs (28 → 34–35). Tight crops cut the approach path beyond the right end of the door (approach detections fall to 345–366 from 449; first seen in doorway rises to 4–6). Even the wide crop gives fewer through-door trajectories than the full frame (10 vs 11).
* **BoT-SORT.** Its xywh Kalman state tolerates box-size changes better, which is where most of the 23 % reduction in possible fragments comes from. Its jump flags are the same partial/full box switches as ByteTrack's (`frames/botsort_jumps_first10.jpg`), not identity switches. It makes the **same identity switch** as ByteTrack: the leather-jacket man's ID passes to the man in the beanie at about 13–16 s, after which BoT-SORT follows the beanie man out through the door (`frames/botsort_leather_jacket.jpg`).
* **Re-ID.** In the installed BoT-SORT, appearance only replaces the IoU distance for pairs that already overlap with IoU ≥ 0.5 (`proximity_thresh`), so it cannot re-link a person after a miss with a displaced box, which is the doorway failure. Observed: identical doorway behaviour with and without Re-ID.

## 5. Runtime and memory (CPU)

| Workload | Time | Peak RSS |
| --- | --- | --- |
| Baseline `track` 960, whole recording, with annotation (Stage 4A) | 404.7 s | 1.20 GiB |
| Doorway crop 640, whole recording (extra pipeline) | 175 s (17.3 FPS) | 0.95 GiB |
| Doorway crop 960, wide / tight, whole recording | 302 s / 329 s (about 9–10 FPS) | about 1.0 GiB |
| Doorway crop 960, pad 0.08 | 1854 s, **invalid as a timing**: it shared the CPU with the Re-ID run | 0.96 GiB |
| BoT-SORT replay, whole recording | 5.9 s (tracking 1.0 ms/frame vs 1.7 ms ByteTrack) | 0.80 GiB |
| BoT-SORT + Re-ID, 100 frames | 410 s (about 4 s/frame; CPU shared) | 1.34 GiB |
| GMC sparseOptFlow, 600-frame replay | 9.0 s vs 2.7 s without | 0.87 GiB |

A doorway pipeline is an *additional* detector pass over the recording: it roughly doubles detection cost (plus 175–330 s per 5 minutes) on top of the global pass.

## 6. Recommendation

* **Detection.** Keep the full-frame YOLO11n at 960, confidence 0.10 (Stage 4A). Do not adopt the doorway crop.
* **Tracking.** BoT-SORT with Re-ID off and GMC off (`gmc_method: none`, same thresholds as Stage 4A) is the best tested alternative:
  * sessions 165 → 144;
  * lost sessions 141 → 123;
  * possible fragments 81 → 62;
  * faster than ByteTrack in replay.

  It does **not** improve confirmed door entries (2 in every configuration). It is not adopted as the production default here: the production defaults were out of scope, and its quality evidence is label-free. Adopting it is a small change, because it already runs behind the same adapter.
* **Re-ID.** Not recommended: no doorway benefit, about 4 s/frame on CPU.
* **The doorway undercount** is mainly a physical-occlusion and event-layer problem. Five of the seven uncertain entries are "first seen in doorway" in every configuration, and two tracked-but-rejected cases are event-layer decisions. Further gains need logic beyond detection and tracking, for example linking an ID that ends in the doorway to an ID that starts there within a short time, or a second camera view. That work belongs to Stage 4B.

## 7. Tests (run 2026-12-19)

* `ruff check .`: pass.
* `ruff format --check .`: 171 files formatted.
* `mypy` strict: 154 files, no issues.
* `pytest -m "not integration and not vision"`: **1193 passed**. This includes the other sessions' tests; the Stage 4A.1 unit file alone: 15 passed.
* `pytest -m vision` with the real G421 calibration recording and YOLO11n: **38 passed**, including 3 new BoT-SORT tests.
* Real-video experiments: the 13 completed tracking runs listed in `outputs/experiments/stage_4a_1/verification/` all pass the Stage 4A reconciliation.

## 8. Compatible tracking outputs for Stage 4B.1

All are completed Stage 4A-format runs (`outputs/tracks/<run>/G421.jsonl`, `.summaries.jsonl`, `outputs/reports/<run>/G421.tracking.json`):

* `s4a1_botsort_nogmc_full`: **recommended alternative** (BoT-SORT, whole scene, whole recording);
* `s4a1_fused_p15_bytetrack`, `s4a1_fused_p15_botsort`: whole scene with doorway-crop detections inside the door area (no double detections);
* `s4a1_door_p15_i960_full`, `s4a1_door_p08_i960_full`, `s4a1_door_p08_i640_full`, `s4a1_door_p04_i960_full`: doorway-only runs (only the crop is observed; use only for the `glass_right` gate);
* windows: `s4a1_w08_bytetrack`, `s4a1_w08_botsort_nogmc`, `s4a1_w08_botsort_reid` (8–18 s), `s4a1_w145_botsort_nogmc` (145–151 s), `s4a1_botsort_nogmc_0_60`, `s4a1_botsort_sof_0_60`.

Known quirk: the tracking report's `parameters.tracker` field is fixed to `"bytetrack"` in the shared report model. For these runs, `parameters.implementation` names the real tracker (for example "BoT-SORT (Ultralytics 8.4.248; gmc=none; reid=off; …)").

Partial or stopped runs, kept as they are: `s4a1_botsort_reid_a080_0_60` (stopped, partial files) and `s4a1_w145_botsort_reid` (not started).

## 9. Limitations

* No ground truth. The tables are label-free heuristics plus manual review of the eight windows, the side-by-side videos and the review crops.
* Only one recording, one camera and one door; about 6 real entries in 5 minutes is a small sample.
* Re-ID was evaluated only with a generic detector embedding (no person Re-ID weights were downloaded) and only on one 10 s window. The native-feature path is untested.
* Some timings were taken while the CPU was shared; they are marked in section 5.
* The Stage 4B code changed while this ran. The downstream comparison used one fixed version for all four inputs, which may differ from the frozen Stage 4B release.
