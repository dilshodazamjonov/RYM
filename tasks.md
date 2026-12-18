# Delever Vision — Hackathon tasks

**Demo goal** — Replay restaurant footage, follow a visitor through the room, flag an uncleared table and show the manager when it was cleared.

| Owner | Deliverable |
| --- | --- |
| Dilshod | Visitor tracking, backend, analytics, **frontend with Claude**, manager reports and deployment |
| Otabek | Table detection, occupancy, cleanliness, seating analysis, model evaluation and demo footage |

**First checkpoint** — Within the first hour, exchange sample events. Then connect one real visitor event and one real table transition to the dashboard before polishing either model.

## 1. Dilshod — Visitor monitoring and application

### Build first

- [ ] Define the event format below, share a sample file with Otabek and create a SQLite event store. Ignore duplicate event IDs.
- [ ] Load an MP4 with OpenCV. Mark the entrance line, cashier area and public floor area in a camera configuration file.
- [ ] Track people with YOLO and ByteTrack. Count directional line crossings once per crossing, including tests for people lingering near the door.
- [ ] Record each anonymous track’s path, entry, cashier visit and exit. Use one continuous camera view. Mark broken or incomplete tracks as unknown.
- [ ] Calculate entries, exits, visit duration and the share of complete tracks that visited the cashier. Label the rest “No cashier visit observed.” A cashier visit cannot confirm a purchase.
- [ ] Generate a movement heatmap using time spent in each floor region. Keep it separate from Otabek’s table utilization map.

### Backend and frontend with Claude

- [ ] Build event ingestion and dashboard queries for visitors, table states, incidents and shift totals. Test with sample events while Otabek trains.
- [ ] Use Claude to implement the frontend. Own its integration, testing and final design.
- [ ] Show video playback, visitor counts, both heatmaps, table status and elapsed time on one dashboard.
- [ ] Connect Otabek’s cleaning events to an incident list. Show the table ID, evidence, waiting time and resolution. Update the same incident when cleared.
- [ ] Generate a shift summary with peak traffic, average occupied time, clearing delays and unresolved incidents. Add Telegram delivery if time permits.

### Verify and ship

- [ ] Compare entry and exit totals with a manual count. Test a group entering together, a turn-back and a lost track.
- [ ] Replay both pipelines end to end. Confirm totals match the logs and replaying a run does not duplicate events.
- [ ] Prepare the accessible product link, repository link and pitch deck. Test the demo on the RTX 4060 and keep a local replay ready.

## 2. Otabek — Table monitoring and model quality

### Build first

- [ ] Record consenting volunteers at two to four fixed tables. Reserve a separate clip for evaluation before tuning.
- [ ] Inspect [Clean Table v4](https://universe.roboflow.com/rohith-vr9nb/clean-table/dataset/4). Test a baseline on local footage before fine-tuning. Use [Restaurant FOH V1](https://universe.roboflow.com/fyp-0xnal/restaurant-foh-v1-knsgk) if additional examples are needed.
- [ ] Define stable table IDs, zones and seat capacities. Send Dilshod the layout and sample state changes immediately.
- [ ] Detect occupied, visibly clear, visibly uncleared and unknown tables. Smooth predictions across frames and pause decisions during occlusion.
- [ ] Emit state changes using video timestamps. Handle a brief absence, a passing waiter and a camera interruption without falsely closing a visit or cleaning incident.

### Table analytics and cleaning

- [ ] Calculate occupied minutes, average complete visit duration, turnover count and available idle time per table. Exclude unknown intervals from observed time.
- [ ] Produce a seating heatmap from occupied minutes divided by observable open minutes. Compare similar tables and report uncleared time separately.
- [ ] Flag consistently underused tables for inspection only when enough comparable observations exist. Leave the cause open.
- [ ] Open one cleaning incident after a configurable delay. Attach a tabletop crop and close the incident after sustained visible clearing. Flag reoccupation before clearing for review.

### Verify and hand off

- [ ] Hand-label the reserved clip. Report occupancy accuracy, timing error, missed incidents, false alerts, unknown time and processing speed.
- [ ] Deliver model weights, camera configuration, replay command, example events and an annotated backup clip to Dilshod.
- [ ] Rehearse a dirty-to-clear transition with Dilshod. Confirm exactly one incident opens and closes with the correct duration.

---

**Integration agreement**

Use one JSON object per line. Dilshod owns the reader and Otabek owns the table event producer. Both use milliseconds from the start of the recording. Keep the same run and event IDs when importing the same replay twice.

```json
{"run_id":"demo1","event_id":"v1","ts_ms":12000,"camera_id":"door","type":"entered","track_id":"P03"}
{"run_id":"demo1","event_id":"t1","ts_ms":45000,"camera_id":"hall","type":"table_state","table_id":"T04","state":"dirty"}
```

Visitor events use `entered`, `cashier_visited` and `exited`. Table states use `occupied`, `clear`, `dirty` and `unknown`. Cleaning events use `cleaning_opened`, `cleaning_resolved` or `review_needed` with the same `incident_id` and `table_id`.

**If time runs short** — Preserve the visitor count, table transitions, cleaning alert and working dashboard. Cut Telegram, advanced seating comparisons and visual polish first. Packing, kitchen timing and customer sentiment stay outside this build.
