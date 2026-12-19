# Stage 5B.2 verification: persistent staff actions and visitor analytics

Date: 2026-12-19. Platform: WSL2, Python 3.12, PostgreSQL 18.6 (throwaway `postgres:18-alpine`). CPU only, no inference. API contract: [analytics_5b_2.md](analytics_5b_2.md).

## Verdict per feature

| Feature | Backend | Evidence |
| --- | --- | --- |
| Incident acknowledgement ("I'll take it") and review ("Still in use") | **PASS** | 22/22 live checks with two independent clients (each request from its own OS process), 3/3 after a restart of the API, 5/5 with two isolated Chromium contexts, 12 PostgreSQL tests including 6 concurrent competing claims (1 winner) and 5 concurrent identical retries (1 row) |
| Replay sessions (shared, fresh = clean, reload restores, rewind hides, reads never write) | **PASS** | Same as above. 22 polling reads created 0 actions; ordinary analytics contain no staff data. |
| Replay timing and table sample | **PASS** | T04: no request at 75 999, one at 76 000, assigned at 90 000 with 14 000 ms since the alert, unassigned after rewinding to 79 000, resolved by the camera at 119 000. Alert→resolution 43 000 ms and dirty→resolution 88 000 ms; producer 60 000/98 000 preserved with diagnostics. T02 unknown during [60 000, 68 000) and excluded from occupancy. |
| Verified duration and media references | **PASS** | The G421 decoder report gives 300 033 ms, verified (full decode, 9 002 frames, consistent), offset 0, coverage 0–300 000. Partial and untrustworthy reports are refused or left unverified (unit tests). `demo1` keeps the latest-event fallback. |
| Import of Stage 4B streams | **PASS** | ve3 and ve4 import fully. Second import adds 0 rows. Streams were added to an event-only run with 0 duplicate events. A conflict rolls back everything. Malformed input fails with `file:line`. A missing optional stream disables only its own metrics. |
| Migration 0002 | **PASS** | Fresh upgrade. Upgrade of a populated 0001 database with an identical event content hash before and after. Downgrade to 0001 keeps all rows. Re-upgrade works. Offline SQL: 13 CREATEs, no ALTER or DROP of existing tables. |
| Queue metrics | **PASS** | Outcomes and peak equal `report.json` for both runs. Gaps are uncovered, never counted as zero (synthetic test). |
| Movement heatmap | **PASS** | The grid mass equals an independent eligible-weight sum at every instant tested. Edges and corners land in the right cells. Only bins ending by `as_of_ms` are included. |
| Sessions, zones, journeys | **PASS** | End reasons equal `report.json`. Counter interactions are 12 across 10 tracker identities (ve3). There are 0 completed journeys, so rates are null with a reason. Positive cases were verified on the labelled synthetic fixture. Snapshots grow monotonically, with no future leakage. |
| 5B.1 routes unchanged | **PASS** | With the switch on or off, the 5B.1 OpenAPI operations are identical. All 19 frozen 5B.1 `demo1` example responses are reproduced byte for byte. |
| Frontend integration | **NOT VERIFIED (out of scope)** | The frontend was not changed. Its buttons are not connected to these endpoints. The browser check used plain `fetch` in two Chromium contexts, not the app. |

## Protection of the parallel sessions

* **5A.2's API** (PID 1435593, port 8000, database `delever_s5a2_demo_pg` on 55442) runs `python -m delever_visitors.api`, a plain uvicorn server without auto-reload. It kept running the code it started with. I never contacted, migrated, restarted or stopped it, and I never used name-based process termination.
* **5A.2 restart during this stage.** While I was working, 5A.2 restarted its own API from its own shell (now PID 1464933, port 8000, switch not set), so it loaded the in-tree code. A read-only check at the end found `/health` ok, `/ready` ready with the database ok, and its OpenAPI showing the 10 Stage 5B.1 paths and no 5B.2 routes: the switch-off behaviour worked as designed.
* **Work location.** All work is in-tree under `visitors_monitoring/`, kept importable at every step. The new routes register only with `DELEVER_VISITORS_ENABLE_STAGE_5B2=true` (default off). If 5A.2 restarts its API without the switch and without migration 0002, it gets 5B.1 behaviour. The OpenAPI equality test and the 19 identical example responses verify this.
* **My resources:**

  | Resource | Details |
  | --- | --- |
  | Container | `delever_s5b2_verify_pg` (`postgres:18-alpine`, tmpfs, `--rm`) on 127.0.0.1:55461, databases `delever_s5b2_e2e`, `delever_s5b2_test` and `delever_s5b2_mig_test` |
  | API on 127.0.0.1:8766 | Started and stopped only by recorded PID: 1450738, 1469335, 1478203, 1478643, 1480602, 1482742, 1482906 (restarts) |

  All of them were removed at the end.
* **Untouched:** `frontend/`, the vision code, camera configs, Otabek's files, existing exports, the 5B.1 response fixtures (`outputs/analytics/examples/`), shared environment files, README, pyproject.toml and uv.lock. No Git operations were performed. Stage 4C completed no new export during this work, and no partial output was read.

## Reconciliation with the completed exports (live HTTP)

`ve3_g421_cal_final_full` (original G421 baseline; the exit was later judged false):

| as_of_ms | Entries/exits | Cashier events/tracks | Counter stays/tracks | Sessions started | Completed journeys | Queue now / peak / mean | Heatmap person-s |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 60 000 | 1 / 0 | 3 / 3 | 3 / 3 | 31 | 0 | 0 / 2 / 1.150 | 473.4 |
| 180 000 | 1 / 1 | 9 / 8 | 9 / 8 | 100 | 0 | 0 / 2 / 0.433 | 1 461.0 |
| end (300 033) | **2 / 1** | **12 / 10** | 12 / 10 | 165 | 0 | null (after coverage) / 2 / 0.260 | 2 656.1 |

`ve4_R_recommended` (R calibration):

| as_of_ms | Entries/exits | Cashier events/tracks | Sessions started | Queue now / peak / mean | Heatmap person-s |
| --- | --- | --- | --- | --- | --- |
| 60 000 | 1 / 1 | 3 / 3 | 28 | 0 / 2 / 1.150 | 482.3 |
| 180 000 | 3 / 1 | 8 / 8 | 94 | 1 / 2 / 0.444 | 1 507.1 |
| end (300 033) | **4 / 2** | 11 / 10 | 159 | null / 2 / 0.283 | 2 724.2 |

Differences from `report.json`, investigated. No source data was changed and no total was hard-coded.

* **Mean waiting:** 0.260 against the producer's 0.262 (ve3), and 0.283 against 0.288 (ve4). The backend integrates the 1 s sample grid; the producer integrates processed frames.
* **Completed waits:** 0 against the producer's 1. The single complete waiting stay (27 700 ms) began at 0 ms, the first processed instant, so its start was not observed. It is reported under `started_at_recording_start` instead of as a measured wait.
* **Heatmap total:** 2 656.1 s against 2 657.8 s in the raw file. The 8 bins of 300 000–301 000 end after the playhead (300 033) and are excluded until complete.
* **Queue outcomes, peak, session end reasons, entries, exits and counter interactions are equal.** An early mismatch (`candidate:unknown` 9 against 10) was a defect: stays closed by the recording end were treated as undecided. It was fixed by deciding each end from its end reason.

## Defects found and fixed

1. **Spatial weights.** My model rejected spatial bins whose `weight_ms` exceeded the bin length. The producer legitimately attributes up to `max_weight_ms` from before the bin, so the bound is now `bin + max_weight_ms`.
2. **Repeated queue samples.** The final queue sample repeats an instant (forced closing sample). Both rows are kept with `seq`.
3. **Split spatial bins.** A spatial bin is split on a session change, so `session_key` was added to its key.
4. **Queue outcome decisions** used `service_link_ms` even for stays ended by the recording end (`candidate:unknown` 9 instead of 10). Ends and outcomes are now decided by end reason.
5. **Empty timeline for stream-only runs.** Runs without events or a duration had an empty timeline (default `as_of_ms = 0`), which the first synthetic benchmark exposed. Stream endpoints now fall back to the processed coverage (`as_of_source: "processed_coverage"`); 5B.1 rules are unchanged (unit-tested).
6. **Integration test fixture** truncated only two tables (the new foreign keys broke it). The schema test now compares every ORM table, including unique constraints.
7. **Test and script mistakes,** none of them product defects:
   * two wrong expected counts in my tests;
   * the live script failed to parse the plain-text CORS preflight body;
   * the synthetic generator produced an invalid `unknown→unknown` transition.

## Tests actually run (final)

| Check | Result |
| --- | --- |
| `ruff check .` | All checks passed |
| `ruff format --check src tests migrations` | 175 files formatted |
| `mypy` (strict, src + tests) | No issues in 171 files |
| `pytest -m "not integration and not vision"` | **1 268 passed** |
| `pytest -m integration` (PostgreSQL 18, `delever_s5b2_test`) | **40 passed** (includes 12 Stage 5B.2 and the populated 0001→0002 migration test) |
| Live HTTP (`verify_live.py`) | 22/22 before restart, 3/3 after restart, 21/21 reconciliation |
| Two Chromium contexts (`two_browser_contexts.mjs`) | 5/5 |
| 5B.1 regression (19 frozen `demo1` examples) | 19 identical |
| Real migration on a populated 5B.1-style database | Pass, event hash `2f5c312c…` unchanged |

Not run:

* the `vision` marker (it would run CV);
* Windows;
* frontend integration (frontend is out of scope).

## Performance (measured)

HTTP latency is the median of 20 requests against the live API on 127.0.0.1:8766. The in-process measurements use the SQL statement listener and `tracemalloc` peak, and `tracemalloc` itself inflates in-process times.

| Request | Data | HTTP median | SELECTs | Peak alloc |
| --- | --- | --- | --- | --- |
| demo1 overview (5B.1) | 11 events | 4.7 ms | 3 | 0.06 MB |
| demo1 staff board | 11 events + actions | — | 5 | 0.06 MB |
| demo1 incident state | | — | 4 | 0.04 MB |
| ve3 queue (60 s buckets) | 302 samples, 129 stays | 9.2 ms | 6 | 0.57 MB |
| ve3 journeys | 165 sessions, 129 stays | 13.2 ms | 6 | 1.23 MB |
| ve3 heatmap 32×18 | 2 924 bins (aggregated in SQL) | 8.6 ms | 6 | 0.14 MB |
| synthetic queue | 1 h: 3 601 samples, 4 000 stays | 60.7 ms | 6 | 15.9 MB |
| synthetic journeys | 2 000 sessions, 4 000 stays | 86.1 ms | 6 | 21.8 MB |
| synthetic heatmap | 58 707 bins | 35.8 ms | 6 | 0.20 MB |

* Importing the synthetic hour (68 308 rows) took 10.3 s in one transaction.
* The number of statements per request is fixed, so there is no N+1 query.
* The heatmap never loads raw rows.
* No cache was added.

## Reproduce

All commands run from `visitors_monitoring/`. Set `DELEVER_VISITORS_DATABASE_URL` to a disposable database first.

1. Migrate:

   ```bash
   uv run --no-sync alembic upgrade head
   ```

2. Import Otabek's sample with its camera inventory:

   ```bash
   uv run --no-sync python -m delever_visitors.cli.import_table_events ../unoccupied_tables/handoff/sample_table_events.jsonl --run-id demo1 --create-run --camera-config ../unoccupied_tables/configs/sample_camera_hall.json
   ```

3. Import both Stage 4B exports with their streams and the decoder report:

   ```bash
   for r in ve3_g421_cal_final_full ve4_R_recommended; do uv run --no-sync python -m delever_visitors.cli.import_visitor_events outputs/visitor_events/$r/G421/events.jsonl --run-id $r --create-run --with-streams --media-report outputs/reports/g421_cal_trk_final_full/G421.json; done
   ```

4. Start the API with the switch on:

   ```bash
   DELEVER_VISITORS_ENABLE_STAGE_5B2=true DELEVER_VISITORS_API_PORT=8766 .venv/bin/python -m delever_visitors.api
   ```

5. Run the live checks, restarting the API between the first two:

   ```bash
   python outputs/analytics/stage_5b_2/scripts/verify_live.py before-restart http://127.0.0.1:8766
   python outputs/analytics/stage_5b_2/scripts/verify_live.py after-restart http://127.0.0.1:8766
   python outputs/analytics/stage_5b_2/scripts/verify_live.py reconcile http://127.0.0.1:8766
   ```

6. Run the browser check with the frontend's installed Playwright (read-only):

   ```bash
   node outputs/analytics/stage_5b_2/scripts/two_browser_contexts.mjs http://127.0.0.1:8766 $PWD/frontend/node_modules
   ```

## Enabling the new backend after 5A.2 finishes

Do this only once 5A.2 has finished its tests.

1. **Stop 5A.2's API** (its own session, or its recorded PID).
2. **Migrate its database.** The migration is additive and existing rows are untouched. Taking a `pg_dump` first is optional.

   ```bash
   DELEVER_VISITORS_DATABASE_URL=<5A.2 database URL> uv run --no-sync alembic upgrade head
   ```

3. **Optionally import the visitor exports** (step 3 of *Reproduce*). Importing into the run the frontend already uses adds only streams and media, with no duplicate events.
4. **Start the API with the switch on:**

   ```bash
   DELEVER_VISITORS_ENABLE_STAGE_5B2=true python -m delever_visitors.api
   ```

5. **Undo:** restart without the switch to get 5B.1 behaviour. `alembic downgrade 0001` drops only the 5B.2 tables. A run duration set by a verified import stays on `analysis_runs`.

## Unresolved

* **Producer durations.** The meaning of Otabek's `duration_ms` is still open; the question is in [analytics_5b_2.md](analytics_5b_2.md#question-for-otabek-not-sent).
* **Associations.** `associations.jsonl` (ve4 tracklet associations) and `crossings.jsonl` are not persisted. Journey IDs are preserved as the producer's `track_id`/`session_id` strings, and the stitching summary and journeys map are kept in the stream provenance.
* **No authentication.** `actor_id` is an unverified demo label (`actor_verified: false`).
* **Draft geometry.** Real G421 exports have 0 completed journeys, so journey durations and rates are verified only on synthetic data. The geometry is a draft and the thresholds are uncalibrated (Stage 4B warnings).
