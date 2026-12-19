# Stage 7: business heatmaps and the complete cleaning workflow

Verified on WSL, 2026-12-19, on an isolated Stage 7 stack (PostgreSQL 18 container `rym_4105fcae88_pg` on 55481, API 8021, UI 5185). The live Stage 6 presentation (5175/8011, container `rym_s6_pg`) was not modified. The frozen Stage 4C evaluation, its reference and its outputs were not touched.

## Part A: why the counter looked cold

Stage 4C pipeline D export `s4c_main_D_botsort_R`, whole recording. The diagnostic is read-only:

- script: `outputs/analytics/stage_7/scripts/counter_coverage.py` (local and git-ignored, like every `outputs/` folder; it reads the export and the tracks without changing them)
- result: `outputs/analytics/stage_7/counter_coverage_s4c_main_D.json`

| Area | Qualified stays | Stay dwell | Spatial (heatmap) time in zone | Located share |
| --- | ---: | ---: | ---: | ---: |
| Service counter | 11 (10 tracker ids) | 287.4 s | 219.6 s | **76 %** |
| Seating | 59 | 821.7 s | 825.8 s | 100 % |
| Lounge | 39 | 659.6 s | 661.9 s | 100 % |
| Coffee station | 11 | 172.6 s | 172.6 s | 100 % |
| Queue (diagnostic) | 25 | 612.3 s | 616.5 s | 100 % |

Causes, measured:

1. **Clipped boxes.** The counter zone has `accept_clipped: true`, so edge-truncated boxes count as presence (producer `clipped_zone_evidence` = 1 390 samples, about 139 s). These boxes have no floor point, and the spatial stream correctly drops them (`unreliable_clipped` = 4 293).
   - Of the confirmed box samples whose bottom centre lies in the counter polygon, 1 189 of 2 791 (42.6 %) are clipped.
   - In other zones the share is at most 4 %.
   - Footage at 2:20 (`full_main_D_selected.mp4`) shows why: the customer at the counter is cut off by the bottom frame edge.
2. **Rendering.** The data itself is not empty. The best counter-area cell ranks 4th of 252 non-empty cells, at 137.4 of the 237.9 person-s maximum.
   - The old single-hue teal scale gave the 16 counter-area cells a mean opacity of only 0.095.
   - No count was shown.
3. **Counter mask.** The drawing-only mask hides 5 staff-side cells holding 41.0 person-s. It never overlaps the customer-side polygon, which starts at x = 0.181 while the mask ends at 0.18.

Nothing was boosted or relocated. Clipped detections still have no coordinates.

### What changed

| | Before (6D) | After (Stage 7) |
| --- | --- | --- |
| Default view | Time heat, 32×18 teal squares | **Traffic**: recorded visits per area (qualified zone stays) |
| Counter on the map | Label only | **"11 visits"** on the counter, equal to the API at every playhead |
| Time spent | Square cells, single hue | Smoothed field from the same API grid (mask applied before smoothing), cold-to-hot ramp with monotonic lightness |
| Coverage | Not disclosed | Counter customer side hatched as **"Partly out of view"** (76 % located), with "partly seen" in the summary |
| Summary | None | Ranked bars by area, a one-line headline and a detail per area. Tracker ids and diagnostics stay in Details |

Measured improvements on the real D export, whole recording:

- **Counter visits.** The count is now visible on the map (previously absent). It follows the replay timeline in event time, like the Counter visits card: **7 at 02:50, 10 at 04:35, 3 at 01:00 and 11 for the full recording**. This was checked by live tests, on the running presentation as well.
  - The map uses the counter visit events (`cashier_visited`), not `qualified_stays`.
  - The producer dates each event at the start of its counter stay, while a stay counts only once it qualifies (start + 3 s). At 02:50, G421-171 started at 02:48 and qualifies at 02:51, so the stays API reports 6 there.
  - The two sources agree once every stay has qualified (11 overall). Other areas use qualified stays.
  - Details explains the difference.
- **Counter share.** In Traffic the counter has 9 % of area visits (11 of 120).
- **Time-spent heat.** The heat still under-shows the counter. It now says so: 3 min 40 s of 4 min 47 s has a floor position.
- **Totals.** The time-spent total equals the API's `total_person_seconds` (3 329.9). The mass check holds, and the mask still hides 5 cells.

Before/after images:

- `frontend/screenshots/stage7/before_after_heatmap_D.png`
- `before_manager_D_1366*.png`
- `after_traffic_D_*.png`
- `after_time_D_*.png`

## Part B: cleaning workflow API (migration 0003)

Flow, each step from its own source: occupied → needs cleaning (dirty) → alert (`cleaning_opened`) → assigned (`acknowledge`) → **staff completed** (`staff_completed`, "Mark as cleaned") → **camera verified** (`cleaning_resolved`).

```http
POST /api/v1/runs/{run}/incidents/{incident}/actions
{"session_id": "…", "camera_id": "hall", "action_type": "staff_completed", "actor_id": "staff-alpha",
 "recording_ts_ms": 85000, "idempotency_key": "…"}
```

### Validation

The existing 5B.2 rules still apply: not open, already resolved, idempotent retries, a row lock per session, and out of order. In addition:

| Reason (409) | When |
| --- | --- |
| `not_assigned` | No claim visible at `recording_ts_ms` |
| `not_assignee` | The claim belongs to another actor (`details.actor_id`) |
| `already_completed` | A completion already exists; a later "Still in use" is also refused |
| `already_resolved` | The camera confirmed clear first. The UI explains this, with the time, and does not show it as a failure |

### Storage

- `incident_actions.action_type` accepts `staff_completed`.
- The new column `verification_grace_ms` is set only on completions, enforced by the check `ck_incident_actions_verification_grace_ms_valid`.
- The grace period is `DELEVER_VISITORS_CLEANING_VERIFICATION_GRACE_MS`, default 30 000. It is stored with each completion, so a later configuration change never rewrites earlier completions.
- Downgrade removes only completions.

### Derived at read time

Verification is derived from immutable inputs and never written. GET requests never write, so polling, rewinding and replay stay deterministic.

| `verification.status` | Meaning |
| --- | --- |
| `pending` | Completed, waiting for the camera until `completed + grace` |
| `review_required` | The camera still reports the table dirty or occupied after the grace period: a review request. `staff_status` is `verification_review`. A table the camera already sees as clear stays `pending` until the pipeline confirms it |
| `verified` | The camera confirmed clear. `review_since_ms` is kept if it confirmed late |
| `unavailable` | The camera cannot see the table (latest state `unknown`, or never observed). The manual completion stands; no review is raised |
| `camera_only` | The camera closed the task without a staff completion |

### Board additions

The board response gains:

- per row: `completion`, `verification` and `assignment_active` (a completion closes the assignment at once);
- `active_assignments`, per employee;
- `workflow`, the Manager summary.

The incident GET adds the same fields.

### Manager summary

The `workflow` object reports only measured intervals:

- alert to claim;
- claim to completion;
- completion to verification;
- alert to ready;
- dirty to ready (observed dirty start only);
- outstanding requests;
- requiring review;
- verification unavailable;
- completions: staff then camera verified, staff only (unverified), camera only.

It reports no hands-on cleaning time, no sanitation and no savings. Camera events and the 5B.1 `performance` are unchanged.

### Heatmap addition

`zone_located_person_seconds` holds the per-zone person-seconds of the included spatial bins, aggregated in SQL. It is checked against an independent sum in the PostgreSQL tests.

## Checks run

| Check | Result |
| --- | --- |
| Backend unit/API (`pytest`) | 1 337 passed, 39 skipped (vision extra not installed) |
| PostgreSQL 18 (`-m integration`, throwaway container) | 48 passed. This includes 0003 on a populated 0002 database, constraints, five concurrent completions, the two-client HTTP flow and the zone-located sum |
| Ruff, format, mypy strict | Clean (180 files formatted; 174 type-checked) |
| Frontend unit (vitest) | 104 passed |
| typecheck, build | Pass. The >500 kB chunk warning predates this stage |
| oxlint | 0 errors, 17 warnings, all pre-existing (shadcn, React hook warnings) |
| Mocked e2e (Playwright) | 13 passed |
| Live Stage 7 (`--project stage7`, 5185) | 11 passed |
| Live Stage 6 suite on the Stage 7 stack | 25 passed, including both clip tests with `RYM_OLD_EXCERPT` / `RYM_G421_CAL_CLIP` |
| Flag-off suite (5B.2 off API on 8022, UI 5186, temporary) | 11 passed |
| Stack shell tests | Resume, isolation and gitignore pass. All 11 pre-existing containers were still running |

The live Stage 7 suite covers:

- **Two independent browser contexts**: claim at 80 s, a second employee blocked, and "Mark as cleaned" at 85 s (a double click stores one).
- **Review at 115 s, then camera verified at 119 s**, with `review_since_ms` = 115 000 and completion → verification = 34 s.
- **Rewind and reload**: a rewind to 84 s hides the completion, and a reload restores the session.
- **Manager figures**: 4 s, 5 s and 1 min 28 s.
- **Concurrent and failed writes**:
  - concurrent completions from two devices store one;
  - a lost POST is retried with the same idempotency key;
  - a camera-first race is explained to the employee.
- **Synthetic coverage cases**: verification unavailable after a dropout, camera only, and review.
- **Older API without completion support**: the button is shown disabled with an explanation.
- **Phone**: the button is 294×56 px at 390 px width.
- **Café D**: counter equals the API, the mass is unchanged, partial coverage is shown, it follows the playhead backwards, and labels stay inside the frame at 1366, 1920 and 390 px.

Changed expectations in earlier suites follow from the new requirements:

- the default view is Traffic (was Heatmap), and Layout became part of Traffic;
- `heat-cells` became `heat-field`;
- one synthetic catalog entry was added.

No check was weakened. The per-cell comparison became a comparison of total mass and masked cells.

## Data used

- **Real**:
  - Otabek's `sample_table_events.jsonl` (`demo1`, T04);
  - the Stage 4C D export (café).
- **Synthetic, labelled**: `tests/fixtures/stage7/syn_s7_workflow_hall.jsonl` (run `syn_s7_workflow`, "Cleaning test · Synthetic"). It contains a camera dropout, a camera-first resolution and a table that is never verified, written by hand. Unit tests label their inline fixtures `syn_*`.

## Limitations

- **Actors.** They are unverified demo labels, and there is no authentication. The assignee check compares labels.
- **Review requests.** They are derived, not stored, and nobody is notified. Each one appears on the board and the staff card, and counts in the Manager summary.
- **Unavailable coverage.** This is known only from the table pipeline's `unknown` state. Camera health outside table events is not modelled.
- **Test data.** The real table sample has a single incident (T04), and the matching table footage remains unavailable. The unavailable and camera-only cases are shown on synthetic data only.
- **Traffic counts.** They count qualified stays, which include repeat visits and tracker fragmentation (seating has 59 stays from 53 tracker ids). They are not unique customers.
- **Time-spent heat.** It still under-shows the counter, because about a quarter of counter dwell has no floor position. This is disclosed rather than corrected. A fix belongs in the camera placement or a model that estimates occluded feet, which is outside this stage.
- **Layout.** Area rectangles remain approximate. The counter's customer-side area is the bounding box of the reviewed config polygon.
