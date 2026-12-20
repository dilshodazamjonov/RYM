# Stage 8B verification: end-to-end cleaning workflow and integration repair

Date: 2026-12-20. Base: `c547f8e` (Stage 7 on main, rebased onto Otabek's `e128e89`).

Work was done in a detached git worktree (`/home/khaled/projects/RYM-s8b`). The presentation UI on :5175 is a Vite dev server running from the main checkout, so editing that checkout would have hot-reloaded the live demo.

Nothing was committed or pushed. The presentation stack (`rym_s6`, :5175/:8011/:55471) and its session `rym-judge` were left untouched; its database was only read once with `pg_dump`.

The user explicitly authorised changes to `unoccupied_tables/` for this stage, overriding the read-only rule in `CLAUDE.md`. No detector, model, weight or threshold was changed, and nothing was tuned on the held-out 17:20 recording.

The contract itself is in [table_contract.md](table_contract.md).

## Defects from Stage 8A and their fixes

| Defect (8A) | Fix | Where |
| --- | --- | --- |
| Switching dirty monitoring off emitted `cleaning_resolved` + two "cleaned" notifications, counted everywhere as a camera-verified cleaning | Producer emits `cleaning_dismissed`. Consumer classifies both forms as `dismissed`: never resolved, verified, "ready" or in delay statistics. Staff actions are refused (`monitoring_disabled`), and a prior manual completion is kept unverified | producer `state_machine.py`, `analytics.py`; `domain/events.py`, `analytics/replay.py`, `projection.py`, `actions.py`, `cleaning_workflow.py`, `session_board.py`; frontend `projection.ts`, `workflow.ts` |
| `review_needed` never closed an incident here; actions still accepted | Review ends the incident (`review`), assignment closed, actions refused (`reoccupied`), visible review record | same |
| Duplicate "cleaned" notifications | One notification per outcome, `(incident, action)` never repeated | producer `live_process.py` |
| Duration "mismatch" diagnostics on every real incident | Removed; producer durations keep their meaning; 1.1 fields give departure and clear-start instants; only internal producer consistency is checked | `projection.py`, `projection.ts` |
| Dirty episode restarted after a camera dropout (frontend) | Episode classification time survives `unknown` gaps; `unobserved_ms` reported | `replay.py` (`dirty_episode`), `projection.ts` |
| `cam_g421` vs `G421` | Producer writes `G421`. Importer refuses `cam_g421` unless `--camera-alias cam_g421=G421`, which keeps ids and records `producer_camera_id` | producer configs; `application/table_import.py`, CLI |
| No recording identity | Producer run manifest; importer checks file name, frame count, fps, offset and SHA-256 against run media / stored table recording | producer `live_process.py`; `integrations/table_run_manifest.py`, `table_import.py` |
| Producer timestamps two frames late (+66.7 ms) | `ts_ms = round(frame_index × 1000 / fps)`. Verified frame by frame against this project's decoder: 9 002 + 9 001 frames, identical timestamps and pixels. Historical files are moved onto the grid by `--legacy-opencv-timeline` (original kept as `producer_ts_ms`) | producer `live_process.py`, `pipeline.py`; `table_import.py` |
| A `cleaning_resolved` with any reason counted as camera confirmation | Only `sustained_clear_verified` is a confirmation; any other reason, or none, is `unconfirmed` (needs review) | `events.py`, `replay.py`, `actions.py`, `cleaning_workflow.py`, `projection.ts` |
| Table and visitor data could not share a run | Verified joining (media + manifest of the same file), inventory and recording attached append-only; Manager and Replay show both on one timeline | `table_import.py`, `repositories.py`; `ManagerView.tsx`, `ReplayView.tsx` |
| No occupancy, dirty-duration or turnaround figures | Producer `arrival_ms` (1.1) + `departure_ms` + `clear_since_ms` give occupancy, dirty duration and turnaround; null when evidence is missing | producer `state_machine.py`; `projection.py`, `session_board.py`, `workflow.ts` |
| Camera metadata dropped | `clip_id`, `resolution`, `fps_hint`, `sample_fps` kept in the inventory | `inventory.py`, `table_camera_config.py` |
| Technical figures on main screens; provenance unclear | Producer values moved to Details ("Cleaning timing"); every view shows "Camera recording", "Scripted demo" or "Synthetic test data" | `DetailsPanel.tsx`, `ScopeLine.tsx`, `scope.ts` |
| Inventory dropped `monitor_dirty`, polygons and seat zones | Kept through import, run metadata and API (`dirty_monitoring`, `table_outline`, `seat_zones`); frontend draws them on verified footage | `inventory.py`, `table_camera_config.py`, `projection.py`; `apiRun.ts` |
| Label `reoccupied_before_clear` | Corrected to the producer's `reoccupied_before_clearing` | `format.ts`, `syntheticScenario.ts` |
| Scripted `demo1` labelled "Recorded" | "Hall demo · Illustrative" + notices on Staff, Manager and Replay | `catalog.ts`, `IllustrativeNotice.tsx` |
| `python-dotenv` missing from producer deps; offline analytics counted legacy dismissals as cleanings | Added; analytics counts `incidents_dismissed` separately | producer `pyproject.toml`, `requirements.txt`, `analytics.py` |

## Checks run

| Check | Result |
| --- | --- |
| Ruff check, Ruff format | Clean (208 files formatted) |
| mypy strict (`src`, `tests`) | No issues in 179 source files |
| Backend unit/API (`pytest`) | 1 385 passed, 62 skipped. The baseline in this worktree was 1 324 / 53; the 9 extra skips are the new PostgreSQL tests without a database |
| PostgreSQL 18 (`-m integration`, throwaway container `rym_s8b_test_pg`, includes migration tests 0001–0003) | 57 passed (48 earlier + 9 Stage 8B) |
| Producer (`unoccupied_tables`, `pytest`) | 26 passed (19 earlier + 7 contract 1.1). `test_dataset_prep.py` not run: `imagehash` is not installed in the environment used |
| Frontend typecheck (`tsc -b`) | Pass |
| oxlint | 0 errors, 17 warnings (all pre-existing) |
| Frontend unit (vitest) | 109 passed, 13 skipped (baseline 92 / 13) |
| Build + mocked e2e (Playwright, own preview on :5199) | Build passes; 13 passed |
| Live Stage 6 suite, fresh isolated stack with presentation-equivalent data (:5195) | 25 passed, including both clip tests and demo1 / G421 visitor flows |
| Live Stage 7 suite, same stack | 11 passed |
| Live Stage 8B suite, after importing the 8B runs (two browser contexts) | 6 passed |
| Flag-off suite (5B.2 routes off) | **Not run** (needs a second API with the flag off) |

Isolated stack:

```
RYM_STACK_MODE=presentation RYM_S6_PG_PORT=55495 RYM_S6_API_PORT=8031 RYM_S6_UI_PORT=5195 \
RYM_LOCAL_OUTPUTS=<main>/visitors_monitoring/outputs RYM_LOCAL_MEDIA_DIR=<main>/frontend/.local-media \
frontend/scripts/stage6-stack.sh up
```

This is the ownership-checked 6C script, project `rym_20e4b9d5d3`. Additional imports:

- `syn_s7_workflow`;
- `syn_s8b_producer_v1_1` and `syn_s8b_producer_e128e89` (with the G421 config);
- `tbl8b_g421_cal_1650_v11` (real inference, config + manifest);
- `tbl8a_g421_cal_1650_auto` (Stage 8A output, `--camera-alias cam_g421=G421`).

### Regression coverage (requirement → tests)

| Requirement | Tests |
| --- | --- |
| Genuine resolution | `test_stage8b_cleaning.py::test_genuine_cleaning_resolution_reports_every_instant_separately`; producer `test_timing_fields_on_a_full_cleaning`; live stage8b test 1 (T03) |
| Completion before camera | `test_staff_completion_before_camera_confirmation`; Stage 7 live/PG suites |
| Camera before completion | `test_camera_confirmation_before_staff_completion`; Stage 7 `test_camera_resolution_before_completion_is_refused` |
| Monitoring disabled during an active incident | `test_disabling_monitoring_dismisses_without_counting_a_cleaning`, `test_monitoring_disabled_during_an_active_assignment` (1.1 + legacy); PG `test_monitoring_disabled_during_an_assignment_is_never_a_cleaning` (HTTP, 2 clients); producer `test_disabling_monitoring_dismisses_and_never_resolves`; vitest `monitoring switched off is never a cleaning`; live stage8b test 1 (T04) |
| Reoccupation before clearing | `test_reoccupation_ends_the_assignment_and_leaves_a_review_record`; PG `test_reoccupation_ends_the_assignment_and_refuses_later_actions`; vitest `reoccupation before clearing`; live (T05) |
| Camera dropout and recovery | `test_camera_dropout_does_not_restart_the_dirty_episode`, `test_completion_while_the_camera_cannot_see_the_table_is_unavailable_not_verified`; vitest dropout case |
| Duplicate events and notifications | `test_duplicate_alerts_and_outcomes_keep_the_first_and_are_diagnosed`; producer `test_live_run_writes_one_outcome_notification_and_a_manifest`, updated `test_auto_reference_from_quiet_video...` (exactly one `cleaned`) |
| Concurrent employee actions | PG `test_concurrent_claims_by_different_employees_store_one` (6 connections); live stage8b: two browsers claim T04 at once, one stored, the other told "Already taken by …"; Stage 7 concurrent completions |
| Replay seeking backwards | `test_seeking_backwards_reopens_the_incident` (3 outcomes); vitest; live stage8b (rewind to 02:05 restores T04/T05 assignments) |
| Stage 7 database compatibility | Read-only `pg_dump` of the presentation DB restored into the throwaway container: Alembic 0003 (no migration needed), demo1 reimport with the geometry config 11 duplicates / 0 inserted, `rym-judge` readable, claim + completion + camera verification 201/201 and `verified` |
| Camera identity and recording mismatches | `test_stage8b_identity.py` (19 tests); PG `test_legacy_camera_file_with_alias_manifest_and_geometry`, `test_recording_mismatch_is_refused_before_anything_is_stored`, `test_inventory_stored_before_8b_still_matches_its_config`; live stage8b test 4 (wrong-resolution footage refused) |
| Both producer versions read alike | `test_stage8b_producer_fixtures.py`; vitest `both producer versions give the same outcomes`; live stage8b test 2 |

## Frame alignment (verified)

`frame_alignment.py` (scratch) decoded each recording twice:

- with this project's `RecordedVideoSource` (OpenCV, `ts_ms = PTS − PTS(frame 0)`);
- with the producer's sequential read and `round(k × 1000 / fps)`.

| Recording | Frames | Timestamps equal | Pixels equal (MD5 per frame) | Pre-1.1 offset |
| --- | --- | --- | --- | --- |
| 16:50 calibration | 9 002 | 9 002 | 9 002 | +66 / +67 ms (last frame excepted) |
| 17:20 main | 9 001 | 9 001 | 9 001 | +66 / +67 ms (last frame excepted) |

The 17:20 recording was only decoded here. No inference was run on it and nothing was tuned on it.

## Reconciliation on the isolated stack

| Check | Result |
| --- | --- |
| Stage 8A file (`cam_g421`, pre-1.1), imported with `--camera-alias cam_g421=G421 --legacy-opencv-timeline 30` | 52 events; `producer_ts_ms − ts_ms = 67` for every event; ids unchanged |
| Corrected 8A file vs the contract 1.1 rerun of the same recording | All 52 transitions identical (time, table, state, reason) |
| Combined run `ve3_g421_cal_final_full`: no manifest / 17:20 manifest / 16:50 manifest | Refused / refused (`… is not the run's media …`) / 52 inserted; re-import 0 inserted |
| Combined run content | 52 table events identical to the table-only run; 17 visitor events unchanged |
| Replay vs API (`reconcile`) on every live test page | No "replay and API differ" warning; the live suites assert the API figures against the screen |

## Real producer output (contract 1.1)

The producer was rerun with the frozen config on the **calibration** recording only (16:50, `--auto-reference`, `cctv_live`, COCO `yolo11n`, no tableware weights). Run id: `tbl8b_g421_cal_1650_v11`.

- **52 `table_state` events.** These are the same 52 transitions, in the same order with the same reasons, as the Stage 8A run, each exactly **67 ms earlier**: the corrected timeline. CV behaviour is unchanged.
- **0 cleaning incidents.** This is the honest result; Stage 8A found most occupied states are standing people.
- **Manifest:** SHA-256 `88b21714…6786`, 9 002 frames, 30 fps, 1920×1072, `duration_ms` 300 033.
- **Recording agreement.** Our visitor decoder report for the same file (`ve3_g421_cal_final_full` run media) gives the same file name, 9 002 frames, 300 033 ms span and 30 fps.
- **Imports.** Reimport: 52 duplicates, 0 inserted. The 8A file (`cam_g421`) is refused without an alias and imported with it; ids are unchanged and `producer_camera_id` is `cam_g421`.
- **Footage overlay.** On a 1920×1072 H.264 copy of the same recording, made in scratch (original untouched), the seven inventory polygons sit on the real tables. The 1280×715 annotated copy is refused: "camera G421 records 1920×1072".

## Screenshots

These are in `frontend/screenshots/stage8b/live/` (git-ignored; the Stage 6/7 suites wrote `live6/` and `live7/`):

1. `01_staff_in_progress_105s_alpha.png`: three "In progress" tasks after a concurrent claim
2. `02_staff_monitoring_disabled_131s_bravo.png`: T04 "Monitoring disabled · closed without cleaning", camera step "Not verified"
3. `03_staff_reoccupied_141s_bravo.png`: T05 "Needs review · guests sat down before clearing"
4. `04_staff_cleared_157s_alpha.png`: T03 "Cleared · cleaned by staff-alpha, camera verified", alert to camera confirmation 56 s
5. `05_manager_outcomes_157s.png`: Manager: 1 verified, 1 monitoring disabled, 1 reoccupied; alert → camera confirmation 56 s, marked cleaned → confirmation 17 s, dirty → ready 1 min 31 s
6. `06_manager_legacy_producer.png`: the pre-1.1 producer's run reads identically
7. `07_hall_demo_illustrative.png`: demo1 labelled illustrative
8. `08_real_inference_polygons_on_footage_30s.png`: real G421 inference with inventory polygons on the recording
9. `09_combined_manager_60s.png`: combined run (16:50). Hall summary and the door summary of the same recording, labelled "Camera recording"
10. `10_combined_replay_60s.png`: combined run in the 40/60 Replay with table polygons on the real footage and door figures at the playhead

## Limitations

- **No real dirty→cleaned sequence exists in the available footage** (Stage 8A). Every cleaning outcome shown is synthetic or scripted, and labelled so. The only real-footage run has no incident.
- **Occupancy on G421 is unreliable.** Standing people count as seated (Stage 8A); unchanged here, because detectors and thresholds were out of scope.
- **Restarts skip the stricter dirty rules.** The producer's restart paths (`initial_observation`, `visibility_restored`) can enter `dirty` without the stricter clear→dirty guard. This is a producer state-machine behaviour, not changed.
- **Old runs keep no geometry.** Runs whose inventory predates 8B (e.g. the presentation `demo1`) have no geometry; a run created after 8B from the same config does. Run metadata is immutable.
- **No overlay without frame size.** Table runs without a manifest have no frame size, so the frontend does not overlay polygons on footage for them.
- **Combined runs need verified media.** Only the 16:50 calibration run has decoder-verified media in the database; the 17:20 visitor run (`s4c_main_D_botsort_R`) has none, so table events for it are refused until its media record exists.
- **The combined Replay uses the table layout.** It shows the door figures at the playhead, but not the visitor line and zone overlay of the door Replay.
- **Synthetic T22 is now unconfirmed.** Stage 7's T22 (`synthetic_clear_verified`) is no longer a camera confirmation. The Stage 7 live test was updated; a genuine camera-first case is covered by demo1 (PostgreSQL) and Stage 8B T03.
- **Actors are unverified demo labels.** There is no authentication.
