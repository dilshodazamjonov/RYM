# Stage 4B verification (visitor events)

Date: 2026-12-19. Environment: WSL2, CPU, Python 3.12 from the project `.venv` (`uv run --no-sync`). No dependency was changed, no YOLO or ByteTrack was run, and the reserved G421 main recording (`cafe_main`, 17-20-00) was **not** processed. Stage 4A and frontend work ran in parallel; none of their files were modified.

**Verdict: PASS for engineering and calibration-level integration; PARTIAL for business metrics.**

* Real geometry is integrated, verified by eye against the recordings, and reconciled end to end.
* Entries, counter, queue, zone and heatmap outputs work on real tracks.
* Completed-visit metrics have no evidence yet: 0 completed visits, mainly because of tracker fragmentation at the glass door and the 5-minute recording.

## 1. Checks executed (final code)

| Check | Result |
| --- | --- |
| `ruff check` / `ruff format --check` (package + 4 test files) | All checks passed; 16 files formatted |
| `mypy` strict (same files) | No issues in 16 source files |
| `pytest tests/unit/test_visitor_events_*.py` | **98 passed** |
| `pytest tests/unit/test_vision_imports.py tests/unit/test_layering.py` | 23 passed |
| `validate-config` on `G421.json`, `G420.json`, `G421.ab_no_clipped.json` | OK (3 gates/1 counting/6 zones; 2/0/4; 3/1/6) |
| Output reconciliation (`outputs/visitor_events/ve3_verification/reconcile.py`, 7 runs) | 0 problems. Every line validates against its schema. `entered`/`exited` equal the counted crossings and their `event_id`s. `cashier_visited` equals counter interactions. `track_lost` equals lost sessions with a counted entry. Report totals and line counts match the files. Every `zone_history` entry has its interaction. `(run_id, event_id)` is unique. |
| Determinism (`ve3_g421_cal_final_full` vs `_repeat`) | All six JSONL files identical after normalising the run ID (event IDs include the run ID by design) |

Regression tests were added for the calibration findings:

* `test_stationary_person_not_linked_to_the_counter_is_not_waiting`: queue chain rule;
* `test_time_weighted_mean_queue_length`;
* `test_box_scaled_band_option_rejects_leaning_on_a_closed_door` and `test_default_band_documents_the_known_leaning_false_entry`: the G420-9 case. The first fails without the option, which was checked by running the old behaviour.

The synthetic suite from the first iteration is unchanged in scope:

* geometry and configuration (31);
* entries and exits (24);
* zones, queue and journeys (26);
* engineering (17).

## 2. Geometry

* **Drafts.** Created exactly as supplied:
  * `config/cameras/drafts/G421_geometry.json` (SHA-256 `fc579c00f7572f38…`);
  * `config/cameras/drafts/G420_geometry.json` (`2f919ef307c5233b…`).

  They are unchanged since.
* **Runtime configurations.** Generated programmatically from the drafts, with coordinates copied verbatim: `config/cameras/visitor_events/G421.json` and `G420.json`. The mapping is in docs/visitor_events.md.
* **Orientation.** For every gate, the interior endpoints lie at +0.040 to +0.090 on the inside of the threshold:

  | Gate | Interior endpoint distances |
  | --- | --- |
  | `glass_right` | 0.085 / 0.082 |
  | `glass_middle` | 0.048 / 0.050 |
  | `glass_far` | 0.044 / 0.040 |
  | `left_pair` | 0.088 / 0.090 |
  | `right_pair` | 0.064 / 0.068 |

  Overlays with inward arrows confirm, for G421, room side = café and, for G420, room side = landing. The thresholds sit on the door bases; the G420 door base was checked on an enlarged empty-doorway frame.
* **Adjustments.** None to any coordinate. There was visual evidence of problems, but they were caused by tracking and by heuristics, not by misplaced lines (section 4).

## 3. Real-recording results (final configuration, run prefix `ve3_`)

All inputs are completed Stage 4A runs (`status: completed`). The `final` runs are Stage 4A's selected defaults: 960, conf 0.10, 0.30/0.10, match 0.80, 3000 ms, 10 FPS.

| Run | Tracking input | Span | Monitored-door entries (glass_right) | Exits | Uncertain in / out | Sessions | Counter stays (sessions) | Queue peak / mean | Zone stays (coffee / tables / lounge / queue) | Proc. time, RSS |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `ve3_g421_cal_final_full` | `g421_cal_trk_final_full` | 0–300 s | 2 | 1 | 5 / 4 | 165 | 12 (10) | 2 / 0.262 | 24 / 36 / 39 / 18 | 1.2 s, 43 MB |
| `ve3_g421_cal_final_0_60` | `g421_cal_trk_final_0_60` | 0–60 s | 1 | 0 | 3 / 2 | 31 | 3 (3) | 2 / 1.155 | 4 / 4 / 4 / 3 | 0.4 s, 43 MB |
| `ve3_g421_cal_0_60` | `g421_cal_trk_cpu_i960_c010_10fps_0_60` | 0–60 s | identical to final_0_60 (sessions byte-identical) | | | | | | | 0.4 s |
| `ve3_g421_cal_180_240` | `g421_cal_trk_cpu_i960_c010_10fps_180_240_noann` | 180–240 s | 0 | 0 | 1 / 0 | 49 | 2 (2) | 0 / 0 | 6 / 12 / 16 / 0 | 0.4 s, 44 MB |
| `ve3_g420_entr_final_0_60` | `g420_entr_trk_final_0_60` | 0–60 s | n/a (no counting gate) | n/a | see 3.2 | 26 | — | — | matL 3, matR 11 | 0.3 s, 44 MB |
| `ve3_g420_entr_0_60` | `g420_entr_trk_cpu_i960_c010_10fps_0_60` | 0–60 s | identical to final | | | | | | | 0.3 s |

* **Annotated videos.**
  * full run: 9001 frames, 300.0 s, rendered in 84 s at about 236 MB RSS;
  * 180–240 s: 1798 frames, 28 s (it decodes the first 180 s to skip them);
  * G420: 1798 frames, 18 s.

  All record/frame alignment checks passed.
* **Completed visits.** 0 in every run, so the observed-counter-interaction rate has numerator 0 and denominator 0 (value null), and potentially unserved departures are 0.

### 3.1 G421 doorway decisions (full run, reviewed by eye on contact sheets)

| Time (s) | Gate | Decision | Track | Visual verdict |
| --- | --- | --- | --- | --- |
| 1.2→3.7 | glass_middle | entry confirmed (not counted) | G421-9 | Staff mopping around the middle doors (diagnostic gate) |
| 26.0→27.7, 35.1→37.1 | glass_middle | exits confirmed (not counted) | G421-4, -32 | Diagnostic gate, not reviewed in detail |
| 33.3 | glass_right | exit **uncertain** (no_interior_crossing) | G421-9 | Real: the staff member went out onto the steps (seen outside at 31.5–33.3 s) |
| **34.2→36.1** | glass_right | **entry confirmed, counted** | G421-9 | **Correct**: walks back in through the door (staff, not distinguishable from customers) |
| 49.2 | glass_right | exit **uncertain** (no_interior_crossing) | G421-34 | **Real exit missed**: walked along the inside of the glass, between the lines, then out |
| **70.5→72.8** | glass_right | **exit confirmed, counted** | G421-74 | Ambiguous: staff mopping at the door edge |
| 72.3 | glass_right | exit uncertain (track ended in doorway) | G421-3 | Track ended; another ID continues |
| 11.1 / 15.4 | glass_right | entries uncertain (first seen in doorway / track ended) | G421-19, G421-22 | Probably real entries, hidden behind the man at the door; #20→#22→#27 is one person in three IDs |
| 131.3 | glass_right | entry uncertain (first seen in doorway) | G421-147 | Probably real entry (track starts in the doorway) |
| 147.7 | glass_right | entry uncertain (track ended in doorway) | G421-164 | Real entry; the person continues as #174 |
| 140.3 / 149.1 | glass_far / glass_right | uncertain | G421-151 | Walks past the door's right end; correctly not counted |
| **246.7→248.6** | glass_right | **entry confirmed, counted** | G421-379 | **Correct**: woman walks in |

**Summary.** No false confirmed crossing was found at the counting gate; one confirmed exit is ambiguous. The undercount is substantial: about 6 real entries and at least 3 real exits were visible in 300 s, against 2 confirmed entries and 1 confirmed exit. The cause is tracker fragmentation in the glass doorway (a new ID starts in the doorway) and exits along the glass. The two-line rule was kept as specified; those cases remain uncertain candidates and are not counted.

### 3.2 G420 (diagnostic, never part of café metrics)

* **Confirmed exits** (through the doors, `right_pair`): G420-8 at 43.0→43.6 s and G420-31 at 52.3→53.4 s. Both are correct; the waiting group leaves through the right door pair. G420-2 at 47.5→55.1 s is also correct.
* **Confirmed entry, false:** G420-9 at 38.7→40.4 s. She was waiting at the closed door and partly hidden; her box shrank, so her floor point went 0.0155 (8.5 % of box height) past the door base, and then she stepped back.
* **Uncertain:** 8 candidates (`observation_gap`, `first_seen_in_doorway`, `track_ended_in_doorway`). The crowded group at the door causes gaps and ID changes.

### 3.3 Counter interactions (G421 full run)

* **Counts.** 12 qualifying counter stays in 10 distinct sessions. Dwell: median 25.3 s, mean 23.1 s, range 9.7–43.4 s.
* **Visual check.**
  * Every counter session reviewed is a customer at the customer side: #11 at 1.6–30 s, #36, #1 at 120–150 s, #174 and #221 at 186–230 s, #379, #412.
  * The staff member behind the counter (#2/#26/#77/#235, left image edge) never gets a counter interaction. Her boxes are cut at the left edge, outside the customer polygon.
* **Fragmentation inflates sessions.** For example, #5 waits in line, reaches the counter and continues as #36, so one person can appear as two sessions.
* **Interpretation.** A counter stay is not a purchase.

### 3.4 Clipped counter detections (A/B on identical input `g421_cal_trk_final_full`)

| | A: `accept_clipped=false` (`ve3_…_noclip`) | B: `accept_clipped=true` (`ve3_g421_cal_final_full`) |
| --- | --- | --- |
| Counter stays | 16 | 12 |
| Distinct sessions reaching the counter | 10 | 10 (same sessions) |
| Total observed counter dwell | 175.3 s | 277.1 s (+58 %) |
| Stays split by "unobserved" gaps | 5 | 1 |
| Staff false positives | 0 | 0 |
| Passer-by false positives | 0 found | 0 found (no session only in B) |

* **Missed time without B.** #11 is at the counter from 1.6 s (customer being served, feet out of frame). A starts her stay only at 26.1 s.
* **Split visits without B.** #1 (120–150 s) and #221 (171–201 s) are split into two stays each by clipped-only stretches. B keeps one continuous visit.
* **Evidence.** 1402 clipped observations were used as counter evidence (of 5382 clipped observations in total).
* **Conclusion.** The setting improves customer-side counter detection: continuous visits, correct dwell, no extra staff. It is enabled on the counter only; clipped boxes never feed crossings or density.

### 3.5 Queue (G421 full run, final configuration)

| Measure | Value |
| --- | --- |
| Peak estimated queue length | 2 (at 10.0 s) |
| Time-weighted mean queue length | 0.262 over 300 s (1.155 over 0–60 s) |
| Waiting episodes | 3 (G421-5 0–27.7 s, G421-7 0–52.3 s, G421-147 135.1–148.4 s) |
| Complete waiting episodes, with duration | 1 (27.7 s): mean = median = 27.7 s |
| Incomplete waiting episodes | 2 (track lost; no duration assigned) |
| Waiting → counter transitions completed | 0 confirmed. G421-5 does walk to the counter, but her track continues as #36 (fragmentation), so the outcome is `unknown` |
| Outcomes: waiting | unknown 3 |
| Outcomes: candidates | reached_service 3, left_queue_area 2, unknown 10 |

* **Baseline problem found** (run `ve1_g421_cal_final_full`, without the chain rule). Man #1 stood beside the entrance inside the broad drafted queue polygon. He was "waiting" in four episodes (31.7–56.8, 58.5–72.0, 73.6–100.7 and 105.2–120.3 s), and the time-weighted length was inflated.

  The frame at 45 s shows him about 0.29 image units from the real line, which is the man with the backpack (#7) behind the customer at the counter.
* **Fix.** One explainable rule was added and compared: the counter link, `max_chain_gap` 0.15. Waiting episodes dropped from 8 to 3. The removed ones are #1 ×4 (false, visually confirmed) and #385 at 271–300 s (ambiguous: mean position about 0.24 from the counter polygon, with nobody between).
* **The real waiters are unaffected:** #5 and #7 are slow for 87 % of their stay.
* **Speed and dwell defaults.** The 5 s / 0.04 defaults are reasonable on this evidence:
  * real waiters accumulate slow time far above 5 s;
  * passers-by have 0 slow time;
  * no further parameter experiments were run.

### 3.6 Track-loss investigation

The script is `ve3_verification/track_loss.py` and its output is `track_loss.json`. Session statistics:

| | G421 0–300 s | G421 0–60 s | G421 180–240 s | G420 0–60 s |
| --- | --- | --- | --- | --- |
| Sessions | 165 | 31 | 49 | 26 |
| Confirmed entry (counted) | 5 (2) | 3 (1) | 0 | 1 (0) |
| Confirmed exit (counted) | 5 (1) | 3 (0) | 0 | 3 (0) |
| Present at segment start | 10 | 10 | 11 | 10 |
| Appeared mid-recording | 143 | 15 | 36 | 14 |
| Ended track lost | 141 | 16 | 33 | 15 |
| Ended at recording end | 15 | 10 | 16 | 0 |
| Short-lived (< 1 s / < 3 s observed) | 39 / 60 | 6 / 10 | 10 / 15 | 1 / 10 |
| Complete journeys | 0 | 0 | 0 | 0 |
| Eligible for counter-rate analysis | 0 | 0 | 0 | 0 |
| Lost sessions that still carry zone stays (counter) | 70 (9) | 6 (0) | 20 (2) | 6 (0) |

Causes of `track_lost` (G421 full run, 141 sessions) are first assigned by heuristic, from the last sighting:

| Cause | Sessions |
| --- | --- |
| Possible fragmentation (a new track starts within 3 s and 0.5 box heights) | 54 |
| Unknown | 22 |
| Low-confidence last match (detection instability) | 20 |
| Image edge | 16 |
| Overlapping another person | 16 |
| Doorway | 12 |
| Foreground sign | 1 |

The visual review of 12 samples (two per class, `g421_track_loss_samples.jpg`) found:

* **Same person, new ID (6–7):** #5→#36 at 28.9 s; #7→#52 at 52.8 s; #28→#31 at 16.5 s; #36→#64 at 58.2 s; #52→#132/#133 at 106.6 s; #38→#9 through the glass at 32.0 s.
* **Duplicate or partial boxes of an already-tracked person (3):** #12, confirmed in the first frame only; #43 and #44, duplicates of #11 at the coffee table at about 35 s.
* **Legitimately leaving view (2–3):** the staff member at the left edge (#26), and a person at the door (#27, #6).

Conclusions:

* `track_lost` is mostly tracker fragmentation and duplicate boxes, not departures, and not a visitor fragmentation rate by itself.
* Stage 4B does not discard their information. 70 of the 141 lost sessions keep their zone stays and 9 keep counter stays; spatial data and crossings are kept too.
* What fragmentation prevents is *complete journeys*. No speculative merging was implemented.

**Evidence for Stage 4A** (no 4A change made here):

* fragmentation in the glass doorway: #20→#22→#27 at 14–17 s, #164→#174 at 147–149 s, #38/#9 through the glass at 31–33 s;
* the occlusion handoff #7→#52 at 52.8 s;
* duplicate boxes #43/#44 beside #11 at about 35 s, and #12 at 0 s;
* repeated staff fragmentation at the left edge (#2, #26, #77, #235).

### 3.7 Rejected experiment: box-scaled crossing band (run prefix `ve2_`)

A band of 10 % of box height removed the false G420-9 entry. It also removed:

* the real G421-9 return through the right door;
* the ambiguous G421-74 exit;
* the real G420-2 exit (now only uncertain).

Measured excursions past the threshold are:

| Case | Excursion | Share of box height |
| --- | --- | --- |
| Real G421-9 | 0.0125 | 5.6 % |
| False G420-9 | 0.0155 | 8.5 % |
| Real G420-2 | 0.0267 | 9.9 % |
| Real G421-34 | 0.031 | 12 % |
| Real G421-379 | 0.055 | 27 % |

No band width separates them, so the default stays at 0.006 and `hysteresis_box_fraction` remains an option, default 0. G420-9 is documented as a known false confirmed crossing at a non-counting diagnostic gate.

## 4. Metrics for the frontend

| Metric | Status |
| --- | --- |
| Confirmed entries (labelled "monitored door: right glass") | Available with limitations: no false confirmed entry was found, but it undercounts; show uncertain candidates separately |
| Confirmed exits | Available with limitations: stronger undercount (exits along the glass) |
| Observed counter interactions | Available with limitations: customers only in review; not purchases; fragmentation can duplicate a person |
| Queue length (peak, time-weighted mean) | Available with limitations: small sample, uncalibrated |
| Customer waiting time | Insufficient evidence: 1 complete episode |
| Coffee station utilisation | Available with limitations: 24 stays, median 8.1 s; sign occlusion and fragmentation |
| Seating utilisation (tables 36 stays, median 9.4 s; lounge 39, median 7.5 s) | Available with limitations |
| Visitor movement heatmap | Available: 2658 reliable person-seconds (full run), with the counter edge and the area behind the sign under-represented |
| Completed visit duration | Insufficient evidence: 0 completed visits |
| Completed visits without counter interaction | Insufficient evidence: denominator 0; never a walkout or lost sale |

## 5. Artifacts

All are under `outputs/visitor_events/`.

| Run or folder | Content |
| --- | --- |
| `ve3_*/<CAM>/` | Final runs: `events.jsonl`, `crossings.jsonl`, `sessions.jsonl`, `zone_interactions.jsonl`, `spatial_observations.jsonl`, `queue_samples.jsonl`, `report.json` |
| `ve3_g421_cal_final_full/G421/annotated.mp4` | Annotated video, full G421 calibration run |
| `ve3_g421_cal_180_240/G421/annotated.mp4` | Annotated video, 180–240 s |
| `ve3_g420_entr_final_0_60/G420/annotated.mp4` | Annotated video, G420 |
| `ve3_g421_cal_final_full_noclip/` | A/B variant |
| `ve3_g421_cal_final_full_repeat/` | Determinism check |
| `ve3_verification/` | `reconcile.py` and `reconcile.json`; `track_loss.py` and `track_loss.json` |
| `ve1_contact_sheets/` | Review images |
| `ve1_*/` | Baseline before the queue chain rule. `ve1_g421_cal_final_full/G421/annotated.mp4` was the video used for most reviews; its crossings equal `ve3`'s. |
| `ve2_*/` | Rejected box-scaled band experiment |
| `ve_contract_*` | Earlier geometry-free contract checks |

The review images in `ve1_contact_sheets/` are:

* `g421_right_door_g421-9_30-38s.jpg`;
* `g421_right_door_g421-34_exit_42-50s.jpg`;
* `g421_right_door_review_a.jpg` and `_b.jpg`;
* `g420_doors_review_a.jpg` and `_b.jpg`;
* `g421_queue_review.jpg`;
* `g421_counter_clipped_ab.jpg`;
* `g421_track_loss_samples.jpg`.

## 6. Readiness for the reserved G421 main recording

The configuration is frozen: `G421.json` with `max_chain_gap` 0.15, `accept_clipped` on the counter, and default crossing thresholds. Evaluating `cafe_main` is reasonable now as a held-out run, for:

* monitored-door entries (confirmed plus uncertain);
* counter interactions;
* queue length;
* zone utilisation;
* heatmaps.

It must use a fresh run ID, and nothing should be tuned on it afterwards. Completed-visit metrics are expected to stay near zero there for the same tracking reasons; report them as insufficient evidence rather than as conversion figures.

---

# Stage 4B.1: event recovery and journey continuity (2026-12-19)

**Verdict: PASS for doorway counting on the calibration recording; adopt the recommended configuration as an *optional* experimental profile. Do not replace the frozen Stage 4C configuration yet.**

* On the full G421 calibration recording the recommended profile R reaches precision 1.0 for entries and exits.
  * Entries: F1 0.50 → 0.80.
  * Exits: F1 0.00 → 0.80.
* There are 0 false and 0 duplicate crossings, and no confirmed G420 false crossing.
* Queue-to-counter transitions and completed visits were **not** recovered: 0/3 and 0.
* The evaluation uses the same recording the changes were developed on (there is no held-out recording besides the reserved `cafe_main`). The numbers are therefore optimistic.

## 1. Baseline preserved

* **Configuration.** The frozen `config/cameras/visitor_events/G421.json` (SHA-256 `00663b44…`) and `G420.json` (`7de91879…`) are unchanged, and so are the drafts.
* **Defaults.** All new behaviour is opt-in and off by default:
  * `stitching` is absent;
  * `crossing.mode` is `two_line`;
  * `reliability.occluder_overlap` is null.
* **Byte-identical baseline.** Re-running the baseline with the final code (`ve4_A_baseline_final`) gives byte-identical JSONL to the Stage 4B run `ve3_g421_cal_final_full`, after run-ID normalisation.

## 2. Manual reference (frozen before any 4B.1 code)

* **File.** `outputs/visitor_events/ve4_reference/g421_cal_reference.json`, read-only, SHA-256 `18b492b7…`.
* **Method.** Labelled from the raw video only, with no predictions drawn:
  * right-door strips at 1 frame/s (`strips/door_1fps_*.jpg`);
  * counter/queue strips every 2 s (`strips/counter_05fps_*.jpg`).

**Right-glass-door crossings (9; staff crossings are physical crossings):**

| Entries | Exits |
| --- | --- |
| E1 14.0 s | X1 30.5 s (staff) |
| E2 34.0 s (staff) | X2 48.5 s |
| E3 56.8 s | X3 241.8 s |
| E4 127.3 s | |
| E5 146.5 s | |
| E6 246.0 s | |

**Negatives:**

* walking along the inside of the doors (0–12 s, 183–191 s);
* standing at the door (the man in the cap, 0–150 s; 216–227 s);
* staff mopping inside the door, including holding it open (36–41, 66–83, 100–106, 117–125, 138–143 s);
* a U-turn at the door (145–150 s);
* passers-by outside (294–298 s).

**Queue-to-counter transitions:** Q1 29.5 s and Q2 53.0 s (certain); Q3 120.0 s (probable). The waiting woman at 270–300 s has an unknown outcome.

**Complete entrance-to-exit journeys through the right door:** 0 observable.

The reference changed two earlier Stage 4B judgements:

* the 11.1 s candidate is a man walking alongside the door (a negative);
* the counted 70.5 s exit is staff mopping inside (a false positive).

## 3. Root causes confirmed

Track-level analysis at every reference crossing (`ve4_reference/*.json`, contact sheets in `ve4_review/`) found three causes.

1. **Doorway fragmentation.** The person gets a new tracker ID while passing the glass door, with gaps of 0.3–0.4 s:
   * #20→#22→#27 (E1);
   * #34→#53 (E3);
   * #146→#147 (E4);
   * #164→#174 (E5).
2. **Sideways movement inside the door.** People leave or enter along the inside of the glass and never cross the interior line inside the door span: X2 (#34) and E3/E1. The two-line rule can only make these uncertain.
3. **Identity transfer at the door.** #379 passes from the exiting man (X3) to the entering woman (E6). Both crossings are physically real.

Other measured interactions:

* 16 within-track observation gaps of 1.5–3.0 s are bridged by the tracker (3 s retention) but end zone visits under the 1.5 s event gap. The baseline ended 50 zone visits on gaps.
* Many tracklet ends are partial boxes or boxes sliding between people: 24 links were rejected for unstable end boxes.

## 4. Changes (all optional)

| Component | What it does |
| --- | --- |
| `stitching.py` (`stitching` config) | Links a tracklet that ended to one that started shortly after. Original IDs are kept in `associations.jsonl`, with every evaluated candidate and its gap, normalised distance, size ratio, speed, direction and accept/reject reason. The engine sees journey IDs `J<first track>`. |
| `RegionGateTracker` (`crossing.mode: "regions"`) | Outside / beside / doorway / inside regions with 300 ms stability, a ≥ 1 s outside stay, and recent inside evidence. Sideways moves count. A track first seen inside never enters. U-turns and hovering count nothing. Unfinished sequences become uncertain. |
| `reliability.occluder_overlap` | A box whose lower half is ≥ 25 % covered by a person standing in front gives no **doorway** evidence. Zones, queue and density still use it. |
| `zones.max_gap_ms` 3000 (config only) | Matches the tracker's 3 s retention, so short tracker gaps no longer end zone visits. |
| `queue_to_counter` stitching rule | Links the queue front to a counter start (gap ≤ 3 s, ≤ 1.2 person heights). |

**Stitching rules, all of which must hold:**

* confirmed tracklets only;
* `0 < gap ≤ max_gap_ms`, so no temporal overlap;
* size ratio ≤ 1.6;
* floor or head point within 0.4 + 0.4 × gap(s) person heights of A's extrapolated position;
* implied speed ≤ 1.2 per second;
* no reversal, except for co-located ends (≤ 300 ms and ≤ 0.25 heights);
* a side change of a door only near that door;
* no duplicate box of a live or continuing track;
* no unstable box at either end (height change > 1.6× within 1 s);
* junction within 0.12 of a door threshold (`scope: doorways`);
* strict one-to-one: rejected if any competitor sharing an end scores within 0.15.

Predicted positions are never used.

**Defects found and fixed during calibration, each with a regression test in `tests/unit/test_visitor_events_stitching.py`:**

| Defect | Fix |
| --- | --- |
| The side-change check used every gate's infinite line. | Only movements through a door are checked. |
| Reversal rejection of co-located ends (#5→#36). | Ends are exempt when the gap is ≤ 300 ms and the distance ≤ 0.25 person heights. |
| The region lateral margin 0.02 let the wall corner count as outside: false staff exit and entry at 72.8/74.8 s. | `lateral_margin` 0 in the profile. |
| Region doorway-dwell confirmation and doorway-only room evidence: false G420 crossings of a group at the closed doors. | Removed. Room evidence requires a stable inside position within 10 s. |
| G420 group at the closed doors (raised box bottoms behind other people). | Door-only occluder rule. |
| The wrong link #10→#34 (an unstable sliding box). | Unstable-end rejection. |
| 4 of 11 links in crowded seating areas looked wrong in review. | Doorway scope. |

**Rejected options, with evidence:**

* `hysteresis_box_fraction` (Stage 4B);
* `max_hidden_fraction` 0.5: it removed a probable wrong link but also the correct #164→#174, losing E5. It remains available, off;
* `min_outside_ms` 800: no gain over 1000 once the occluder rule was in;
* `queue_to_counter`: it found **zero** candidates on this recording, so it is not recommended.

## 5. Results (G421 full calibration recording, 0–300 s, Stage 4A `g421_cal_trk_final_full`)

**Matching.** Confirmed `glass_right` crossings are matched one-to-one to the reference by direction within ±2.0 s; queue-to-counter transitions within ±3.0 s (`ve4_reference/evaluate.py`). Columns:

* *C/M/F/D*: correct / missed / false / duplicate;
* *Unc*: uncertain candidates;
* *Assoc*: accepted associations.

| Config (`ve4f_*`) | Entries C/M/F/D | Unc | P / R / F1 | Exits C/M/F/D | Unc | P / R / F1 | Assoc | Waiting episodes | Queue→counter | Counter sessions / stays / dwell s | Completed visits | Sessions (lost) |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| **A baseline** | 2/4/0/0 | 5 | 1.00 / 0.33 / 0.50 | 0/3/1/0 | 4 | 0.00 / 0.00 / 0.00 | – | 3 | 0/3 | 10 / 12 / 277.1 | 0 | 165 (141) |
| B stitching 300 ms | 3/3/0/0 | 3 | 1.00 / 0.50 / 0.67 | 0/3/1/0 | 4 | 0 / 0 / 0 | 1 | 3 | 0/3 | 10 / 12 / 277.1 | 0 | 164 (140) |
| **B stitching 500 ms** | 4/2/0/0 | 1 | 1.00 / 0.67 / 0.80 | 0/3/1/0 | 4 | 0 / 0 / 0 | 5 | 3 | 0/3 | 10 / 12 / 277.1 | 0 | 160 (135) |
| B stitching 1000 ms | 4/2/0/0 | 1 | 1.00 / 0.67 / 0.80 | 0/3/1/0 | 4 | 0 / 0 / 0 | 5 | 3 | 0/3 | 10 / 12 / 277.1 | 0 | 160 (135) |
| B stitching 1500 ms | 4/2/0/0 | 1 | 1.00 / 0.67 / 0.80 | 0/3/1/0 | 4 | 0 / 0 / 0 | 7 | 3 | 0/3 | 10 / 12 / 277.1 | 0 | 158 (133) |
| C regions only | 2/4/1/0 | 1 | 0.67 / 0.33 / 0.44 | 2/1/2/0 | 0 | 0.50 / 0.67 / 0.57 | – | 3 | 0/3 | 10 / 12 / 277.1 | 0 | 164 (143) |
| D stitching 500 + regions | 4/2/1/0 | 0 | 0.80 / 0.67 / 0.73 | 2/1/2/0 | 0 | 0.50 / 0.67 / 0.57 | 5 | 3 | 0/3 | 10 / 12 / 277.1 | 0 | 160 (139) |
| E D + queue recovery | 4/2/1/0 | 0 | 0.80 / 0.67 / 0.73 | 2/1/2/0 | 0 | 0.50 / 0.67 / 0.57 | 5 | 3 | 0/3 | 10 / 12 / 277.1 | 0 | 160 (139) |
| G1 D + margin 0 + door occluder | 4/2/0/0 | 0 | 1.00 / 0.67 / 0.80 | 2/1/0/0 | 0 | 1.00 / 0.67 / 0.80 | 5 | 3 | 0/3 | 10 / 12 / 277.1 | 0 | 159 (140) |
| **R recommended** (G1 + zone gap 3 s) | **4/2/0/0** | 0 | **1.00 / 0.67 / 0.80** | **2/1/0/0** | 0 | **1.00 / 0.67 / 0.80** | 5 | 4 | 0/3 | 10 / 11 / 278.8 | 0 | 159 (140) |

**R's crossings:**

| | Times | Reference |
| --- | --- | --- |
| Correct entries | 57.3, 127.7, 147.1, 246.3 s | E3, E4, E5, E6 |
| Correct exits | 48.4, 242.7 s | X2, X3 |
| Missed entries | 14.0 s (E1), 34.0 s (E2, staff) | E1's person passes behind the man standing at the door; their boxes overlap and the occluder rule removes her door evidence. E2's outside stay is about 0.9 s, below 1.0 s. |
| Missed exit | 30.5 s (X1, staff) | Seen only by a tiny through-glass fragment; her main track is outside only from 33.3 s. |

**Investigated timestamps:**

| Time | What it is | Baseline | R |
| --- | --- | --- | --- |
| 11.1 s | Negative (walker) | Uncertain | Nothing |
| 15.4 s | E1, split track | Uncertain | Missed, with no false count |
| 34.2 s | E2 | Correct | Missed |
| 49.2 s | X2 | Uncertain | Correct at 48.4 s |
| 70.5 s | False staff exit | Counted | Removed |
| 131.3 s | E4 | Uncertain | Correct at 127.7 s |
| 147.7 s | E5 | Uncertain | Correct at 147.1 s |
| 246.7 s | E6 | Correct | Correct |
| G420 38.7 s | False lean entry (diagnostic) | Confirmed | Nothing confirmed; only one uncertain exit, G420-2 at 55.5 s, which is a real exit |

G420's real exits (#8, #31, #2) become uncertain under the occluder rule. Recall is lost in that crowded doorway, but no false confirmed crossing remains.

**Associations, all reviewed by eye** (`ve4_review/business_associations.jpg`, `ve4_review/R_all_associations.jpg`):

* **R's 5 links:** #34→#53, #146→#147, #164→#174 and #6→#19 are correct. #128→#129 at 106.3 s is probably wrong: tiny partial head boxes behind the man at the door. It produces no event.
* **The non-strict, unscoped stitching of the first round was rejected:**
  * one wrong link affected a business journey (#10→#34 at 22.4 s);
  * 4 of 11 links in seating areas looked wrong.

**Queue and counter:**

* Q1 (29.5 s) was recovered only by the non-strict first round, through #5→#36, a partial end box. The strict rules reject it. Q2 is #7→#52, a box ratio of 1.98. Q3's man is not linked to the counter by the chain rule.
* The 3 s zone gap reduces zone visits ended by gaps from 55 to 15, and counter stays from 12 to 11 at the same dwell.
* Completed visits stay 0, as the reference itself contains no observable complete right-door journey.

**Performance.** The machine was busy with other sessions, so wall time is comparable only across these runs:

| | Wall time | Peak RSS |
| --- | --- | --- |
| Baseline | 4.0 s | 44 MB |
| R | 3.6 s | 161 MB (stitching reads the whole recording) |
| Annotated 300 s video | 180–190 s | about 370 MB |

**Determinism.** R repeated (`ve4_R_recommended_repeat`) is identical in all seven JSONL files including `associations.jsonl`. Output reconciliation (`ve3_verification/reconcile.py`) found 0 problems for R, the baseline and G420.

## 6. Tests

| Check | Result |
| --- | --- |
| Ruff check and format (package + 5 test files) | Clean |
| mypy strict (18 files) | Clean |
| `tests/unit/test_visitor_events_*.py` | **114 passed** (16 new) |
| Import and layering tests | 28 passed |
| Whole unit suite (`-m "not integration and not vision"`) | 1091 passed |
| `validate-config` | All configurations valid |

## 7. Recommendation

* **Adopt `config/cameras/visitor_events/experimental/G421.R_recommended.json` as an optional profile** for demonstrations and for the `cafe_main` held-out evaluation, next to the frozen baseline. Report both.
* **Do not replace the Stage 4C configuration** until R is confirmed on held-out data.
* **Remaining limitations:**
  * crossings by people hidden behind someone at the door are missed (E1), and so are short staff steps outside (X1/E2);
  * stitching links in crowded areas are unreliable, so they are disabled outside doorways;
  * one probable wrong link remains near the door, without a business effect;
  * queue-to-counter transitions and completed visits remain unrecovered; they need better tracking (Stage 4A), not more stitching;
  * all numbers come from one 5-minute calibration recording with 9 reference crossings, so precision and recall have wide uncertainty.
* **For Stage 4A**, the case list with timestamps is above:
  * fragmentation in the glass doorway (#20/#22/#27, #146/#147, #164/#174);
  * the identity transfer at the door (#379);
  * sliding or partial boxes at track ends (#10, #5, #7).
