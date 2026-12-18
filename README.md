# Delever Vision

**Spot tables that may need clearing during a rush.**

One fixed camera tracks table occupancy and flags cups or bowls left behind. Staff can focus on tables that still need attention and skip those already cleared.

> **Status** · Two-day prototype plan. Implementation and testing are pending.

## Demo walkthrough

Replay an MP4 with marked zones for two to four tables. In this example, a guest returns to Table 1 and staff clear Table 2. Only Table 4 triggers an alert.

> **Table 4 · Please check**  
> Seats empty for 2 minutes. A cup is still visible.  
> Check the table in person before removing anything.

Staff review a tabletop image and choose **Cleared**, **Still in use** or **False alert**. The manager sees open checks, staff responses and occupied minutes per table.

```mermaid
gantt
    title Three minutes of dining room activity
    dateFormat HH:mm:ss
    axisFormat %M:%S
    tickInterval 30second
    todayMarker off
    section Table 1
    Empty          :active, a, 00:00:00, 40s
    Seat in use again :done, a2, after a, 140s
    section Table 2
    Bowl visible   :active, b, 00:00:00, 75s
    Bowl removed   :done, b2, after b, 105s
    section Table 4
    Cup visible    :active, c, 00:00:00, 120s
    Check table    :crit, c2, after c, 60s
```

## When to alert

1. Start a timer when a previously occupied table appears empty. Cancel it if anyone sits down again.
2. If frames drop out or a person blocks most of the tabletop, mark the view **Unknown**. Restart the timer once the empty table is visible again.
3. After **two uninterrupted minutes**, open one check if a cup or bowl is still visible. Otherwise stay silent. Suppress repeat alerts until the next seating.

If someone returns while an alert is open, flag it for review. An empty seat cannot confirm a departure. A bare tabletop cannot confirm sanitation.

## Architecture

```mermaid
flowchart LR
    B["YOLO11n on video"] --> C["Seat activity"]
    B --> D["Tabletop items"]
    C --> E["Table timers"]
    D --> E
    E --> F["Floor view"]
    E --> G["Event log"]
    F -->|Response| G
```

| Component | Implementation |
| --- | --- |
| Video | OpenCV samples 2 frames per second. Timers use video timestamps even during fast replay. |
| Detection | [YOLO11n](https://docs.ultralytics.com/models/yolo11/) detects people, cups and bowls. The standard [COCO labels](https://docs.ultralytics.com/datasets/detect/coco/) omit plates and trays. |
| Table mapping | A JSON file defines each table’s zones. A person must overlap a seat zone. An item’s center must fall inside the tabletop zone. |
| Python rules | Across the last 10 frames, require 8 detections for seat use and 6 for a cup or bowl. Keep one timer per table. |
| Dashboard | Streamlit shows the annotated video, table timers and open checks. A local CSV records the table ID, timestamp, event and staff response. |

All thresholds are provisional. A passing server can resemble a diner. Moving a table requires updating its zones.

## Why Delever

Delever’s [QR menu](https://www.delever.uz/en/solutions/cafe) includes the table number with an order. With access to order status, staff could see whether Table 4 is still waiting for food. The demo uses video alone.

## Two-day build

| Day | Computer vision | Data and application |
| --- | --- | --- |
| 1 | Record consenting volunteers, mark regions and detect people and items. | Build the table timers, event log and floor view. |
| 2 | Test glare, passing staff and temporary absences on unseen footage. | Connect the review actions, compare alerts and rehearse the demo. |

## Acceptance tests

Hand-label a separate recording. Compare the prototype with a timer that alerts on every table still empty after two minutes.

| Proposed test | Target |
| --- | --- |
| 10 departures with cups or bowls still visible at two minutes | At least 9 correct checks |
| 10 departures with the table empty and clear at two minutes | At most 1 unnecessary check |
| Brief absences, blocked views and repeated detections | No premature or duplicate checks |

Report missed alerts and time spent in **Unknown**. A later restaurant pilot would compare clearing delays across similar lunch shifts with alerts enabled and disabled.
