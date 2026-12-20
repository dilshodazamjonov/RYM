# Stage 8B.1 verification: staff-confirmed cleaning workflow (MVP)

Product decision: the camera finds vacated dirty tables and raises the alert; the employee
confirms completion. Camera verification after a completion is out of the MVP and is kept
behind `DELEVER_VISITORS_ENABLE_CAMERA_VERIFICATION` (default `false`). Built on the Stage 8B
worktree (base `c547f8e`). Nothing is committed. The Stage 8B state was saved as a patch and
a tarball of new files before any change.

## Behaviour (default)

Customer leaves → camera classifies the table dirty → the producer's delay expires →
`cleaning_opened` (Needs cleaning) → "I'll take it" (In progress) → "Mark as cleaned"
(Completed: the task closes at once and moves to History with the employee and time).

- After a completion, the incident's later camera events are kept as raw camera facts. This covers `cleaning_resolved`, `review_needed`, a dismissal and dropouts. None of them reopens, duplicates or overwrites the completion. Every further action is refused (`already_completed`).
- Before a completion, the safeguards are unchanged:
  - reoccupation gives Needs review (`reoccupied`);
  - monitoring switched off gives Monitoring disabled;
  - the camera confirming a clear table first gives Cleared (`closed_by_camera`, not a staff completion).
- **Repeat alert.** A new `cleaning_opened` on a table whose dirty episode was already marked cleaned in the session is a repeat of the same visit. The test is that the table was not occupied at the completion and has not been occupied since. Such an alert is `repeat_alert`: not a task, not counted, no actions accepted. Any occupancy after the completion makes the next alert a genuinely new request.
- **Conflicts.** One claim per incident and session. Only the claimant can complete, and only once. Concurrent requests store one action, as before (session row lock plus unique constraints).
- **Manager figures.** All come from the session's stored actions:
  - outstanding and completed requests;
  - average response (alert to "I'll take it");
  - average claim to completion;
  - average alert to completion;
  - completed per employee (unverified demo labels);
  - needs review and monitoring disabled.

  A figure with no measurement shows "—", never zero. None of them is labelled as verified physical cleaning time.
- **Browser setting.** The browser follows the API's setting (`GET /api/v1/runs/{run_id}/cleaning-workflow`). Browser-only replays use `VITE_CAMERA_VERIFICATION`, default off.

Camera verification on: the Stage 7/8B behaviour is unchanged (Awaiting verification, grace
period, review, verified). The only change is that the frontend status for "marked cleaned,
waiting for the camera" is now called `awaiting_verification`. No database migration (Alembic
head stays `0003`).

## demo1 scenario (scripted presses, Otabek's sample)

| Instant | Expected | Verified (API board + two browsers) |
| --- | --- | --- |
| 76 s | alert opens | Needs cleaning |
| 80 s | "I'll take it" | In progress; second claim refused `already_claimed`; completion by the other employee refused `not_assignee` |
| 100 s | "Mark as cleaned" | Completed at once, Active 0, History 1, other browser updates by polling |
| figures | 4 s / 20 s / 24 s | `alert_to_claim` 4 000, `assignment_to_completion` 20 000, `alert_to_completion` 24 000 (API and UI) |
| 119 s | camera resolution | incident `resolved` at 119 000 kept; staff status still `completed`; `completed` 1, `closed_by_camera` 0 |
| rewind 90 / 79 / 70 s | history | In progress / Needs cleaning / no task |
| reload | persistence | session restored from this browser, task still Completed |

## Checks run

| Check | Result |
| --- | --- |
| ruff check, ruff format, mypy strict (src + tests) | clean (181 files) |
| Backend unit + API | 1 374 passed, 2 skipped |
| PostgreSQL integration (disposable `rym_s8b1_test`, removed afterwards) | 61 passed (4 new 8B.1 tests: demo1 over HTTP with two clients, six concurrent completions store one, repeat alert, new visit) |
| Producer (`unoccupied_tables`, unchanged in 8B.1) | 26 passed (`test_dataset_prep` not run: `imagehash` missing) |
| Frontend typecheck, oxlint | clean; 0 errors, 17 existing warnings |
| vitest | 126 passed, 13 skipped (real 5B.1 example files not present) |
| Build + mocked e2e | 13 passed |
| Live Stage 6 (fresh stack, default API) | 25 passed |
| Live flag-off (5B.2 routes off, private API :8033 + preview :5197, stopped afterwards) | 11 passed (previously skipped) |
| Live Stage 7 (camera verification on) | 11 passed |
| Live Stage 8B (camera verification on) | 6 passed |
| Live Stage 8B.1 (default API, two browser contexts) | 2 passed |

Requirement changes in existing tests (not weakened):
- Stage 7/8B verification tests now switch camera verification on explicitly, and the renamed `awaiting_verification` status is updated.
- Two live checks expected the camera-confirmation figures on the Manager page. They now assert those figures are hidden by default and check the camera values (43 s, 1 m 28 s) through the API.
- One Stage 6 test read a session id before the new session had replaced it (a race). It now waits for the change.

## Screenshots (`frontend/screenshots/stage8b1/live/`)

1. `01_staff_completed_100s_owner.png`: Staff, Completed in History, five steps, 4 s / 20 s / 24 s, map "Marked cleaned".
2. `02_manager_figures_100s.png`: Manager MVP figures and per-employee count (demo label).
3. `03_replay_completed_100s.png`: Replay 40/60, "Completed · staff-alpha · 01:40".
4. `04_staff_history_repeat_150s.png`: synthetic repeat alert shown as Completed (repeat), nothing to do.
5. `05_manager_cycles_170s.png`: four completions, two per employee, one repeat alert not counted.

## Limitations

- **Demo layer only.** Actor names are unverified demo labels. The scripted presses at 80 s and 100 s are a demo scenario, not measured staff behaviour.
- **Completions are not checked against the camera.**
  - A completion is accepted even while the camera still sees the table dirty or cannot see it.
  - The illustrated demo1 scene keeps drawing dishes until the camera's own clear at 119 s, while the status reads Completed.
- **Repeat detection** relies on the camera's occupancy states. A missed occupancy (false negative) would merge a genuine new visit into the earlier completion. A false occupancy (the Stage 8A standing-people problem) would split a single visit into a new request.
- **Setting changes are retroactive.** The setting is per deployment, not per session. Switching camera verification on reinterprets earlier sessions' completions under the grace-period rules, using the grace stored with each completion.
- **No real dirty → clean footage** yet (Stage 8C).
