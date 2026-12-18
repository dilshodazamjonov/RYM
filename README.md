# Delever Vision

**A restaurant floor dashboard that shows staff which tables need attention and gives managers a record of visitor flow, seating and cleaning delays.**

> Hackathon MVP · Implementation plan. The demo uses recorded footage. Model accuracy and restaurant impact have yet to be measured.

[Training data and videos](sources.md) · [Team checklist](tasks.md) · [Model handoff](#model-handoff)

## Presentation layout

One synchronized player drives both panels. Switch between **Staff** and **Manager** on the left while the camera stays on the right.

| Left · Application · 40% | Right · Camera replay · 60% |
| --- | --- |
| **Staff** — Cleaning queue, table ID, zone, elapsed wait and actions | Table outlines, state labels and a countdown above each table awaiting a check |
| **Manager** — Entries, exits, cashier visits, heatmaps and shift totals | Anonymous tracks, movement trails, entrance line and cashier zone |

Use one playback bar with play, pause, restart, seek and **1× / 2× / 5× / 10×** speeds. Display video time, speed and a visible replay label. Staff can use the queue independently of the presentation view.

### Scene 1 · A table needs clearing

In this example, guests leave Table 4 with dishes on it at 00:05. The camera keeps the table in view. At **00:35**, a single request appears on the left. At **5×**, the 30-second wait takes six seconds on stage.

| Video time | Right panel | Left panel |
| --- | --- | --- |
| 00:00 | T04 occupied | No task |
| 00:05 | T04 empty, dishes visible | No task while the timer runs |
| 00:20 | 15 seconds remaining | Queue unchanged |
| 00:35 | T04 marked overdue | **T04 · Window · Check for clearing** appears with a tabletop crop |
| 00:50 | Clear surface confirmed | Request moves to history. Total wait 45 seconds, including 15 seconds after the alert. |

Staff can choose **Acknowledge**, **Still in use** or **Dismiss with reason**. Acknowledging a task leaves it open. A visually clear surface closes it after a stable observation. A returning guest sends an open check to review. The camera cannot confirm sanitation or whether a guest has finished eating.

### Scene 2 · Follow a visitor

Switch the left panel to Manager. Follow one anonymous track from entry to exit. The dashboard updates the entrance count, time spent in view, cashier-zone visits and movement heatmap. Show a second visitor who exits without reaching the cashier.

Use **No cashier visit observed** for a complete track that bypasses the counter. A cashier visit cannot establish a purchase. Exclude broken tracks from visit-duration and cashier-visit rates. Keep track IDs local to one camera and replay.

## Table decisions

```mermaid
flowchart TD
    A["Observe table"] --> B{"Table state"}
    B -->|Occupied| C["Time seat use"]
    B -->|Unknown| D["Pause and recheck"]
    B -->|Empty and dirty| E["Time visible delay"]
    B -->|Empty and clear| F["Count seating choices"]
    E -->|30 seconds| G["Open one staff check"]
    G -->|Clear confirmed| H["Log resolution"]
    G -->|Guests return| I["Review check"]
    F -->|Repeatedly passed over| J["Location review"]
```

- **Dirty table** — Start the timer after a confirmed vacancy with visible leftovers. Cancel a pending check if guests return or the table clears. Pause during brief occlusion. A prolonged gap requires a fresh observation before acting. Suppress duplicate requests.
- **Clean table** — Count an opportunity only when a group chooses among available tables of equal capacity. Exclude closed, reserved, obscured and dirty tables. If five consecutive eligible groups choose alternatives, flag the location once per shift for manager review. Quiet periods add no opportunities.
- **Unknown** — Low confidence, an obstructed view or an unmatched table produces no automatic clearance. Track missing coverage separately.

The 30-second alert and five-choice rule are adjustable demonstration settings. Neither establishes a service standard or proves a table is poorly located.

## Architecture

```mermaid
flowchart TD
    A["Otabek · Colab L4"] -->|Trained model| B["Table detector"]
    C["MP4 and video timestamps"] --> B
    C --> D["Person detector and ByteTrack"]
    B --> E["Table events"]
    D --> F["Visitor events"]
    E --> G["FastAPI and SQLite"]
    F --> G
    G --> H["Staff queue"]
    G --> I["Manager analytics"]
    G --> J["Synchronized replay"]
```

**Otabek** trains the table detector on the L4, validates unseen footage and supplies the table rules and configuration. **Dilshod** owns visitor tracking, model integration, the backend service, the Claude-assisted frontend and deployment. The demo runs on the RTX 4060 without a live Colab connection.

| Component | Planned implementation |
| --- | --- |
| Video | OpenCV decodes footage. Camera-specific JSON defines tables, capacities, entrance lines and cashier zones. |
| Visitor tracking | A pretrained YOLO person detector and ByteTrack produce anonymous trajectories. Count directional crossings and accumulate time at each track’s bottom-center point. |
| Table monitoring | A fine-tuned YOLO detector predicts three table classes. Match detections to fixed table IDs and smooth them across frames. Recalibrate moved tables. |
| Backend | FastAPI loads the model once. SQLite stores events, checks, staff responses and resolutions. |
| Frontend | Staff queue, manager dashboard and split-screen demo share the same event history. |

### Model handoff

Otabek trains on [Clean Table v4 and approved local footage](sources.md#labeled-images). Deliver one versioned folder to Dilshod.

| Deliverable | Required contents |
| --- | --- |
| `best.pt` and `data.yaml` | Trusted trained checkpoint and exact class-index mapping for `occupied`, `unoccupied_clean` and `unoccupied_dirty` |
| `inference.json` | Model version, input size, confidence and IoU thresholds, preprocessing and tested package versions |
| `predict.py` and `requirements.txt` | Minimal example that loads the checkpoint, runs a frame and returns boxes, confidence scores and class names, plus pinned dependencies |
| `tables.json` | Camera ID, source resolution, table polygons, IDs, zones and seat capacities for the demo clip |
| `sample.mp4` and `expected.jsonl` | Approved short clip and expected timestamped state changes for integration testing |
| `metrics.json` | Held-out class counts, precision, recall, timing error and unknown coverage |

Dilshod first runs the sample on the 4060 and compares table IDs, states and timestamps with Otabek’s reference. Then wrap the tested prediction function in the backend service. The backend maps the three classes to `occupied`, `clear` and `dirty`, with `unknown` for unreliable observations. Keep inference separate from the player.

### Proposed service interface

| Endpoint | Purpose |
| --- | --- |
| `GET /health` | Report model version, loaded classes and inference device |
| `POST /runs` | Start analysis of an approved clip and layout. Return a run ID. |
| `GET /runs/{id}/events` | Return ordered detections, table transitions, visitor events and incidents for replay |
| `POST /incidents/{id}/actions` | Record a staff decision against the existing incident |

Use video milliseconds for all durations. Example events from one recording:

```jsonl
{"run_id":"demo1","event_id":"t1","ts_ms":5000,"camera_id":"hall","type":"table_state","table_id":"T04","state":"dirty"}
{"run_id":"demo1","event_id":"t2","ts_ms":35000,"camera_id":"hall","type":"cleaning_opened","table_id":"T04","incident_id":"C04"}
{"run_id":"demo1","event_id":"t3","ts_ms":50000,"camera_id":"hall","type":"cleaning_resolved","table_id":"T04","incident_id":"C04"}
```

For reliable accelerated playback, process the clip once with the actual models and cache the resulting timestamped events and overlays. Scrubbing rebuilds the screen at the selected timestamp. Deduplicate by run and event ID. Replaying the clip must never resend external notifications.

## Manager report

- **Visitors** — Entries, exits, peak traffic, duration of complete tracks and cashier-visit share.
- **Tables** — Average complete seating duration, turnover count and occupied minutes divided by observable open minutes. Keep the seating map separate from visitor movement density.
- **Operations** — Open checks, time from vacancy to visible clearing, staff corrections and repeated location flags with their opportunity counts.

## Demo acceptance checklist

- [ ] Compare entry and exit counts with a hand tally. Include a turn-back, a group and a lost track.
- [ ] Verify that a 30-second dirty interval triggers one check at the same video timestamp at 1× and 5×. Test early clearing, occlusion and a guest returning.
- [ ] Confirm that five qualifying choices produce one location flag. Five empty minutes produce none.
- [ ] Compare the L4 and 4060 runs on the same clip. Report misses, false checks, unknown time and processing speed.
- [ ] Test pause, rewind and restart without duplicate incidents. Rehearse offline with the cached replay.

**Later scope** — Telegram delivery, live camera feeds, purchase matching, kitchen timing, packing verification and customer feedback. The MVP needs no live Delever API access.
