# Delever Vision

**Intelligent restaurant monitoring and operational analytics.**

## Project overview

Delever Vision converts camera footage and restaurant operational data into business metrics, actionable incidents and automated management reports, so managers of one or many branches can monitor operations without watching CCTV.

> **Status:** hackathon design. Nothing is implemented or measured yet. **MVP** marks the 48-hour build and **Future** the roadmap.

## Business problem

Delever's challenge is *"AI vision in restaurants — Cameras that understand what happens inside a restaurant: order packing, cleanliness, people flow, customer reactions."* Delever's CEO confirmed seven problems without ranking them: visitor counts and customers leaving without purchase, table occupancy duration, underused seating, dish preparation speed, packing accuracy and assembly time, dirty tables and restrooms with cleaning notifications, and customer satisfaction. Each maps to one area below.

## Core capabilities

| Area | Capability | Scope |
| --- | --- | --- |
| Visitor flow | Directional counting, occupancy, peak periods; walkouts from visits matched to orders | MVP; walkouts Future |
| Table occupancy | State, dining duration, occupancy %, turnover | MVP |
| Spatial utilization | Occupancy heatmaps; underused tables and zones | MVP |
| Cleanliness | Dirty tables, cleaning delays, incidents; restrooms without cameras | MVP; restrooms Future |
| Kitchen performance | Preparation time against expected, delays, bottlenecks | Future |
| Packing verification | Expected versus detected packaging; assembly time | Future |
| Customer satisfaction | Dissatisfaction rate from explicit reviews, linked to delays | Future |

## Hackathon MVP

Five connected capabilities share one vision pipeline:

1. **Visitor counting:** pretrained person detection, ByteTrack and a directional entrance line.
2. **Table occupancy:** state, dining duration and turnover per table.
3. **Spatial heatmaps:** historical table occupancy on a floor plan.
4. **Dirty tables:** detection, cleaning delays and incidents.
5. **Management layer:** dashboard, reports and Telegram notifications.

The minimum reliable demo processes recorded footage end to end, producing a Telegram alert and a daily report. **Stretch:** live webcam input and separating customers from staff.

## System architecture

```mermaid
flowchart LR
    subgraph inputs["Inputs"]
        CAM["MP4 files, webcam,<br/>RTSP cameras"]
        CFG["Branch config: table regions,<br/>entrance line, thresholds"]
        SIM["Simulated orders<br/>and reviews"]
        FUT["Delever KDS, CRM,<br/>QR orders (future)"]
    end
    subgraph worker["CV worker, one per camera"]
        ING["OpenCV ingestion<br/>video timestamps"] --> PER["YOLO11 person model<br/>and ByteTrack"]
        ING --> TAB["YOLO11 table-state model"]
        PER --> EVT["Line crossing, region<br/>matching, smoothing"]
        TAB --> EVT
    end
    subgraph backend["Backend"]
        API["FastAPI"] --> DB[("SQLite")]
        DB --> KPI["Sessions and KPIs<br/>Pandas"]
        DB --> INC["Incident rules"]
    end
    CAM --> ING
    CFG --> EVT
    CFG --> INC
    EVT -->|"JSON events and snapshots"| API
    SIM --> API
    FUT -.-> API
    KPI --> DASH["Streamlit dashboard"]
    KPI --> REP["Scheduled reports"]
    INC --> DASH
    INC --> TG["Telegram bot"]
    REP --> TG
```

Each camera's worker sends only events and snapshots to the backend, and raw video stays local.

## Computer vision pipeline

OpenCV samples each stream at a fixed rate and stamps observations with video time, so recordings replay faithfully. A COCO-pretrained YOLO11n detects people, and ByteTrack (`tracker="bytetrack.yaml"`, `persist=True`) keeps their IDs. Each track crossing the entrance line counts once, as an entry or an exit by direction. A fine-tuned YOLO11n or YOLO11s labels tables `occupied`, `unoccupied_clean` or `unoccupied_dirty`. Detections are matched to predefined table regions by overlap, so table IDs come from configuration rather than the tracker.

| Situation | Handling |
| --- | --- |
| Noisy frames | k of n agreeing frames, for example 8 of 10 |
| Temporary absence | A grace period before `occupied` ends |
| Occlusion, low confidence, camera drop | `unknown`; timers pause, time logged |
| Duplicate alerts | One open incident per table and type |
| Moved furniture | Sustained low region overlap triggers reconfiguration, not a state change |

```mermaid
stateDiagram-v2
    [*] --> unknown
    unknown --> occupied: reliable view, guests seated
    unknown --> unoccupied_clean: reliable view, table clear
    unknown --> unoccupied_dirty: reliable view, items left
    unoccupied_clean --> occupied: seated in k of n frames
    occupied --> unoccupied_dirty: vacant past grace period, items left
    occupied --> unoccupied_clean: vacant past grace period, table clear
    unoccupied_dirty --> unoccupied_clean: clear in k of n frames, cleaning recorded
    unoccupied_dirty --> occupied: seated before cleaning, flagged
    occupied --> unknown: occlusion or camera drop
    unoccupied_clean --> unknown: occlusion or camera drop
    unoccupied_dirty --> unknown: occlusion or camera drop
```

The CV worker sends events in this form to the analytics backend:

```json
{
  "event_id": "b01-cam02-000481",
  "event_type": "table_state_changed",
  "branch_id": "b01",
  "camera_id": "cam02",
  "table_id": "T04",
  "video_ts_s": 4930.5,
  "wall_ts": "2026-12-19T13:42:10+05:00",
  "previous_state": "occupied",
  "state": "unoccupied_dirty",
  "votes": { "agreeing": 9, "window": 10 },
  "mean_confidence": 0.81,
  "data_origin": "recorded",
  "snapshot": "b01/cam02/T04_134210.jpg",
  "model": "table-state-yolo11s-v1"
}
```

## Event processing and operational metrics

The backend rebuilds table sessions from state changes and checks incident rules on every event and on a timer. A dirty-table incident opens when `unoccupied_dirty` exceeds a configurable threshold. Its severity rises with overdue time and peak hours, and it re-alerts only on escalation. It resolves when the table becomes clean or a manager closes it.

| KPI | Formula |
| --- | --- |
| Visitors present | Entries − exits since opening |
| Dining duration | Session end − start, excluding sessions with long `unknown` gaps |
| Occupancy % | `occupied` time ÷ observed (non-`unknown`) time |
| Turnover rate | Completed sessions ÷ tables ÷ opening hours |
| Cleaning delay | Time from `unoccupied_dirty` to `unoccupied_clean` |
| Peak period | Hours above the 80th percentile of entries |
| Recurring problem | Same table and incident type ≥ 3 times in 7 days |
| Unknown share | `unknown` time ÷ monitored time |

```mermaid
flowchart LR
    E["CV events"] --> S[("Event store")]
    S --> M["Sessions and KPIs"]
    S --> R{"Threshold<br/>exceeded?"}
    R -->|"new problem"| I["Open incident<br/>with snapshot"]
    R -->|"already open"| U["Update duration<br/>and severity"]
    I --> T["Telegram alert"]
    U -->|"if escalated"| T
    T --> X{"Table clean or<br/>manager closes"}
    X --> C["Resolved,<br/>delay recorded"]
    M --> D["Dashboard"]
    M --> P["Shift and daily reports"]
    C --> P
    P --> T
```

```text
DAILY REPORT · Branch 1 · 19 Dec 2026 · ILLUSTRATIVE VALUES, NOT MEASURED
Entries 412 · Peak 13:00-14:00 · Avg dining 38 min · Occupancy 61% · Unknown time 3%
Median cleaning delay 7 min (threshold 5 min) · 4 dirty-table incidents, 1 unresolved
Recurring: T04 left dirty over 5 min at lunch peak, 5th time this week
Underused: T11-T12 occupied 9% of observed time vs 58% room average
Actions: add one staff member to T01-T06 from 13:00 to 14:30;
         check T11-T12 for glare or draught before changing the layout
```

## Datasets and data sources

| Dataset | Size | Relevant classes | Intended use | Limitations |
| --- | --- | --- | --- | --- |
| [Clean Table Detection](https://universe.roboflow.com/rohith-vr9nb/clean-table/dataset/4) (primary) | 857 images: 613 train, 182 valid, 62 test | occupied, unoccupied_clean, unoccupied_dirty | Table-state model; YOLO11 export | Small; viewpoints may differ; CC BY 4.0 |
| [AI Smart Restaurant Surveillance](https://universe.roboflow.com/wassimas-workspace/ai-smart-restaurant-surveillance-veh3i-44wnt) | 2,996 images, 12 classes | customer, staff, waiter, table_dirty, table_occupied, table_unoccupied, takeaway_bag and more | Customers versus staff | Different label names; CC BY 4.0 |
| [Restaurant Front of House V1](https://universe.roboflow.com/fyp-0xnal/restaurant-foh-v1-knsgk) | 1,945 images, 8 classes | occupied, customer, queue, hand_raised, unoccupied_clean, unoccupied_dirty | Extra table and queue data | Consistency unchecked; CC BY 4.0 |
| [MICC People Counting](https://www.micc.unifi.it/vim/datasets/micc-people-counting) | RGB-D sequences: FLOW 1,260, QUEUE 918, GROUPS 1,180 frames | People | Counting and occlusion tests | Depth sensor; citation required; confirm terms and access |
| Local footage | To be recorded | All MVP events | Fine-tuning and final evaluation | Staged scenes |

Local footage of consenting volunteers is filmed by an elevated fixed camera in a permitted, restaurant-like space. It covers entrances, exits, seating changes, absences, abandoned dishes, cleaning, lighting changes and occlusion. Public dataset figures come from their pages and are re-checked at download. Before datasets are merged, annotations, viewpoints and classes are inspected and mapped to one schema. Splits follow recording sessions, never adjacent frames, and published scores are never presented as ours.

Data is **real** (public datasets and our recordings), **simulated** (orders, QR table orders and reviews in Delever-like JSON) or **planned** (Delever KDS, CRM and QR data, with access unconfirmed).

## Technology stack

| Component | Choice | Note |
| --- | --- | --- |
| Vision | Python, OpenCV, [YOLO11n/s](https://docs.ultralytics.com/models/yolo11/) | [COCO](https://docs.ultralytics.com/datasets/detect/coco/)-pretrained person model; fine-tuned table model |
| Tracking | ByteTrack through [Ultralytics tracking](https://docs.ultralytics.com/modes/track/) | Selected explicitly, as it is not the default |
| Backend | FastAPI, SQLite | A single process for the prototype |
| Analytics | Pandas | Enough for prototype volumes |
| Interface | Streamlit, Telegram Bot API | |
| Hardware | RTX 4060 Laptop GPU (8 GB VRAM), about 40 GB RAM | Benchmarked before any throughput claim |

## Evaluation strategy

All metrics use independently recorded footage that was never used for training or tuning. Targets are proposals.

| Metric | Definition | Proposed target |
| --- | --- | --- |
| Directional counting accuracy | 1 − \|counted − true\| ÷ true, per direction | ≥ 90% |
| Occupancy classification | Macro F1 over three states, per second, `unknown` excluded | ≥ 0.85 |
| Duration error | Median absolute error, dining and cleaning durations | ≤ 15 s |
| Cleaning detection | Precision and recall of dirty-table incidents | ≥ 0.9 each |
| False alerts per hour | Unmatched incidents per camera-hour | ≤ 1 |
| Unknown observation time | `unknown` time ÷ monitored time | Reported |
| Inference latency | Milliseconds per frame per model, RTX 4060 | Benchmarked |
| Processing speed | Sustained frames per second per stream | ≥ sampling rate |

## Two-day implementation roadmap

**Otabek (Computer Vision):** dataset inspection, annotation, training, detection, tracking, spatial calibration and CV evaluation. **Dilshod (ML and Data):** event schemas, backend, database, analytics, incidents, dashboard, reporting and integration. Both start by freezing the event and region formats and finish by rehearsing the demo with measured results.

| Block | Otabek | Dilshod |
| --- | --- | --- |
| Day 1, morning | Inspect and remap datasets; record footage | Event schema, SQLite, FastAPI, simulated data |
| Day 1, evening | Fine-tune the table model; tracking and line crossing | Sessions, KPIs, incident rules on synthetic events |
| Day 2, morning | Region matching, smoothing, `unknown`; label held-out footage | Dashboard, heatmap, Telegram, report; integration |
| Day 2, afternoon | CV metrics, latency and speed benchmarks | Incident precision and recall, false alerts |

## Future integrations

| Module | Delever source | Planned use |
| --- | --- | --- |
| Kitchen performance | [KDS](https://www.delever.uz/products/kds): per-order timers; the cook marks orders ready | Preparation time against expected, delays |
| Walkout estimation | [QR ordering](https://www.delever.uz/en/solutions/cafe): the table number comes with the order | Unmatched table sessions become walkout candidates |
| Customer satisfaction | [CRM](https://www.delever.uz/en/products/crm): ratings linked to order, branch and courier | Dissatisfaction rate versus waits and cleaning delays |
| Packing verification | [Menu modifiers and combos](https://www.delever.uz/en/solutions/burger) | Expected versus detected packaging at a packing camera |
| Restrooms | Inspection records, cleaning requests, non-camera sensors | Cleaning incidents without cameras |

Delever's [integrator API documentation](https://delever.gitbook.io/delever/for-developers/soon), marked obsolete, lists endpoints for orders, order status and menu composition. Access is unconfirmed.

## Limitations

- Table states show visible items, not sanitation.
- Walkouts are estimates: groups, staff and couriers make "visitors minus orders" wrong.
- Satisfaction relies on explicit reviews, with no facial emotion recognition.
- Packing verification cannot see sealed contents or confirm what enters a bag.
- Crowding, occlusion and glare reduce accuracy, shown as `unknown` time.
- YOLO11 is AGPL-3.0, COCO images follow Flickr terms and MICC requires citation.
- Deployment needs signage, consent and snapshot retention rules. Restrooms are never filmed.
