# Stage 4C verification: integrated evaluation and final pipeline selection

Date: 2026-12-19. Environment: WSL2, Intel Core Ultra 7 258V (8 threads), 23 GiB RAM, CPU only. Python 3.12.14, Ultralytics 8.4.248, PyTorch 2.16.0, NumPy 2.5.5, OpenCV 5.1.0.95, lap 0.5.14. Detector `models/visitors/yolo11n.pt` (SHA-256 `0ebbc80d…`). Footage: MEVA (CC BY 4.0, Kitware Inc. and IARPA). Nothing was downloaded or installed into the project. The charts used an ephemeral, offline `uv run --no-project --offline --with matplotlib` environment from the local uv cache; `pyproject.toml` and `uv.lock` are unchanged.

All Stage 4C artifacts are under `outputs/stage_4c/` (scripts, logs, calibration and main scores, references, review sheets, visuals). Event runs are under `outputs/visitor_events/s4c_*`, and main tracking runs under `outputs/{observations,tracks,reports}/s4c_g421_main_trk_*`.

## A. Final verdict

**PASS for engineering, reproducibility and the held-out evaluation procedure. PARTIAL for business metrics.**

* **Selected pipeline: D**, BoT-SORT (Re-ID off, GMC none) + the Stage 4B.1 profile R. It was frozen on calibration evidence before the main recording was labelled.
* **Held-out main recording (5 min, 3 real door crossings, 8 queue-to-counter transitions):**
  * both real entries confirmed (2/2), with 0 false entries;
  * the one real exit was missed, and one false exit was confirmed;
  * 5 of 8 queue-to-counter transitions were found, with 0 false.
* **Baseline A on the same recording:** 2/2 entries but 2 false entries, and 3 of 8 transitions.
* **Queue length is not defensible.** The estimated queue peaks at 1, against about 3 people visibly waiting.
* **Not measurable:** waiting time, complete visits and conversion. They are unsupported by the data.
* **Sample size.** Each figure rests on 2–9 events. Every proportion has a wide interval (section D).

## B. Four-pipeline calibration comparison (G421 calibration recording, 0–300 s)

### Inputs and methodology

**Tracking inputs.** The implementation was verified from `parameters.implementation`, not from `parameters.tracker`, which reads "bytetrack" for both runs:

| Run | Implementation | Note |
| --- | --- | --- |
| `g421_cal_trk_final_full` | "ByteTrack (Ultralytics 8.4.248)" | |
| `s4a1_botsort_nogmc_full` | "BoT-SORT (Ultralytics 8.4.248; gmc=none; reid=off; proximity=0.5; appearance=0.8)" | Replays the identical detections: observations SHA-256 `b7f2e950…`, which equals the ByteTrack run's observations file |

Both use imgsz 960, detector conf 0.10, high/new 0.30, low 0.10, match 0.80, retention 3000 ms, 10 FPS and CPU.

**Event code and configurations.** All four calibration runs and all eight main runs used the same `visitor_events` source: package hash `ea0b995b…`, computed by `outputs/stage_4c/scripts/code_hash.py` before and after every run (`logs/*.meta.txt`). Configurations:

| Profile | File | SHA-256 |
| --- | --- | --- |
| Original Stage 4B | `config/cameras/visitor_events/G421.json` | `00663b44…` |
| R | `config/cameras/visitor_events/experimental/G421.R_recommended.json` | `0d6b16ee…` |

**Scoring.** `outputs/stage_4c/scripts/evaluate4c.py` imports the frozen Stage 4B.1 scorer `outputs/visitor_events/ve4_reference/evaluate.py` unchanged:

* confirmed `glass_right` crossings are matched one-to-one by direction within ±2.0 s;
* queue-to-counter transitions (waiting stays with outcome `reached_service`, at the stay end) are matched within ±3.0 s;
* unmatched predictions near an already matched reference crossing count as duplicates.

The script adds combined entry+exit P/R/F1, queue statistics, associations and `/usr/bin/time` figures. The reference `ve4_reference/g421_cal_reference.json` (SHA-256 `18b492b7…`) is unchanged.

### Results

Columns: C/M/F/D = correct / missed / false / duplicate; Unc = uncertain candidates (never counted).

| Pipeline | Entries C/M/F/D | Unc | Entry P / R / F1 | Exits C/M/F/D | Unc | Exit P / R / F1 | **Combined P / R / F1** | Queue→counter | Waiting episodes |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| A ByteTrack + 4B | 2/4/0/0 | 5 | 1.00 / 0.33 / 0.50 | 0/3/1/0 | 4 | 0.00 / 0.00 / 0.00 | 0.67 / 0.22 / 0.33 | 0/3 | 3 |
| B ByteTrack + R | 4/2/0/0 | 0 | 1.00 / 0.67 / 0.80 | 2/1/0/0 | 0 | 1.00 / 0.67 / 0.80 | **1.00 / 0.67 / 0.80** | 0/3 | 4 |
| C BoT-SORT + 4B | 2/4/0/0 | 4 | 1.00 / 0.33 / 0.50 | 0/3/1/0 | 3 | 0.00 / 0.00 / 0.00 | 0.67 / 0.22 / 0.33 | **2/3**, 0 false | 3 |
| **D BoT-SORT + R** | 4/2/0/0 | 0 | 1.00 / 0.67 / 0.80 | 2/1/0/0 | 0 | 1.00 / 0.67 / 0.80 | **1.00 / 0.67 / 0.80** | **2/3**, 0 false | 4 |

| Pipeline | Sessions (track_lost) | Counter sessions / stays / total dwell | Counter dwell median (range) | Queue peak / time-weighted mean | Accepted links (judged wrong) | Event runtime / peak RSS |
| --- | --- | --- | --- | --- | --- | --- |
| A | 165 (141) | 10 / 12 / 277.1 s | 28.4 s (9.7–43.4) | 2 / 0.262 | – | 1.13 s / 43 MB |
| B | 159 (140) | 10 / 11 / 278.8 s | 28.7 s (9.7–43.4) | 2 / 0.288 | 5 (1 probably wrong: #128→#129) | 1.56 s / 157 MB |
| C | 144 (123) | 9 / 12 / 280.5 s | 28.4 s (8.9–43.4) | 2 / 0.250 | – | 1.13 s / 43 MB |
| D | **140 (123)** | 9 / 11 / 287.0 s | 28.7 s (9.7–43.4) | 2 / 0.276 | **4 (0)** | 1.51 s / 158 MB |

**Runtime.** Event runtimes are from the idle-CPU repeat runs. First-run timings were taken while YOLO ran concurrently and are not used.

* Tracking cost differs only in the tracker step:
  * ByteTrack: 1.66 ms/frame (Stage 4A direct run, 404.7 s wall including detection and annotation);
  * BoT-SORT replay: 1.0 ms/frame, 3.6 s for the 5-minute recording.
* Completed visits are 0 in every pipeline, which matches the reference (0 observable complete right-door journeys).

### Reproduction of earlier results

Every comparison normalises the run ID and the run-dependent `event_id` hash (`scripts/compare_runs.py`):

| Stage 4C run | Compared with | Result |
| --- | --- | --- |
| A | `ve4_A_baseline_final` and `ve3_g421_cal_final_full` | Identical in all 6 JSONL files |
| B | `ve4f_R_recommended` (Stage 4B.1) | Identical in all 7 JSONL files, including `associations.jsonl`; every number equals Stage 4B.1's R row |
| C | Stage 4A.1's downstream run `ve2_s4a1_s4a1_botsort_nogmc_full` | Identical. Stage 4A.1 used code version `7e7f0809`; the baseline path is byte-stable across 4B.1. |

No discrepancy was found.

### Visual review of every recovered or incorrect event

Review sheets are in `outputs/stage_4c/calibration/review/`.

**D crossings** (`D_crossings_and_links.jpg`):

| Reference | D result | Journey | Verdict |
| --- | --- | --- | --- |
| X2 | Exit 48.4 s | JG421-31 (#31 → #43, link at 55.7 s) | Correct. The man walks out along the glass, then |
| E3 | Entry 57.3 s | same journey | comes back in. Correct. |
| E4 | Entry 127.7 s | #126 → #127 | Correct |
| E5 | Entry 147.1 s | #143 → #151 | Correct |
| X3 | Exit 242.7 s | #329 | Correct. The man leaves, and the ID then |
| E6 | Entry 246.3 s | #329 | transfers to the woman entering. Both crossings are real. |

These are the same events as B, on different tracker IDs. D's fourth link (#6 → #18 at 10.0 s, a man walking along the inside of the door) is correct and produces no event.

**False exit at 70.5 s** (A and C; C's #55): staff mopping inside, as in Stage 4B.1. B and D remove it.

**Queue-to-counter recovery by BoT-SORT** (`botsort_queue_to_counter.jpg`):

| Reference | BoT-SORT track | Predicted | Verdict |
| --- | --- | --- | --- |
| Q1 (29.5 s) | #5: the woman in the grey-brown jacket waits from 2 s, counter 30.4–52.6 s | 27.7 s | Correct |
| Q2 (53.0 s) | #7: the man with the backpack waits from 0 s, counter from 53.2 s | 53.2 s | Correct |

ByteTrack loses both people at the counter (#5 → #36, #7 → #52), which is why A and B find 0/3. Q3 (the man in the cap, 120 s) stays missed: the chain rule keeps him a queue *candidate*. D's extra waiting episode, #164 at 167.8–181.4 s (the woman in the blue hood beside the counter, outcome unknown), corresponds to the reference's "ambiguous queue" woman. It is not scored.

## C. Selected configuration and reasoning

The selection was frozen in `outputs/stage_4c/selection/selection_frozen.json` (SHA-256 `af2c4c7a…`, read-only) before the main reference was labelled and before any main prediction was opened.

* **D = BoT-SORT without Re-ID/GMC + profile R.**
* **Crossings.** B and D are tied on calibration crossings (combined P 1.00, R 0.67, F1 0.80), and both clearly beat A and C (0.67 / 0.22 / 0.33).
* **Tie-breaker: queue-to-counter transitions**, a business event. D finds 2/3 with 0 false, while B finds 0/3. Both recovered transitions were checked by eye as the same person from queue to counter.
* **Stitching.** D's 4 doorway links are all correct. B has one probably wrong link (#128 → #129).
* **Not used as criteria:** fewer IDs, sessions or lost tracks (140 vs 159). They are reported only.
* **Cost.** BoT-SORT is cheaper per frame than ByteTrack (1.0 vs 1.7 ms) and runs behind the same Stage 4A adapter (`vision/experiments/trackers.py`).

Caveats, recorded at freeze time:

* the downstream gain from BoT-SORT on calibration is 2 events;
* profile R was developed on the calibration recording, so calibration scores are optimistic;
* BoT-SORT is not the production default of `track`. D is produced by `track` (ByteTrack detection run) followed by `experiments tracker-replay --gmc none` on the same detections.

## D. Main-recording evaluation (held out)

### Prior exposure (disclosure)

* **Stage 3.5 (an earlier session)** ran YOLO detection on 200–295 s of `cafe_main` at conf 0.30/imgsz 640, with an annotated video, and extracted 11 stills. No tracking, event or Stage 4 output existed for the main recording. I did not open those outputs in this stage.
* **This stage** first checked that no previous Stage 4C evaluation existed: there were no `s4c_*` runs and no main tracks.
* **Order of work in this stage:**
  1. The ByteTrack tracking run on main (`s4c_g421_main_trk_bytetrack_full`) was started first, only to produce inputs, and was not opened.
  2. The candidate was frozen.
  3. The main recording was labelled from raw-video strips only.
  4. The reference was frozen.
  5. Only then were the BoT-SORT replay, the event runs and the scoring done.

No parameter was changed after the main recording was seen.

### Frozen manual reference

`outputs/stage_4c/main_reference/g421_main_reference.json` (SHA-256 `3840bc8f…`, read-only).

**Method.** The same as calibration:

* right-door strips at 1 frame/s over 0–299 s;
* every candidate re-checked at 2 frames/s (`strips/door_zoom_4fps_*`);
* counter/queue strips every 2 s.

**Right glass door: 3 crossings, all certain, all visitors.**

| ID | Direction | Time | Who |
| --- | --- | --- | --- |
| E1 | Entry | 176.7 s | Woman with headwrap |
| X1 | Exit | 181.2 s | Woman in black coat |
| E2 | Entry | 210.3 s | Woman with orange scarf (possibly the same person as X1) |

No ambiguous crossings.

**Negatives, among them:**

* a man in a cap standing inside the door for about 2 minutes;
* a bald man on the phone pacing along the inside of the glass, standing at the right end of the door 77–95 s;
* a man who walks up to the right door at 252 s and leaves through the *middle* door.

**Queue-to-counter transitions: 8, all certain.**

| ID | Time | ID | Time |
| --- | --- | --- | --- |
| Q1 | 55 s | Q5 | 193 s |
| Q2 | 125 s | Q6 | 225 s |
| Q3 | 143 s | Q7 | 249 s |
| Q4 | 169 s | Q8 | 285 s |

**Complete entrance-to-exit journeys:** 0 observable. E1 and E2 reach the counter, and no right-door exit follows before the end.

### Main tracking runs

| Run | What it is | Result | Wall time | Peak RSS |
| --- | --- | --- | --- | --- |
| `s4c_g421_main_trk_bytetrack_full` | `track`: YOLO11n + ByteTrack, the frozen settings | 3001 frames; 539 IDs (249 confirmed) | 422.6 s (detection 128 ms/frame, tracking 1.9 ms/frame) | 1.16 GiB |
| `s4c_g421_main_trk_botsort_full` | BoT-SORT replay of the same detections (observations SHA-256 `5a11416b…`) | 409 IDs (184 confirmed) | 4.7 s (0.93 ms/frame) | 0.80 GiB |

Both pass Stage 4A reconciliation (`verify_tracking.py`, all checks). The replay repeat (`…_botsort_full_repeat`) is byte-identical.

### Scores (same scorer, same tolerances as calibration)

| Pipeline | Entries C/M/F/D | Exits C/M/F/D | Uncertain (in / out) | Combined P / R / F1 | Queue→counter | Role |
| --- | --- | --- | --- | --- | --- | --- |
| **A baseline** | 2/0/2/0 | 0/1/0/0 | 2 / 2 | 0.50 / 0.67 / 0.57 | 3/8, 0 false | Formal |
| **D selected** | 2/0/0/0 | 0/1/1/0 | 0 / 0 | **0.67 / 0.67 / 0.67** | **5/8, 0 false** | Formal |
| B (ablation) | 2/0/0/0 | 0/1/0/0 | 0 / 0 | 1.00 / 0.67 / 0.80 | 4/8, 0 false | Not used for selection |
| C (ablation) | 2/0/2/0 | 0/1/2/0 | 3 / 1 | 0.33 / 0.67 / 0.44 | 4/8, 0 false | Not used for selection |

**95 % Wilson intervals for D:**

| Measure | Value | Interval |
| --- | --- | --- |
| Entry recall | 2/2 | 0.34–1.00 |
| Crossing precision | 2/3 | 0.21–0.94 |
| Crossing recall | 2/3 | 0.21–0.94 |
| Queue→counter recall | 5/8 | 0.31–0.86 |
| Queue→counter recall, A | 3/8 | 0.14–0.69 |

**Interpretation, stated plainly:**

* On held-out crossings, B scored better than D: no false exit.
* D found one more queue-to-counter transition than B.
* Each difference is a single event, so the main recording neither confirms nor overturns the selection. D stays selected as frozen.
* What the held-out data does support:
  * profile R removes the baseline's false entries (2 → 0) and keeps every correct entry;
  * BoT-SORT helps queue-to-counter continuity: C 4/8 vs A 3/8, and D 5/8 vs B 4/8.

### Every incorrect or recovered main event, reviewed by eye

Sheets: `outputs/stage_4c/main/review/D_crossings.jpg`, `A_false_entries.jpg` and `D_queue_to_counter.jpg`.

| Time | Pipelines | What happened |
| --- | --- | --- |
| 177.0 s, 210.7 s | All four | Correct entries E1 and E2. In D they are journeys #248 → #262 and #306 → #314. Both links join the same woman outside and inside the door. |
| 39.8 s | A, C: false entry | The man in the cap stands at the glass, inside. He was first seen at the pillar and got a new ID (ByteTrack #62 → #126) at the door, so the two-line rule saw threshold → interior. R removes it, because a track first seen inside never enters. |
| 96.1 s | A, C: false entry | The bald man on the phone walks back from the right end of the door, inside the room (ByteTrack #201 → #217, BoT-SORT #3). |
| 79.7 s | **D: false exit**; C confirmed exits of the same person at 56.8 s and 77.2 s | The same bald man (BoT-SORT #3) stands in the corner between the right end of the door and the wall for 80–95 s. His floor point lies on the outside side of the threshold's extension, with `lateral_margin` 0. **A new failure mode, not seen in calibration.** |
| 181.2 s | **Missed exit in all four** | The woman (#267) is first detected at 180.0 s beside the door, after walking behind the waiting people. She exits 1.2 s later, with no inside evidence. The two-line rule marks it uncertain (`no_interior_crossing`); the region rule records nothing. Cause: late detection or occlusion. |
| Queue→counter Q1, Q4, Q5, Q6, Q7 | D | Correct, the same person from queue to counter: #49 plum coat, #171 purple top, #90 cap, #235 leather jacket, J248 headwrap. #90's "waiting" episode starts at 58.8 s, while he was still standing near the door, so its duration is not a wait time. |
| Q2 (125 s) | Missed in all four | #123 (the woman in the navy jacket) is tracked while waiting, but her track ends before she steps to the counter. |
| Q3 (143 s) | Missed in all four | The green-jacket man never forms a waiting episode (fragmentation). |
| Q8 (285 s) | Missed in all four | The woman moves out of the queue polygon before reaching the counter, so the outcome is `left_queue_area`. |
| 54.8 s | D link #109 → #122 | Partial boxes at the middle door. Not verifiable by eye; no event. |

## E. Business metrics on the main recording (pipeline D)

| Metric | Value | Status |
| --- | --- | --- |
| Confirmed entries, monitored right door | 2 (reference 2) | Supported: 2/2 correct, 0 false |
| Confirmed exits, monitored right door | 1 (reference 1, but the confirmed one is false and the real one is missed) | **Not supported** on main |
| Queue-to-counter transitions | 5 found of 8, 0 false | Supported as a lower bound |
| Counter interactions (sessions) | 10 sessions, 11 stays, 287.4 s total dwell, median 22.3 s (3.6–69.1 s) | Plausible: about 9 customers were seen at the counter (unscored count from the stills). One person can still give two sessions. Not purchases. |
| Queue length | Peak 1, time-weighted mean 0.62 | **Not supported**: about 3 people visibly waiting at 45–105 s (`queue_length_main.png`) |
| Waiting time | 6 complete waiting stays, median 51.8 s | **Not supported**: episode starts are unreliable (for example #90) |
| Completed visits, visit duration, conversion, walkouts | 0 completed visits | **Not available**: 0 observable in the reference too |
| Movement heatmap | 3332 reliable person-seconds | Supported as a qualitative picture. The queue line is under-represented (feet clipped or hidden), and so are image edges and the area behind the sign. |

## F. Remaining limitations

* **Sample size.**
  * Calibration has 9 crossings and 3 transitions; main has 3 crossings and 8 transitions.
  * Every precision and recall figure moves by 0.11–0.50 per event.
  * There is one camera, one door and one afternoon.
* **R was developed on calibration.** Main is the only held-out evidence, and it surfaced a new false-exit mode: a person standing in the corner beside the door.
* **Detection and occlusion.** People who are first detected next to the door (main X1) or hidden behind someone at the door (calibration E1) are missed. Short staff steps outside are also missed (calibration X1/E2).
* **Identity.** Identity switches still occur: #329 is passed from an exiting man to an entering woman, which happens to be harmless there. Fragmentation remains, with 156 of 176 main sessions ending `track_lost`. No IDF1/HOTA/MOTA claim is made: there is no identity ground truth.
* **Queue.** The waiting estimator undercounts a steady 3-person line. The chain rule and fragmentation keep people as candidates.
* **Offline only.** Stitching reads the whole recording first. Live use would need a bounded look-ahead.
* **Geometry.** The geometry is still the visual draft. Image-space distances are not undistorted.
* **BoT-SORT path.** BoT-SORT lives in `vision/experiments/` and is invoked via `tracker-replay`. It is not yet a `track --tracker` option.

## G. Runtime and hardware

WSL2, CPU only, Intel Core Ultra 7 258V (8 threads), 23 GiB RAM. No GPU was used; CUDA is untested.

| Step (5-minute recording) | Wall time | Peak RSS |
| --- | --- | --- |
| Detection + ByteTrack (`track`, 960, 10 FPS) | 422.6 s (0.71× real time) | 1.16 GiB |
| BoT-SORT replay of the same detections | 4.7 s | 0.80 GiB |
| Event engine, baseline config | 1.1–1.3 s | 43 MB |
| Event engine, profile R (stitching loads the whole run) | 1.5–1.9 s | 157–175 MB |
| Verification video (`visitor_events annotate`) | 94 s | 231–367 MB |
| Presentation render, full 300 s (two renders in parallel) | 190–199 s | 0.49–0.51 GiB |

The pipeline is offline and slower than real time on this CPU. Detection dominates.

## H. Visual demonstration artifacts

All are in `outputs/stage_4c/visuals/`.

**Videos.** All are H.264 at 30 fps. All decode completely (ffprobe frame count) and match the source frame count (9001 frames, 300.0 s).

| File | Content |
| --- | --- |
| `full_main_D_selected.mp4` | Item 1: full annotated video, selected pipeline, main recording (1920×1072, 300.0 s) |
| `side_by_side_main_A_vs_D.mp4` | Item 2: baseline (left) vs selected (right), the same frames (1920×580, 300.0 s) |
| `demo_main_D_172-230s.mp4` | Item 3: 57.9 s demo covering both real entries, 4 counter arrivals and a live queue. It also honestly shows the missed exit at 181 s. |

**Overlays.**

* The overlay shows:
  * tracker IDs, and journey IDs as `#262 J248`;
  * the monitored door's counting line, the service counter and the queue area;
  * live confirmed entries and exits, the estimated waiting count and counter interactions;
  * event banners.
* All values come from `VisitorEventEngine` replaying the same records and configuration. The final drawn counts were reconciled with each run's report: D 2/1/10 sessions, A 4/0/9.
* Every drawn record was matched to its decoded frame (index, timestamp, size). The on-frame clock was spot-checked against the output frame index (frame 5835 = 3:14.5, frame 1230 = 0:41.0).
* The renderer is `outputs/stage_4c/scripts/present_render.py`. The built-in verification renders are `main_D_selected_annotated.mp4` and `main_A_baseline_annotated.mp4` (mpeg4, about 470 MB each; for review, not presentation).

**Images.**

| File | Content |
| --- | --- |
| `heatmap_main_D.png` | Item 4: movement heatmap from actual reliable floor positions |
| `timeline_events_main.png` | Item 5: entry/exit timeline against the reference, plus queue-to-counter |
| `queue_length_main.png` | Item 6: queue length over time, with the manual approximate counts |
| `metrics_calibration_vs_main.png` | Item 7: the four pipelines, calibration vs main |

**Screenshots (item 8)**, in `screenshots/`:

| File | Shows |
| --- | --- |
| `01_entry_confirmed_E1_180.5s.png` | Entry banner, E1 |
| `02_entry_confirmed_E2_214.5s.png` | Entry banner, E2 |
| `03_queue_and_counter_194.5s.png` | Queue and counter |
| `04_busy_queue_100.0s.png` | Busy queue |
| `05_side_by_side_42.5s_baseline_false_entry.png` | Baseline false entry, side by side |
| `06_side_by_side_180.5s_both_correct_entry.png` | Both pipelines correct, side by side |
| `07_side_by_side_88.0s_selected_false_exit.png` | Selected false exit, side by side (for honesty) |

Every frame shows the MEVA credit.

## I. Tests and engineering verification

| Check | Result |
| --- | --- |
| `ruff check .` | All checks passed |
| `ruff format --check .` | 172 files already formatted |
| `mypy` (strict) | No issues in 154 source files |
| `pytest -m "not integration and not vision"` (unit + API) | **1194 passed** |
| `pytest -m vision` (real G421 calibration video + YOLO11n) | **38 passed** |
| `pytest -m integration` (disposable `postgres:18-alpine` on 127.0.0.1:55439, tmpfs; removed afterwards) | **27 passed** |
| Tracking reconciliation (`verify_tracking.py`) | 3 main runs, all checks pass |
| Event output reconciliation (`ve3_verification/reconcile.py`) | 8 runs (4 calibration + 4 main), 0 problems (`logs/reconcile.json`) |
| Determinism | Calibration A/B/C/D and main A/D repeats identical in every JSONL file. BoT-SORT replay repeat byte-identical. |
| Video readability and timestamps | See H |
| Frozen inputs | Unchanged after the work: configurations, both references, weights, recordings and the event code hash |

**Defect found and fixed.** The experiments CLI docstring documented `tracker-replay … --tracker botsort`. The parser rejects that option, so the documented BoT-SORT command failed (it did here: exit 2).

* Fixed in `src/delever_visitors/vision/experiments/__main__.py` (documentation only).
* Regression test: `tests/unit/test_experiments_doorway.py::test_cli_docstring_examples_parse` parses every documented example with the real parser. It failed before the fix and passes after.

**Not modified:** frontend, database schema, Stage 5 code, recordings, weights, references, frozen configurations, earlier outputs. No other tracker was introduced, and no model experiment was run.

## J. Configuration and output paths for Stage 5 integration

| Item | Path |
| --- | --- |
| Event configuration | `config/cameras/visitor_events/experimental/G421.R_recommended.json` (SHA-256 `0d6b16eec8c418fd…`) |
| Detector settings | `track --weights models/visitors/yolo11n.pt --device cpu --conf 0.10 --imgsz 960 --target-fps 10 --track-high-thresh 0.30 --track-low-thresh 0.10 --new-track-thresh 0.30 --match-thresh 0.80 --lost-track-ms 3000` |
| Tracker | `python -m delever_visitors.vision.experiments tracker-replay --observations outputs/observations/<run>/G421.jsonl --run-id <run>_botsort --camera-id G421 --gmc none` |
| Event processing | `python -m delever_visitors.vision.visitor_events process --tracks outputs/tracks/<run>_botsort/G421.jsonl --config <R config> --run-id <run_id>` |
| Main-recording outputs, selected | `outputs/visitor_events/s4c_main_D_botsort_R/G421/`: `events.jsonl` (ingestible with `cli/import_visitor_events.py`), plus `crossings`, `sessions`, `zone_interactions`, `queue_samples`, `spatial_observations`, `associations` (`.jsonl`) and `report.json` |
| Main-recording outputs, baseline | `outputs/visitor_events/s4c_main_A_bytetrack_base/G421/` |
| Calibration outputs | `outputs/visitor_events/s4c_cal_{A,B,C,D}_*/G421/` |
| Selection record | `outputs/stage_4c/selection/selection_frozen.json` |
| Scores | `outputs/stage_4c/calibration/eval_four_pipelines.json`, `outputs/stage_4c/main/eval_main.json` |

Stage 5 should label entries "monitored right door". It should show exits and queue length with an explicit "low confidence" marker, or hide them. Waiting time and visit metrics should stay hidden.

## K. Numerical claims defensible before judges

**Defensible, with the stated sample size:**

* "On a held-out 5-minute café recording, the system confirmed both real entries through the monitored door, with no false entries." (2/2; baseline: 2 false entries)
* "It identified 5 of 8 customers moving from the queue to the counter, with no false transitions; the baseline found 3 of 8."
* "Profile R removed the baseline's false door counts: 1 false exit on calibration and 2 false entries on the held-out recording." Pair it with the caveat that one new false exit appeared on held-out data.
* "Calibration recording: 6 of 9 door crossings confirmed with 0 false (precision 1.00, recall 0.67)." State that this recording was used for development.
* "Processing runs offline on a laptop CPU at about 0.7× real time (7 min per 5 min of video), detection-dominated."
* "Every output is deterministic and reconciled across files; 1194 unit/API, 38 vision and 27 PostgreSQL tests pass."

**Not defensible:**

* any accuracy percentage generalised beyond these two recordings;
* exit counts on main (0 of 1 correct, 1 false);
* queue length (undercounts about 3 people as 1);
* waiting time;
* visit duration, completed visits, conversion, purchases, walkouts or lost sales;
* total venue visitors (only the right glass door is monitored);
* identity-tracking accuracy (no IDF1/HOTA/MOTA);
* real-time or GPU performance (untested).
