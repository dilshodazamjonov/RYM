RYM — Hackathon checklist
19 December 2026 · Stage 5B.2 backend verified · Stage 6 integration pending

Demo goal — Show a staff member one table that needs clearing, then show a manager how long the incident stayed open. Use the separate G421 café recording to demonstrate monitored-door traffic. Explain which measurements come from a sample and which come from camera analysis.

Next move — Give Stage 6 to the frontend session that owns the demo script. Connect the two Staff buttons to a shared replay, import the selected G421 main recording and give the Manager a useful opening screen. Keep the previous working demo available until browser checks pass.
Workstream	Status	Evidence and remaining work
Stage 3.5 · Video and detection	Verified on CPU	Three MEVA recordings decoded. G421 has separate calibration and main recordings.
Stage 4A and 4A.1 · Tracking	Experiments complete	Full-frame YOLO11n and ByteTrack work. Stage 4C selected BoT-SORT without Re-ID or camera motion compensation. The doorway crop made tracking worse.
Stage 4B and 4B.1 · Events	Calibration only	ByteTrack with R recovered 6 of 9 labelled right-door crossings with no false positives on the development clip. Baseline recovered 2 of 9 and added one false exit.
Stage 4C · Combined evaluation	Complete · limited evidence	Pipeline D matched both entries and 5 of 8 queue-to-counter transitions on the five-minute main clip. Exits and queue size remain unreliable.
Stage 5A · Frontend	Built and tested separately	43 unit and 13 browser tests passed. API responses were mocked. Video mode used a test pattern.
Stage 5B.1 · Backend	Verified separately	1,162 unit/API and 27 PostgreSQL tests passed. All 11 live HTTP replay checks passed. The test API was stopped.
Stage 5A.2 · Browser integration	Passed on the existing runs	Vite → FastAPI → PostgreSQL 18. All 9 live, 12 mocked browser and 57 unit tests passed. G421 is the calibration baseline.
Stage 5B.2 · Backend additions	Backend passed	1,268 unit/API and 40 PostgreSQL tests passed. Both imported G421 exports cover calibration. Staff actions passed backend checks with separate clients.
Stage 6 · RYM integration	Open	Wire Staff to shared sessions, import the selected D main export, verify the matching footage and adapt Manager to each source.
Otabek · Table pipeline	Sample received	Contract events and camera inventory are available. Matching table footage and full model validation remain unverified.
Final demo and submission	Open	Rehearse on the presentation laptop and retain an offline backup. Verify submission links.
Checked items reflect the team’s reported tests and handoffs. An open item needs implementation or verification. Test counts come from separate runs and should not be added together.
1. Dilshod — Application and visitor monitoring
Completed foundations
- [x] Adopt millisecond JSONL event contracts and PostgreSQL 18 storage. Verify duplicate-safe imports for the table sample and G421 event export.
- [x] Decode recorded video, inspect timing and extract stills. Use MEVA G421 for café analytics and keep G420 diagnostic-only. See [sources.md](sources.md) for dataset notes.
- [x] Define entrance, counter, queue, coffee, seating and lounge geometry. Monitor the right glass door only.
- [x] Implement YOLO11n detection, anonymous tracking, crossing checks, zone stays, queue samples and spatial observations. Preserve unknown and incomplete trajectories.
- [x] Compare calibration results with manual labels. R recovered 4 of 6 entries and 2 of 3 exits. The reference contains 3 queue-to-counter transitions and zero observable complete door-to-door journeys. ByteTrack with R recovered none of those 3 transitions. The later BoT-SORT run with R recovered 2.
- [x] Build Staff, Manager and the 40/60 Replay view with one clock, keyboard controls, local actions and clear source labels. Keep Sample shift, Contract sample and Backend API distinct.
- [x] Verify backend overview, tables, incidents, visitors and timeseries over HTTP. Import the hall inventory with the table sample. Confirm backward seeking in the API.
Stage 5A.2 · Live API replay verified on the demo laptop
- [x] Connect Vite on 5173 to FastAPI on 8000 and isolated PostgreSQL 18 on 55442. Compare the screen with HTTP responses at the same playhead. The API reads stored events. The footage is recorded.
- [x] Verify T04, T02, occupancy and duration diagnostics. At the end of the hall sample, occupancy was 69.23% for T01, 24.79% for T04 and 0% for T02. T02 excludes eight seconds of unknown state.
- [x] Check playback at 1× and 5×, pause, restart, backward and rapid seeks, role and run switches, empty G420, offline error and retry. No duplicate tasks or silent sample fallback.
- [x] Verify the G421 calibration baseline ve3_g421_cal_final_full at 60 s, 180 s and the last event at 265.7 s. Its final 2 entry events, 1 exit event and 12 counter interactions across 10 tracker identities match the stored output. The exit was later judged false. The last event time is not verified clip duration.
- [x] Test manually attached G421 calibration footage with a browser-compatible copy. Reject an unsupported codec and a resolution mismatch. The hall sample still uses an illustration.
- [x] Pass the production build and strict typing. Four pre-existing warnings remain in generated shadcn files. The team saved 12 screenshots at 1366×768, 1920×1080 and 390×844 under frontend/screenshots/5a2/.
Fallback rehearsal on the 5A.2 demo laptop
1. Open hall replay. Explain that the drawing illustrates Otabek’s sample events. Pause at the open alert. “I’ll take it” affects this browser only until the new backend is connected.
2. Keep T04 at 90 seconds ready as a shortcut. Show the 14-second timer, then resume Replay through resolution. Use the timestamps below to explain the delay.
3. Open the G421 calibration manager for API verification only. Show Stage 4C main footage and its evaluation separately until the matching run is integrated. Prepare the video before presenting.
Stack recovery — In /home/khaled/projects/RYM/visitors_monitoring/frontend, check scripts/demo-stack.sh status. If needed, start the demo services with scripts/demo-stack.sh up and start Vite with npm run dev if it is stopped. The demo database is in memory. The down command resets it. Keep a reproducible import for any new run and an offline fallback.
Acceptance checks for the hall contract sample
Replay time	Expected screen
00:31	T04 becomes dirty. No alert yet.
01:00 to just before 01:08	T02 is unknown and excluded from observed occupancy time. At 01:08 it is clear.
01:15.999 → 01:16	T04 goes from no incident to exactly one open incident.
01:30	The alert has been open for 14 seconds.
01:58.999 → 01:59	T04 goes from open to resolved once. Apply both events at 119,000 ms.
Rewind to 01:30	Restore one open incident with 14 seconds elapsed.
Timing — The contract sample shows 45 seconds from dirty to alert, 43 seconds from alert to resolution and 88 seconds from dirty to resolution. Hands-on cleaning time is unknown. Keep the separate illustrated scenario at 5, 35 and 50 seconds.
Stage 5B.2 · Backend verification complete
- [x] Verify claims and “Still in use” directly against the backend. All 22 live checks, 3 restart checks and 5 browser-context API checks passed. Six competing claims produced one winner. Five retries stored one action. The existing UI buttons still act locally.
- [x] Verify replay sessions. Reload restores actions, rewinding hides later actions, fresh sessions start clean and ordinary analytics remain separate. Polling 22 times created no actions. Actors are unverified and access is local only.
- [x] Check migration 0002 on a populated 5B.1 database. The previous event hash stayed unchanged. All 19 frozen 5B.1 example responses matched. The new routes require DELEVER_VISITORS_ENABLE_STAGE_5B2=true.
- [x] Reproduce T04 timing and T02 unknown time. Preserve the producer’s 60 s and 98 s durations with diagnostics. Use event timestamps for measured intervals and elapsed_since_open_ms for the alert timer.
- [x] Decode the tested G421 recording and verify its 300,033 ms duration and zero offset. Verify media identity and timing separately for the selected D main recording. The hall sample has no clip and ends at the latest event.
- [x] Import both calibration exports with sessions, zone stays, queues and spatial data. Reimport added zero rows. The original produced 2 entries and 1 exit, R produced 4 entries and 2 exits. Both had zero completed journeys. Journey durations and rates remain unavailable.
- [x] Reconcile the heatmap and queue outputs. The backend excludes eight bins ending after the recording, averages queue length from one-second samples and excludes a wait already underway at frame zero. The backend does not store raw crossing and association logs.
- [ ] Confirm with Otabek whether both producer durations share an earlier start, such as the moment guests left. Keep this separate from browser integration.
Stage 4C · Frozen evaluation complete
- [x] Compare all four combinations on calibration. B and D each recovered 6 of 9 door crossings with zero false crossings. D recovered 2 of 3 queue-to-counter transitions. B recovered none.
- [x] Select D before scoring the main recording. Freeze full-frame YOLO11n, BoT-SORT without Re-ID or camera motion compensation, and event profile R. Keep this choice for the demo.
- [x] Label the main recording from raw video, then score the frozen selection. Stage 3.5 had already run detection on part of the clip. Describe this as a separate evaluation recording. Further tuning needs new evaluation footage.
- [x] Generate the annotated full video, side-by-side comparison, 58-second clip, heatmap, timeline and diagnostic charts. The team reported 1,194 unit/API, 38 vision and 27 PostgreSQL tests passing. See docs/stage_4c_verification.md in the local project.
What the five-minute main recording supports
Event	Baseline A	Selected D
Right-door entries	2 of 2 correct, plus 2 false	2 of 2 correct, no false entries
Right-door exits	0 of 1 correct, no false exits	0 of 1 correct, plus 1 false exit
Queue-to-counter transitions	3 of 8 correct	5 of 8 correct, no false transitions reported
The single detected exit was a different event from the real exit. Matching totals alone would hide both errors. Queue length peaked at one when about three people were visible. Keep exit counts and queue length in diagnostics. Waiting time, total visitors, completed-visit duration, conversion and purchases remain unsupported. CPU processing took roughly seven minutes for five minutes of footage. Present a recorded replay.
Stage 6 · RYM browser integration and presentation
- [ ] Preserve the demo. Keep a tested fallback build and the 5A.2 services intact. Prepare an isolated local Stage 6 database, upgrade to head, verify migration 0002, enable the new routes and reimport the hall events and inventory. Ensure a clean start works twice.
- [ ] Shared tasks. Use one replay session in two independent browsers with different demo actors. Test claim and review separately. Check one winner on concurrent claims, retry safety, reload, rewind and a fresh session. Keep the incident open until the recorded resolution.
- [ ] Timing. Claim T04 at 80 s. At 90 s both clients should show the assignment and 14 s since alert. Rewind to 79 s for an open, unassigned task. Resolve once at 119 s and verify the 43 s and 88 s intervals. Keep T02 unknown for eight seconds.
- [ ] Main run. Locate the frozen Stage 4C pipeline D main export by its metadata. Import it twice, compare counts, direction and timestamps with the export and verify zero duplicate inserts. Keep the false exit in raw results and human labels separate. Never substitute a calibration export.
- [ ] Brand and navigation. Use just RYM in the wordmark and product title. Replace the old logo and favicon. Keep Staff, Manager and Replay. Put technical details, raw IDs and diagnostic messages in a details panel. Keep one visible source label and surface actionable errors.
- [ ] Manager. Open standalone Manager on a clearly labelled full-recording summary. Show relevant metrics for each recording. During replay or with an explicit time, respect the playhead, including zero. Compare G421 movement to the time-weighted heatmap API and keep hall occupancy separate. Keep unsupported estimates out of headline cards.
- [ ] Replay. Save an illustrated hall shortcut just before the alert and a Staff shortcut at 90 s. Keep the ordinary start at zero available. Use an honest waiting state before the first observation. Preserve the synchronized 40/60 layout and keyboard controls.
- [ ] Media identity. Check the actual D main run against its manifest and full_main_D_selected.mp4. Verify both entries, rewind and wrong-clip rejection, including calibration footage from the same camera. Keep hall events separate. For the optional 172–230 s clip, verify that 10 s maps to 182 s in the full recording.
- [ ] Presentation. Check overlays and labels against the report. The 5 of 8 result covers the whole five-minute evaluation. Keep exits, queue size and tracking diagnostics out of business totals. Confirm the demo works without loading any external assets.
- [ ] Sign-off. Re-run existing tests and add browser checks on the enabled stack. Verify disabled-mode behavior. Save new captures at 1366×768, 1920×1080 and 390×844. Record tested launch, status and recovery commands plus click-ready URLs for rehearsal.
2. Otabek — Occupancy, cleaning and location analysis
Build first
- [ ] Record consenting volunteers at two to four fixed tables. Reserve a separate clip for evaluation before tuning.
- [ ] Inspect Clean Table v4. Test a baseline on local footage before fine-tuning. Use Restaurant FOH V1 if additional examples are needed.
- [x] Share the sample table events and hall camera inventory with IDs, zones and seat counts. The backend imported 11 events. Reimport created no duplicates.
- [ ] Confirm table polygons, IDs and seat capacities for the matching clip, then deliver the approved footage and time offset.
- [ ] Detect occupied, visibly clear, visibly uncleared and unknown tables. Smooth predictions across frames and pause decisions during occlusion.
- [ ] Emit state changes using video timestamps. Handle a brief absence, a passing waiter and a camera interruption without falsely closing a visit or cleaning incident.
Decide what an empty table means
```mermaid
flowchart TD
    A["Observe table"] --> B{"Occupied?"}
    B -->|Yes| C["Track occupied time"]
    B -->|Unclear| U["Pause and recheck"]
    B -->|No| D{"Visibly dirty?"}
    D -->|Yes| E["Track clearing delay"]
    E -->|Overdue| F["Open cleaning incident"]
    D -->|Unclear| U
    D -->|No| G["Track available time"]
    G -->|Repeatedly passed over| H["Flag potential location issue"]
```
- [ ] Calculate occupied minutes, average complete visit duration, turnover count and available idle time per table. Exclude unknown intervals from observed time.
- [ ] Produce a seating heatmap from occupied minutes divided by observable open minutes. Compare similar tables and report uncleared time separately.
- [ ] For a clean and empty table, count a seating opportunity when guests choose between at least two available tables of the same capacity. Record one opportunity per eligible table and one selection for the chosen table.
- [ ] For location review, flag a table passed over in all five of its last five opportunities. Emit one flag per table per shift. Exclude dirty, reserved, closed and obscured tables. Quiet periods add no opportunities.
- [ ] Include the table ID, zone, selections and opportunities. Example wording for the manager is “T04 by the entrance stayed available while five groups chose similar tables. Check drafts, noise and access.” The cause remains unconfirmed.
- [ ] For a dirty empty table, open one cleaning incident after a configurable delay. Attach a tabletop crop and close the incident after sustained visible clearing. Flag reoccupation before clearing for review.
Verify and hand off
- [ ] Test both branches. Five eligible groups choosing other tables should flag T04 once. Five minutes in an empty room should trigger nothing. A dirty table should only follow the cleaning path.
- [ ] Hand-label the reserved clip. Report occupancy accuracy, timing error, missed incidents, false alerts, unknown time and processing speed.
- [ ] Deliver model weights, camera configuration, replay command, example events and an annotated backup clip to Dilshod.
- [ ] Rehearse a dirty-to-clear transition with Dilshod. Confirm exactly one incident opens and closes with the correct duration.
3. Joint rehearsal and submission
- [ ] Replay one verified table transition and one visitor event from their respective sources. Check the values against raw events and confirm that replaying or reimporting creates no duplicates.
- [ ] Demonstrate the staff alert, timer and resolution. Switch to Manager and explain what a supervisor can act on. Show the G421 door example separately.
- [ ] Rehearse a 60-second pitch. Explain the operational problem, the staff action and the measured outcome. Identify the sample data and calibration limitations. Avoid claims of sales recovery, cleaning time saved or deployment accuracy without evidence.
- [ ] Verify the demo on the presentation laptop. Keep an offline replay, screenshots and a short annotated video. GPU benchmarking is optional for the recorded demo.
- [ ] Verify the accessible product link, repository link, pitch deck and submission requirements. Review and save the intended code changes before submitting. Exclude secrets, raw recordings and model weights from public material unless cleared for distribution.
4. Integration agreement
The examples below illustrate the shared format. Use the checked-in event contracts, analytics documentation and actual sample files for validation. Use one JSON object per line. Dilshod owns the reader and Otabek owns the table event producer. Both use milliseconds from the start of the recording. Keep the same run and event IDs when importing the same replay twice.
{"run_id":"example_shift","event_id":"v1","ts_ms":12000,"camera_id":"door","type":"entered","track_id":"P03"}
{"run_id":"example_shift","event_id":"t1","ts_ms":45000,"camera_id":"hall","type":"table_state","table_id":"T04","state":"dirty"}
{"run_id":"example_shift","event_id":"t2","ts_ms":900000,"camera_id":"hall","type":"potential_location_issue","table_id":"T07","zone":"window","selections":0,"opportunities":5}
Visitor events use entered, cashier_visited and exited. Table states use occupied, clear, dirty and unknown. Cleaning events use cleaning_opened, cleaning_resolved or review_needed with the same incident_id and table_id.

If time runs short — Prioritize a working cleaning replay and a separate visitor example. Keep the location review in the plan and demonstrate it only after verification. Defer Telegram, cosmetic changes, GPU comparisons, packing, kitchen timing and sentiment analysis.