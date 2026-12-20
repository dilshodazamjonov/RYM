# Stage 8B.2 verification: interactive cleaning demonstration in Staff

Built on the uncommitted Stage 8B.1 source (default manual workflow confirmed: camera
verification is off, so “Mark as cleaned” closes the task; `enable_camera_verification` and
`VITE_CAMERA_VERIFICATION` both default to false). The patch changes the web app only: no
backend, database or producer file is touched. Nothing is committed.

## What changed

- **Staff on a recording without a table inventory** (the café, visitor activity only) no longer shows an empty table plan and “All caught up”. It says **“This recording tracks visitor activity”** and offers **Start cleaning demo** and **Open café analytics**. Table runs keep their ordinary zero-task state.
- **Starting the demo.**
  - The app first checks that the API has the shared-session routes and `demo1`.
  - It then creates a fresh shared session for `demo1` / `hall` through the API.
  - Only then does it switch to that run, at 00:26, playing at 5×.
  - Nothing switches, and nothing is shown as started, before the API has stored the session. An unreachable API, the routes switched off, a missing `demo1` or a refused session each give a plain message with **Try again**. The technical text is in a disclosure and in Details.
- **Demo mode** (`?demo=cleaning`) shows the **Illustrated demo** bar with **Back to Café · Recorded**, which returns to the run, time and view the demo was started from. A browser that joined by link gets **Leave demo** instead. The demo session is private: this browser's remembered `demo1` session is restored on the way back.
- **Layout and timing.**
  - The Replay 40/60 layout: the presenter's guide and the task queue on the left, the illustration of Table 04 by the window on the right, the playhead and speed below. On phones the order is illustration, transport, then guide and queue.
  - The guests get up and leave at 00:31 and the dishes stay. The real `cleaning_opened` arrives at 01:16; the guide says “Raised 45s after the guests left (camera events at 00:31 and 01:16)”, read from the events.
- **Notification.**
  - Forward playback across the alert raises one in-app notification, “Table 04 needs cleaning · Window”. It is announced in a polite live region and never takes focus.
  - **View task** focuses the task's first action. Escape or × dismisses it, and the task stays open.
  - It is never repeated by polling, a reload, a view or tab change, or a remount; the store is kept outside React and per tab. A seek never raises it.
- **Presenter cues.** The replay pauses at 01:20 for “I’ll take it” and at 01:40 for “Mark as cleaned”. Nothing is ever pressed for the presenter. After the API has saved a claim, “In progress · name” shows, then the replay continues by itself to 01:40. A cue survives a reload. Playing or seeking away ends it.
- **Completion.**
  - A saved completion moves the task to History at once, clears the illustrated dishes and reads **Completed · Staff confirmed**. This is the drawing only: the camera's table state (still dirty) and any footage are unchanged.
  - Replay shows the same, also after a rewind, and through the camera's own clear at 01:59.
  - The three figures are read from the shared session. **View manager summary** opens Manager in the same session. **Run again** starts a new clean session.
- **Shared illustration.** It moved from `ReplayView` into `TableStage` and `tableFocus`, so Staff and Replay share it. Two existing labels that overlapped at the top left are now stacked.
- **Smaller fixes.**
  - The Staff caption says “Mark as cleaned” closes the task in the MVP.
  - Session ids left the Staff task note and the Manager scope line; they remain in Details.
  - The run clock reports a `seekCount`, so playback and seeks can be told apart.

## Copies and patch

- Private copy (work): `/home/khaled/projects/RYM-8B2-20261220-082918-737b42`.
  - It holds all 491 source files of the 8B.1 worktree: tracked files with edits, plus new files. There were no deletions.
  - Credentials, databases, stack state, environments, recordings and generated output were excluded.
- Pristine snapshot (read-only, with SHA-256 list): `…-pristine` and `…-pristine.sha256`.
- Second clean copy (patch applied, all checks below run there): `…-verify`.
- Patch: `…-out/rym-8b2.patch`. It is repo-relative, includes the new files, and applies with `git apply` (no warnings).

## Checks (on the second clean copy)

| Check | Result |
| --- | --- |
| `tsc -b` | clean |
| oxlint | 0 errors, 17 warnings (all already present in 8B.1) |
| vitest | 140 passed, 13 skipped (real 5B.1 example files absent); 14 new in `stage8b2.test.ts` |
| Production build | passes |
| Mocked browser suite (private port 5213) | 13 passed |
| Backend ruff, format, mypy, unit + API (regression; no backend change) | clean; 1 374 passed, 2 skipped |
| Live Stage 6, default API | 25 passed |
| Live flag-off (5B.2 routes off; private API 8037 + preview 5207) | 12 passed (1 new: the demo explains that shared actions are off) |
| Live Stage 7, camera verification on | 11 passed |
| Live Stage 8B, camera verification on | 6 passed |
| Live Stage 8B.2, camera verification on | 4 passed, 4 skipped (MVP-only and reoccupation) |
| Live Stage 8B.1, default | 2 passed |
| Live Stage 8B.2, default | 6 passed, 2 skipped (verification-on and reoccupation) |
| Live Stage 8B.2, reoccupation (SYNTHETIC events in the disposable DB) | 3 passed, 5 skipped |

The live suites ran on a disposable stack from the second copy (UI 5206, API 8036, PostgreSQL 55496), removed afterwards. Stage 6's café test opens the old full café render, which this copy does not contain because recordings are excluded. Its UI therefore served the main checkout's render folders in place (`RYM_LOCAL_MEDIA_DIR`). Not run: the PostgreSQL integration suite and Otabek's producer tests, because the patch changes neither.

### Acceptance

| Requirement | Evidence |
| --- | --- |
| Alert 76 s, claim 80 s, completion 100 s give 4 s, 20 s, 24 s | `stage8b2.spec` full demo: UI figures and the session board (`alert_to_claim`, `assignment_to_completion`, `alert_to_completion` means 4 000 / 20 000 / 24 000); stored actions at exactly 80 000 and 100 000 ms |
| Two browsers | the second joins with the page link, sees the claim and completion, cannot claim (409 `already_claimed`) |
| Failed save, retry | the save is aborted: “Not confirmed”, the task stays open and the cue stays; “Retry same action” saves it |
| Start errors | unreachable API, refused session (503): message, Try again, no switch |
| Notification dedupe | one notification through polling, Replay ↔ Staff, Active/History tabs and reload; a seek never raises it; dismissed stays dismissed |
| Reload | cue, task state, way back and notification state survive |
| Second run | Run again gives a new session, a new notification and an open task; the first session keeps its completion |
| Rewind | Replay at 01:30 shows the dishes and In progress; at 01:50, Completed · Staff confirmed |
| Through 119 s | still completed; `completed` 1, `closed_by_camera` 0 |
| Return | back to Café · Recorded, Staff, 02:30, no demo or session parameters, `demo1` pointer restored |
| Reoccupation | guests back at 78 s (synthetic): Needs review, no claim cue, the API refuses a claim (`reoccupied`) |
| Both switches | flag-off: the demo explains and stays; camera verification on: “Marked cleaned · waiting for the camera”, dishes kept |
| Phone, reduced motion, keyboard | 390×844 without sideways scrolling; transitions and animation at about 0; View task focuses “I’ll take it” |

## Screenshots

In the second copy, under `visitors_monitoring/frontend/screenshots/stage8b2/`, and copied to `…-out/screenshots/`:
- `verify_stage8b2/01–14`: 1366×768, from the café to the way back.
- `verify_stage8b2/20–23`: 390×844.
- `verify_cv/30`: camera verification on.
- `verify_reoccupied/40`: reoccupation.

## Limitations

- The scripted presses (80 s, 100 s) are presenter cues, and employee names are unverified demo labels. No figure here is a measured staff performance.
- The notification sits at the top right below the demo bar in Staff and Replay on desktop (over the illustration), and at the bottom in Manager and on phones, with a matching spacer at the end of the page (Stage 8E). It never covers the header navigation or the way back, and every control can be scrolled clear of it.
- A reload resumes paused at the last playhead, not playing.
- The notification store is per browser tab. A second browser gets its own notification only if it plays across the alert.
- The demo needs the API's shared-session routes; with them off it explains and stops.
- With the synthetic reoccupation events, the scrubber labels “Alert” and “Review” (2 s apart) overlap. This is the existing milestone labelling.
