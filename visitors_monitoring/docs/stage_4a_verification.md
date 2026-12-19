# Stage 4A verification: anonymous person tracking (WSL, CPU)

Date: 2026-12-19. Machine: WSL2, 8 CPU threads, 23 GiB RAM, no GPU. Python 3.12.14, Ultralytics 8.4.248, lap 0.5.14, OpenCV 5.1.0.95, YOLO11n (`models/visitors/yolo11n.pt`). Footage: MEVA (CC BY 4.0, Kitware Inc. and IARPA).

**Verdict: PASS for the WSL/CPU scope.** Every check below was executed. The tracking contract, lifecycle, replay, direct tracking and annotated video work on real footage. Five defects were found and fixed (section 3). Identity quality is that of an IoU-only tracker: fragmentation is common and one clear identity switch was seen in ten reviewed trajectories (section 6). These are measured limits, not code defects. The CUDA path was deliberately deferred.

Nothing here is a tracking-accuracy metric. There is no ground truth: no IDF1, HOTA, MOTA or identity-switch count is claimed, and track IDs are not visitors.

## 1. Checks executed

| Check | Command | Result |
| --- | --- | --- |
| Lint | `uv run --no-sync ruff check .` | Pass (full tree) |
| Format | `uv run --no-sync ruff format --check .` | Pass, 135 files |
| Types | `uv run --no-sync mypy` | Pass, strict, 125 source files |
| Unit and API | `uv run --no-sync pytest -m "not integration and not vision" -q` | 1015 passed (includes the Stage 4B session's new tests; Stage 4A and vision-pipeline unit files alone: 141 passed) |
| Vision, real input | `DELEVER_VISITORS_TEST_VIDEO=<G421 calibration> DELEVER_VISITORS_TEST_WEIGHTS=models/visitors/yolo11n.pt pytest -m vision -v` | 35 passed, 0 skipped: 4 real-input, 4 synthetic video, 27 ByteTrack |
| PostgreSQL | throwaway `postgres:18-alpine` container on 127.0.0.1:55433 (tmpfs, removed afterwards), `pytest -m integration` | 17 passed |
| Lockfile | `uv lock --check --offline` | Consistent |

On first execution, before any fix: Ruff found 1 long line, format 1 file, mypy 1 error in a test. There were 919 unit/API, 25 vision and 17 PostgreSQL tests, and all of them passed.

The final suite ran while a separate Stage 4B session was writing `vision/visitor_events/` in the same folder. Its files are included in the full-tree results above and were not modified here.

## 2. ByteTrack adapter audit

The installed `ultralytics/trackers/byte_tracker.py`, `basetrack.py` and `utils/stracks.py` (8.4.248) were read in full. Each item was then exercised against the real `BYTETracker` through the adapter and `TrackBook`. A scratch audit script did this first, and the cases are now regression tests in `tests/vision_integration/test_tracking_bytetrack.py`.

| Item | Evidence | Result |
| --- | --- | --- |
| Normalised to pixel coordinates | 1920×1072 frame: pixel xywh error 1.2e-5 px (float32). A stationary person, then lost: the predicted box equals the last box within 1e-8 | Correct |
| Matched detection index | Low (0.20, 0.25) and high boxes interleaved, record order reversed every frame: every ID stays on its own person, with 20 low matches | Correct in 8.4.248 (`idx` is in full-set space) |
| Index guard | New: a matched track's `score` must equal the confidence at `idx`, else `TrackingError`. A test swaps two indices and expects the refusal | Added |
| Independent state (runs, cameras) | Existing tests: separate cameras, fresh run after another run | Correct |
| ID uniqueness | Adapter numbering 1..n, refuses a reissued backend ID; all 36 final tracking runs reconcile, with no ID reused | Correct |
| Tentative, confirmed, lost, removed | Lifecycle tests plus reconciliation of every output | Correct |
| First frame | Tracks of the first processed frame are confirmed at once. After an empty first frame they are tentative, then confirmed | Ultralytics behaviour, documented |
| Low-confidence association | Low boxes extend tracked tracks only, never start or revive one | Correct |
| Empty frames | CAVIAR replay with 297 of 600 empty frames: all preserved, every check passes | Correct |
| Timestamp expiry | Last seen 100 ms: kept at a gap of exactly `lost_track_ms`, expired at +1 ms. A tentative track cut by a long gap ends `unconfirmed` | Correct (inclusive limit) |
| Reappearance after occlusion | Short occlusion recovers the same ID; recoveries seen on real footage (section 6) | Correct |
| Duplicate removal | Two boxes with IoU of about 0.95 for 12 frames, then one disappears: one track ends `merged_duplicate`, the other continues | Correct |
| Long gaps | 4600 ms gap: new identity; 2000 ms: same identity | Correct |
| Predicted versus observed | Predictions only with `--include-predicted`, `confidence: null`, status lost, clipped to the frame | Correct |
| Finalisation | Every active track gets one `run_ended` summary; reconciled on all runs | Correct |
| Bounded memory | 30 000-frame churn run (3564 tracks): active tracks 3–9 at every sample; the removed-track buffer is capped at 1000 by Ultralytics; traced memory levels off at about 1.3 MiB | Bounded |

**Disabled frame buffer.** `track_buffer = 2^31−1` switches off `_remove_stale_lost`. Before every update, the adapter's `_expire` removes every tracked or lost track older than `lost_track_ms` from `tracked_stracks` and `lost_stracks` and marks it removed. An expired track therefore cannot be associated again: it is in neither pool that `update` reads. It is not appended to `removed_stracks`, which nothing in 8.4.248 reads for association. Verified: after expiry both pools are empty, and over a 2500-frame churn test the pools never held more than one track. Because timestamps strictly increase, a stale track lives at most until the next processed frame after its limit. At the end of a run, every remaining track is finalised.

**Compatibility constraint.** `pyproject.toml` now requires `ultralytics>=8.4.248,<8.5` (it was `>=8.3`), and the lockfile specifier was updated offline with the same resolved versions. The adapter reads `BYTETracker` internals:
- `tracked_stracks`, `lost_stracks` and `frame_id` on the tracker;
- `track_id`, `idx`, `score`, `state`, `is_activated`, `xyxy` and `mark_removed()` on each track.

Older releases reported `idx` within the high- or low-confidence subset and used a process-wide ID counter. Only 8.4.248 was available offline, so no other version was tested. Widening the range requires rerunning `pytest -m vision`, and the index guard fails loudly rather than attaching a wrong box.

## 3. Defects found and fixed

| # | Defect | How found | Fix | Regression |
| --- | --- | --- | --- | --- |
| 1 | The report's `unconfirmed_track_ids` counted only tracks *ended* `unconfirmed`. A tentative track still open at the run end was missing, so confirmed + unconfirmed ≠ created | Output reconciliation: 3 of 24 matrix replays failed (off by one) | `unconfirmed_track_ids = created − confirmed`. New field `counts.ended_unconfirmed`, so the end reasons add up to `track_ids_created` | `test_a_tentative_track_open_at_the_run_end_counts_as_unconfirmed` |
| 2 | The dependency range `ultralytics>=8.3` allowed versions whose `idx` semantics break the adapter | Source audit | Range `>=8.4.248,<8.5` and the runtime index guard | `test_a_detection_index_that_misses_its_detection_is_refused` |
| 3 | Two copies of the atomic JSONL writer (observations, tracks) | Code review | One `AtomicJsonlWriter` in `vision/export/observations.py`; `ObservationJsonlWriter` wraps it with an unchanged API | Existing writer tests |
| 4 | A line over 100 characters, and one file not formatted (`lifecycle.py`) | Ruff | Formatted | Ruff |
| 5 | A mypy `comparison-overlap` error in a contract test (tuple compared with `pytest.approx`) | mypy | Separate approx asserts | mypy |

Output formats are unchanged except for the added report field `ended_unconfirmed`. Per-frame tracks and summaries from before and after the fixes are byte-identical (`verification/determinism_mx_vs_mx2.json`).

## 4. Replay and direct tracking

All of these were checked by `scripts/verify_tracking.py`, which checks for each run:
- every tracking line parses with the contract;
- one line per input record, with the same frame index, timestamp, frame size and detection count;
- empty frames preserved;
- every observed box and confidence is a detection of that frame, used at most once;
- IDs are `<camera>-<n>`, appearing in increasing order;
- every summary field recomputed from the per-frame records;
- every report counter recomputed from the outputs.

A mutation test confirmed the checker detects injected errors.

| Run (final code) | Input | Frames | Result |
| --- | --- | --- | --- |
| `g421_cal_replay_s35_c010_i960_0_60_5fps_v2` | Stage 3.5 detections, 5 FPS | 300 | All checks pass |
| `g421_cal_replay_s35_c010_i960_180_240_5fps_v2` | same | 300 | Pass |
| `g421_cal_replay_s35_c010_i640_0_60_5fps_v2` | same | 300 | Pass |
| `g420_entr_replay_s35_c030_0_30_5fps_v2` | G420, conf 0.30 | 150 | Pass; warns that no low band exists |
| `g421_cal_replay_s35_c010_i960_0_60_5fps_video_v2` | with `--annotate --video` | 300 | Pass; tracks identical to the plain replay |
| `caviar_door_replay_empty_frames_check_v2` | Stage 3 CAVIAR run, 297 empty frames | 600 | Pass; empty frames preserved |
| `g421_cal_trk_final_0_60` | direct, defaults, 0–60 s | 600 | Pass |
| `g420_entr_trk_final_0_60` | direct, defaults, 0–60 s | 600 | Pass |
| `g421_cal_trk_final_full` | direct, defaults, whole recording | 3001 | Pass |
| 24 × `g421_cal_mx2_*` | calibration matrix | 600 each | Pass |

The Stage 3.5 sweep files are sampled at **5 FPS**, not 10. They were replayed as section G of the previous report proposed, but not reused for the 10 FPS matrix.

**Determinism.** Two replays of the same input give identical tracks, summaries, counts, durations and diagnostics, ignoring run IDs and timing (`compare_runs.py`).

**Direct versus replay.** For all three final direct runs, replaying the run's own observation file gives byte-identical tracks and summaries and equal reports (`verification/direct_vs_replay_*.json`). YOLO11n on CPU is deterministic too: two 960 runs over 0–60 s produced identical detections in all 600 frames.

**Annotated video.**
- Direct videos last exactly the decoded span: 1800 frames at 30 FPS = 60.000 s for 0–60 s, and 9001 frames = 300.033 s for the whole recording.
- The burned-in timestamps match video time (frame 600 shows 00:00:20.000; `frames/replay_5fps_timestamp_check.jpg`).
- A replay video ends at the last tracked frame: 59.83 s for a 0–59.8 s timeline, because replay decodes only up to the last record. This is consistent and documented.

## 5. Calibration matrix (G421 calibration recording only)

The four detection sets were produced by direct `track` runs at 10 FPS, confidence 0.10, without annotation:
- imgsz 640 and 960;
- segments 0–60 s and 180–240 s.

There were 24 replays: `lost_track_ms` {2000, 3000, 5000} × match threshold {0.70, 0.80}, with high/new 0.30, low 0.10 and `fuse_score` on. Each replay took about 2 s (tracking 0.7–0.9 ms per frame). Full table: `outputs/comparisons/stage_4a_tracking/matrix.md` (also `.csv` and `.json`).

Selected rows:

| seg | imgsz | lost ms | match | IDs | confirmed | short <1 s | recoveries | median conf. duration | mean visible | handoff? | jumps? |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 0–60 | 640 | 3000 | 0.80 | 85 | 35 | 6 | 31 | 10.0 s | 9.64 | 8 | 20 |
| 0–60 | 960 | 3000 | 0.70 | 129 | 61 | 23 | 51 | 2.9 s | 9.55 | 32 | 7 |
| **0–60** | **960** | **3000** | **0.80** | **64** | **32** | **7** | **26** | **9.25 s** | **9.70** | **13** | **24** |
| 0–60 | 960 | 5000 | 0.80 | 64 | 32 | 7 | 26 | 9.25 s | 9.70 | 13 | 24 |
| 180–240 | 640 | 3000 | 0.80 | 128 | 62 | 13 | 56 | 4.1 s | 10.85 | 27 | 17 |
| 180–240 | 960 | 2000 | 0.80 | 146 | 56 | 11 | 39 | 6.3 s | 11.32 | 25 | 11 |
| 180–240 | 960 | 3000 | 0.70 | 252 | 91 | 36 | 112 | 1.5 s | 10.94 | 50 | 2 |
| **180–240** | **960** | **3000** | **0.80** | **140** | **53** | **11** | **43** | **7.0 s** | **11.33** | **22** | **11** |
| 180–240 | 960 | 5000 | 0.80 | 138 | 53 | 11 | 46 | 7.0 s | 11.34 | 23 | 11 |

Definitions (label-free; the `?` columns are review heuristics, not error counts):
- **Short-lived:** confirmed tracks with last − first observation under 1000 ms.
- **Recoveries:** re-associations after at least one missed processed frame.
- **Mean visible:** observed confirmed tracks per frame.
- **handoff?:** possible fragmentation. A confirmed track starts within 10 s after, and within 0.5 box heights of, where another confirmed track was last seen.
- **jumps?:** consecutive observations of one track moving more than 0.5 box heights at more than 3 heights/s.

Lost tracks expired and duplicates merged are in the full table (0–3 merges per run).

**Detector cost (CPU, 60 s at 10 FPS, no annotation):**

| imgsz | Inference ms/frame | End-to-end FPS | Wall s (0–60 / 180–240) | Peak RSS |
| --- | --- | --- | --- | --- |
| 640 | 38–41 | 22.0 / 16.6 | 27 / 36 | about 1.13 GiB |
| 960 | 70–90 | 12.9 / 9.1 | 46 / 66 | about 1.14–1.17 GiB |

The 180–240 s runs also decode the first 180 s, which they skip. Replay peak RSS is about 820 MiB, mostly the Ultralytics/PyTorch import.

**Findings, measured and then inspected:**
- **Match threshold dominates; 0.70 fragments.** At 0.70 the 0–60 s set has twice the IDs (129 vs 64), 3× the short-lived tracks and 2.5× the handoff candidates of 0.80. The 0.70 handoff crops (`frames/handoffs_0_60_i960_l3000_m70.jpg`) are almost all the same person under a new ID; one man with a backpack gets 4 IDs in 4 s.
- **Jumps at 0.80 are box-extent switches, not identity switches.** All 12 reviewed flags (`frames/jumps_0_60_i960_l3000_m80.jpg`) are the same person whose detector box switches between a partial box (upper body, behind a person, sofa or plant) and a full or merged box. The ID holds, but the bottom-centre anchor moves by 0.5–1.2 box heights in 100 ms. 0.70 has fewer jumps only because it rejects these matches and starts new IDs instead.
- **960 beats 640 on continuity.** At 0.80 and 3000 ms, 960 covers about the same confirmed track-time with fewer confirmed IDs (32 vs 35 and 53 vs 62) and longer tracks (mean 18.5 s vs 16.9 s, and 13.3 s vs 11.0 s). It sees more people (mean visible 11.33 vs 10.85) and has fewer jump flags in the busy segment (11 vs 17), at 1.8–2.2× the inference time.
- **`lost_track_ms` matters little.** 2000 → 3000 removes 3 confirmed IDs in the busy segment (56 → 53). 5000 removes none and adds long-gap recoveries (re-associations after more than 1 s: 7 → 10, after more than 3 s: 0 → 2). Eight of the ten recoveries over 1 s at 5000 ms are correct: seated people hidden by standing people. Two are questionable: one at the frame edge, and one where the ID may have passed between a man and the woman in front of him (`frames/recoveries_180_240_i960_l5000_m80.jpg`).

## 6. Visual quality assessment (manual, not a metric)

These were reviewed in the annotated videos (`g421_cal_trk_final_0_60`, `g421_cal_trk_final_full`, `g420_entr_trk_final_0_60`) and in filmstrips cut from the original frames (`frames/trajectories_0_60_a.jpg`, `_b.jpg`). There were ten trajectories, covering the door, queue, crossings, occlusion, seated people, the counter, the coffee station and the foreground sign. The classification is by eye; there is no ground truth.

| Track | Situation | Observation |
| --- | --- | --- |
| G421-1 | Man in a cap standing by the door, 0–59.9 s | One ID, same person throughout |
| G421-3 | Woman with a white scarf walks from the queue to the coffee table behind the foreground sign, 0–59.9 s | One ID; legs hidden by the sign, the box stays on her |
| G421-7 | Man with a backpack in the queue, 0–52.8 s | One ID, then a fragment (`#52`) when a woman stepped in front |
| G421-9 | Woman in magenta mopping by the door, 0–42 s, 2 recoveries | One ID until she leaves at the right frame edge (fragment `#47` at the edge) |
| G421-26 | Elderly woman at the coffee urn (left edge), 15–59 s | One ID. Earlier fragment `#2` (0–8.5 s) while only partly in frame. In the full recording she fragments repeatedly (`#235`, `#365`, `#435`) |
| G421-33 | Man seated on the sofa, 22–60 s | One ID through passing occlusions |
| G421-34 | Man from behind the plant walks out through the glass door, 23–56 s | One ID; fragment `#53` in the doorway glass |
| G421-11 | Woman moves from the counter to the coffee table, 7 recoveries | Plausibly one person; at 58.8 s the box merges with a neighbour |
| G421-36 | Women at the coffee urn | **Starts on a box merging two women**, then follows one correctly. Probable slide onto the scarf woman beside the coffee table at 58 s |
| G421-10 | Man in a leather jacket in the queue | **Identity switch:** at about 15 s the ID passes to a man in a grey beanie crossing him. The same switch happens with 640/0.80, 960/0.70 and 960/5000 (`frames/compare_leather_jacket.jpg`) |

Summary of the review:
- 7 of 10 trajectories are clean; 1 is ambiguous at its end; 2 have an incorrect association (one clear switch, one merged-box start).
- Fragmentation (same person, new ID) is the dominant failure. It happens at the frame edges, in the glass doorway, when one person passes in front of another, and at the coffee urn.
- No configuration in the matrix removed the observed switch.
- G420 (separate stairwell camera): the queue at the doors keeps IDs `#1`–`#9` for at least 40 s.

## 7. Selected configuration

| Setting | Value | Evidence |
| --- | --- | --- |
| Detector confidence | 0.10 | Stage 3.5; at 10 FPS the low band supplied 49 (0–60 s) and 247 (180–240 s) low-confidence matches, which kept partly hidden people tracked |
| `--track-high-thresh` / `--new-track-thresh` | 0.30 / 0.30 | Unchanged |
| `--track-low-thresh` | 0.10 | Unchanged |
| `--match-thresh` | **0.80** | 0.70 doubles the IDs; inspected 0.70 fragments are the same people, and 0.80's extra jumps are box-extent changes |
| `--lost-track-ms` | **3000** | Fewer fragments than 2000; 5000 adds only riskier long recoveries |
| `--imgsz` (`track`) | **960 on every device** (the automatic 640 CPU fallback was removed) | Better continuity and coverage; a 5-minute recording still processes in about 7 min on this CPU. `--imgsz 640` stays available |
| `--target-fps` | 10 | Unchanged |

All thresholds stay configurable. `detect` keeps its own defaults (0.30, 640).

## 8. CPU performance

| Workload | Measured |
| --- | --- |
| Whole 5-minute G421 calibration recording, `track` defaults (960, 10 FPS) with annotation | **404.7 s (6.7 min)**, 7.4 FPS end-to-end, inference 105 ms/frame (encoding competes for the CPU), peak RSS 1.20 GiB |
| 60 s, 960, with annotation | 65 s (G421), 58 s (G420) |
| 60 s, 960, no annotation | 46–66 s |
| 60 s, 640, no annotation | 27–36 s |
| Replay of 600 frames | about 2 s including start-up; tracking 0.7–1.7 ms/frame |

Estimate for a five-minute recording on this CPU:
- at 960: about 4–5.5 min without annotation, about 7 min with it;
- at 640: about 2.5–3 min without annotation.

Re-tracking an existing detection file with other settings takes seconds.

## 9. Artifacts

All under `outputs/`, nothing overwritten:

* Comparison: `comparisons/stage_4a_tracking/matrix.{md,csv,json}`. Superseded pre-fix copies are in `superseded/`.
* Reconciliation reports: `verification/*.json`. Logs and `/usr/bin/time` files: `logs/`.
* Review images: `frames/` (jumps, handoffs, recoveries, trajectories, the leather-jacket comparison, contact sheets).
* Scripts: `comparisons/stage_4a_tracking/scripts/`:
  * `run_matrix.sh`, the matrix replays;
  * `analyze_matrix.py`, the comparison table;
  * `verify_tracking.py`, output reconciliation;
  * `compare_runs.py`, determinism and direct-versus-replay comparison;
  * `inspect_events.py`, crops of flagged events;
  * `track_filmstrips.py`, trajectory filmstrips.
* Annotated videos:
  * `videos/g421_cal_trk_final_0_60/G421.tracking.mp4`;
  * `videos/g421_cal_trk_final_full/G421.tracking.mp4`;
  * `videos/g420_entr_trk_final_0_60/G420.tracking.mp4`;
  * `videos/g421_cal_replay_s35_c010_i960_0_60_5fps_video_v2/G421.tracking.mp4`.
* Tracks, summaries and reports of every run: `tracks/<run>/`, `reports/<run>/`.
* Runs made before the counter fix are kept unchanged (their tracks and summaries are identical; their reports lack `ended_unconfirmed`):
  * `g421_cal_mx_*`;
  * `*_5fps` without `_v2`;
  * `g421_cal_trk_cpu_i960_c010_10fps_0_60`;
  * `g420_entr_trk_cpu_i960_c010_10fps_0_60`;
  * the `*_noann` detection runs, used only as matrix inputs.

Data separation:
- Parameters were selected on the G421 calibration recording only.
- The G421 main recording (`17-20-00`, reserved for evaluation) was not used.
- G420 was run only to check that it works, and its results are reported separately; no G420 and G421 identities or counts are combined.

## 10. Limitations and unverified assumptions

* No ground truth: the quality statements are manual observations on ten trajectories plus label-free heuristics.
* IoU-only association: identity switches in crowded crossings (one seen) and frequent fragmentation at frame edges, doors and occlusions. One person often has several IDs, so **track IDs must never be counted as visitors**.
* The bottom-centre anchor is unstable when the detector alternates between partial and full boxes (0.5–1.2 box heights in 100 ms). Stage 4B must filter or smooth it before testing line crossings.
* Merged boxes covering two overlapping people occur and can carry an ID.
* Only Ultralytics 8.4.248 was tested; CUDA, Windows and the RTX 4060 are untested by decision.
* The Kalman filter advances one step per processed frame. Only constant 100 ms (10 FPS) and 200 ms (5 FPS) gaps were exercised on real data.

## 11. Readiness for Stage 4B

Ready, with these constraints for its design:
- count two-line crossings of a filtered bottom-centre, not unique IDs;
- tolerate fragments: a person can end one ID and start another inside a zone;
- treat edge, doorway and sign-occluded regions explicitly.

Still needed from the user: the geometry (entrance lines, counter and queue areas) from the calibration stills, and a decision on the interior wooden doors.
